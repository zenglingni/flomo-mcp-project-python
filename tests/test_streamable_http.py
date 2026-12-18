"""Streamable HTTP 原生实现的端到端测试（无状态 + 按工具分流）。

被测实现
--------
``streamable_http/server.py`` / ``client.py`` / ``flomo.py``：

- ``POST /mcp/stream`` → ``write_note`` / ``search_note``：SSE 流式 + 按需进度；
- ``POST /mcp/json``   → ``read_note`` / ``delete_note``：``application/json`` 一次性返回；
- 两个端点均 ``stateless_http=True``：不下发 ``mcp-session-id``，不保存会话。

测试步骤
--------
1. 准备依赖（项目根目录执行）：

       .venv/bin/pip install -r requirements.txt -r requirements-dev.txt

   ``FLOMO_API_URL`` 由本文件在导入被测模块前固定为 ``https://mock.test``，
   该地址会短路真实网络请求，因此测试不触网、不写真实 flomo。

2. 只跑本套件：

       .venv/bin/python -m pytest tests/test_streamable_http.py -v

   预期：8 条用例全部 PASSED（用例名见下方每个 test_ 函数）。

3. 跑全量回归（含 stdio 版、评测、红队）：

       .venv/bin/python -m pytest tests/ -q

   预期：全部通过（红队 DLL 用例因平台限制固定 skip，属预期结果）。

4. 静态检查（CI 同款）：

       .venv/bin/ruff check src tests streamable_http

   预期：All checks passed!

5. 手工联调（可选，验证真实进程）：

       # 终端 A：启动服务端（无状态，两个端点）
       FLOMO_API_URL=https://mock.test .venv/bin/python -m streamable_http.server --port 8766

       # 终端 B：跑客户端演示
       .venv/bin/python -m streamable_http.client \\
           --stream-url http://127.0.0.1:8766/mcp/stream \\
           --json-url http://127.0.0.1:8766/mcp/json

   预期：流式端点打印进度 1/3→2/3→3/3 与 1/2→2/2；JSON 端点直接打印 read/delete 结果。

为什么用真实 uvicorn 而不是 ASGI 直连
------------------------------------
``httpx.ASGITransport`` 会缓冲整个响应体，SSE 长连接在其上会"读到一整个字符串"，
流式断言会假通过。这里在后台线程跑真实 uvicorn（随机空闲端口），测的是真实 HTTP 分块传输。
"""
from __future__ import annotations

import asyncio
import os
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import httpx
import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

# 必须在导入 server 之前设置：server.api_url 在模块导入时读取一次环境变量。
# 用 mock.test 让 FlomoClient.write_note 走 mock 分支，测试不触网。
os.environ.setdefault("FLOMO_API_URL", "https://mock.test")


def _load_stdio_mcp():
    """按 src/ 的 import 根加载 stdio 版 mcp，隔离同名模块。

    为什么需要：``src/server.py`` 用顶层 ``from flomo import ...``，
    而其他子项目（如 langchain-implementation）也有一个同名 ``flomo.py``。
    当多个测试套件在同一 pytest 进程中收集时，``sys.modules["flomo"]``
    可能已被别的子项目占用，导致 ImportError。

    做法：临时把 ``flomo`` / ``security`` 从 sys.modules 摘出、把 src/ 放到
    sys.path 首位完成导入，然后完整还原，保证不污染其他套件。
    """
    import importlib

    src_dir = Path(__file__).resolve().parents[1] / "src"
    names = ("flomo", "security")
    saved = {name: sys.modules.pop(name) for name in names if name in sys.modules}
    # 同时清掉可能用错误 flomo 导入过的 src 包缓存，强制重新绑定
    for cached in ("src.server", "src.flomo", "src.security", "src"):
        sys.modules.pop(cached, None)
    sys.path.insert(0, str(src_dir))
    try:
        importlib.invalidate_caches()
        from src.server import mcp as stdio_mcp

        return stdio_mcp
    finally:
        sys.path.remove(str(src_dir))
        for name in names:
            sys.modules.pop(name, None)
        sys.modules.update(saved)

from streamable_http import server  # noqa: E402
from streamable_http.flomo import FlomoClient  # noqa: E402

# 与 src/flomo.py 完全一致的种子数据：每个用例前重置，保证"写→搜→删"可重复
SEED = [
    {"id": 1, "content": "今天学习了 MCP 协议 #AI", "tag": "AI"},
    {"id": 2, "content": "买牛奶、鸡蛋、面包 #生活", "tag": "生活"},
    {"id": 3, "content": "Python 接口自动化练习 #技术", "tag": "技术"},
]

# 官方 SDK 客户端默认同时声明两种类型；裸 HTTP 断言媒体类型时也必须带上
ACCEPT = "application/json, text/event-stream"


def _free_port() -> int:
    """向系统申请一个空闲端口。

    先 bind 再立即释放存在极小竞争窗口，但比硬编码端口可靠得多；
    测试串行执行时并发占用该端口的概率可忽略。
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="module")
def endpoints() -> Iterator[Dict[str, str]]:
    """在后台线程启动真实 uvicorn，产出两个端点地址。

    为什么是 module 作用域：两个 FastMCP 实例的 session manager 在构建应用时创建，
    ``run()`` 只能执行一次；每个用例重启会因 lifespan 已退出而启动失败。
    用例之间用 ``_reset_database`` 重置内存库来隔离数据。

    启动就绪用 ``uvicorn_server.started`` 轮询判断，超时 10s 直接失败，
    避免"服务端没起来但用例仍在跑"导致的假阴性。
    """
    port = _free_port()
    config = uvicorn.Config(server.app, host="127.0.0.1", port=port, log_level="warning")
    uvicorn_server = uvicorn.Server(config)
    thread = threading.Thread(target=lambda: asyncio.run(uvicorn_server.serve()), daemon=True)
    thread.start()

    deadline = time.time() + 10
    while not uvicorn_server.started and time.time() < deadline:
        time.sleep(0.02)
    assert uvicorn_server.started, "服务端在 10s 内未启动"

    base = f"http://127.0.0.1:{port}"
    try:
        # 路径直接复用 server 模块的常量，避免"改了服务端忘改测试"
        yield {"stream": f"{base}{server.STREAM_PATH}", "json": f"{base}{server.JSON_PATH}"}
    finally:
        # 优雅退出并 join：线程不退出说明存在连接泄漏，必须让用例失败而不是静默放过
        uvicorn_server.should_exit = True
        thread.join(timeout=10)
        assert not thread.is_alive(), "服务端线程未能退出"


@pytest.fixture(autouse=True)
def _reset_database() -> Iterator[None]:
    """每个用例前把类级内存库恢复成种子数据。

    FlomoClient._mock_database 是类级共享的（与 src/flomo.py 一致），
    不重置会导致"上一个用例删了 ID=2，下一个用例搜不到"的串扰。
    """
    FlomoClient._mock_database = [dict(item) for item in SEED]
    yield


async def _call(url: str, name: str, arguments: Dict[str, Any], on_progress: Optional[Any] = None) -> Any:
    """用官方 SDK 建一次会话并调用工具，返回 CallToolResult。

    每次调用独立建会话：无状态服务端不需要保持连接，这也顺带验证了
    "任意请求都能独立完成握手 + 调用"。
    """
    async with streamable_http_client(url) as (read_stream, write_stream, _):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            return await session.call_tool(name, arguments, progress_callback=on_progress)


async def _raw_post(url: str, payload: Dict[str, Any]) -> httpx.Response:
    """绕过 SDK 直接发 JSON-RPC 请求。

    目的：SDK 会把 SSE 帧解析成对象，拿不到原始 ``content-type``；
    而"哪个端点回 SSE、哪个回 JSON"必须看 HTTP 头才能证明，所以这里用裸 httpx。
    """
    async with httpx.AsyncClient(timeout=10) as client:
        return await client.post(url, json=payload, headers={"accept": ACCEPT, "content-type": "application/json"})


def _init_payload() -> Dict[str, Any]:
    """构造 initialize 请求体：无状态服务端也要求先完成一次握手。"""
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "probe", "version": "1"},
        },
    }


# ============================================================================
# 1. 静态契约：工具定义必须与 stdio 版一致
# ============================================================================
def test_tool_split_matches_stdio() -> None:
    """工具在两个端点上的拆分正确，且 Schema 与 stdio 版逐字段一致。

    步骤：直接在内存里调用两个 FastMCP 实例的 list_tools()（不需要起服务）。
    预期：
    - /mcp/stream 只挂 write_note、search_note；
    - /mcp/json  只挂 read_note、delete_note；
    - 合集等于 stdio 版 4 个工具，description 与 inputSchema 完全相同。

    断言 value 相等而不是只比名字：Schema 漂移会让大模型生成错误参数，
    这类问题在 HTTP 端点上很难靠肉眼发现。
    """
    stdio_mcp = _load_stdio_mcp()

    stream_tools = {tool.name: tool for tool in asyncio.run(server.stream_mcp.list_tools())}
    json_tools = {tool.name: tool for tool in asyncio.run(server.json_mcp.list_tools())}
    assert set(stream_tools) == {"write_note", "search_note"}
    assert set(json_tools) == {"read_note", "delete_note"}

    stdio_tools = {tool.name: tool for tool in asyncio.run(stdio_mcp.list_tools())}
    assert set(stream_tools) | set(json_tools) == set(stdio_tools)
    for name, tool in {**stream_tools, **json_tools}.items():
        assert tool.description == stdio_tools[name].description
        assert tool.inputSchema == stdio_tools[name].inputSchema


# ============================================================================
# 2. 响应形态：write 走 SSE、read 走 JSON
# ============================================================================
def test_response_media_types(endpoints: Dict[str, str]) -> None:
    """证明"按工具分流"真的生效，而不是只改了配置。

    步骤：
    1. 对 /mcp/stream 发 initialize，再发 tools/call(write_note)，并附带 progressToken；
    2. 对 /mcp/json 发 initialize，再发 tools/call(read_note)。
    预期：
    - 流式端点响应头是 text/event-stream，body 里同时含 notifications/progress 与最终结果；
    - JSON 端点响应头是 application/json，body 里不出现任何 notification 帧。

    附带 progressToken 是必须的：没有 token 时服务端不会推送进度帧，
    但媒体类型仍是 SSE —— 那样无法区分"流式能力"是否真的工作。
    """

    async def scenario() -> None:
        # ---- 流式端点：write_note ----
        assert (await _raw_post(endpoints["stream"], _init_payload())).status_code == 200

        write = await _raw_post(
            endpoints["stream"],
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "write_note",
                    "arguments": {"content": "媒体类型 #AI"},
                    # _meta.progressToken 是客户端"订阅进度"的协议标志
                    "_meta": {"progressToken": "p1"},
                },
            },
        )
        assert write.headers["content-type"].startswith("text/event-stream")
        assert "notifications/progress" in write.text, "订阅进度时必须收到进度帧"
        assert "Write success" in write.text

        # ---- JSON 端点：read_note ----
        assert (await _raw_post(endpoints["json"], _init_payload())).status_code == 200

        read = await _raw_post(
            endpoints["json"],
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "read_note", "arguments": {"id": 1}},
            },
        )
        assert read.headers["content-type"].startswith("application/json")
        assert "notifications" not in read.text, "JSON 端点不得混入通知帧"
        assert "Note Details" in read.text

    asyncio.run(scenario())


# ============================================================================
# 3. 无状态：不下发会话 ID，两个端点各自独立
# ============================================================================
def test_stateless_both_endpoints(endpoints: Dict[str, str]) -> None:
    """两个端点都必须表现为无状态服务端。

    步骤：分别连接两个端点，完成 initialize 并取会话 ID。
    预期：
    - get_session_id() 返回 None（服务端没有下发 mcp-session-id）；
    - 各自 list_tools 只返回本端点的 2 个工具。

    为什么要断言 None：如果哪天误把 stateless_http 关掉，
    会话就会变成有状态，水平扩容时请求落到别的实例会 404 —— 这里是最早的报警点。
    """

    async def scenario() -> None:
        for key, expected in [("stream", {"write_note", "search_note"}), ("json", {"read_note", "delete_note"})]:
            async with streamable_http_client(endpoints[key]) as (read_stream, write_stream, get_session_id):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    assert get_session_id() is None, "无状态服务端不应下发会话 ID"
                    tools = await session.list_tools()
                    assert {tool.name for tool in tools.tools} == expected

    asyncio.run(scenario())


# ============================================================================
# 4. 业务主链路：写/搜走流式端点，读/删走 JSON 端点
# ============================================================================
def test_crud_chain(endpoints: Dict[str, str]) -> None:
    """四个工具跨两个端点完成"写→搜→读→删→再搜"的完整链路。

    步骤与预期：
    1. write_note（stream）→ "Write success: {...mock写入成功}"；
    2. search_note（stream）→ 命中 1 条种子数据（AI）；
    3. read_note（json）→ 返回 ID=1 的详情；
    4. delete_note（json）→ 返回删除成功文本；
    5. 再 search 生活 → 0 条，证明删除真的写进了共享内存库。

    这里只断言文本前缀/完整文案，不断言具体条数以外的实现细节，
    避免把 mock 数据结构变更变成测试噪音。
    """

    async def scenario() -> None:
        written = await _call(endpoints["stream"], "write_note", {"content": "Streamable #AI"})
        assert written.content[0].text == "Write success: {'success': True, 'message': 'mock写入成功'}"

        searched = await _call(endpoints["stream"], "search_note", {"keyword": "AI"})
        assert searched.content[0].text.startswith("Found 1 notes: ")

        read = await _call(endpoints["json"], "read_note", {"id": 1})
        assert read.content[0].text.startswith("Note Details: {'id': 1,")

        deleted = await _call(endpoints["json"], "delete_note", {"id": 2})
        assert deleted.content[0].text == "笔记 (ID: 2) 已成功删除"

        gone = await _call(endpoints["stream"], "search_note", {"keyword": "生活"})
        assert gone.content[0].text.startswith("Found 0 notes: ")

    asyncio.run(scenario())


# ============================================================================
# 5. 按需流式：订阅才推送，不订阅不产生帧
# ============================================================================
def test_progress_is_on_demand(endpoints: Dict[str, str]) -> None:
    """验证"按需"语义：同一端点上，订阅与否得到不同的帧序列。

    步骤与预期：
    1. write_note + progress_callback → 进度序号恰为 [1, 2, 3]；
    2. search_note + progress_callback → 进度序号恰为 [1, 2]；
    3. search_note 不传回调 → 调用成功且不产生任何进度回调；
    4. read_note（JSON 端点）+ 回调 → 一条进度都收不到，但仍返回结果。

    第 3 步是"按需"的关键：服务端不是"总是流式"，而是按客户端是否订阅决定；
    第 4 步证明 JSON 端点不会因为客户端订阅就变成流式。
    """

    async def scenario() -> None:
        steps: List[int] = []

        async def collect(progress: float, total: float | None, message: str | None) -> None:
            # SDK 传给回调的 progress/total 是 float，统一转 int 便于断言
            steps.append(int(progress))

        async with streamable_http_client(endpoints["stream"]) as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()

                result = await session.call_tool(
                    "write_note", {"content": "按需流式 #AI"}, progress_callback=collect
                )
                assert steps == [1, 2, 3]
                assert result.content[0].text.startswith("Write success: ")

                steps.clear()
                result = await session.call_tool("search_note", {"keyword": "AI"}, progress_callback=collect)
                assert steps == [1, 2]
                assert result.content[0].text.startswith("Found 1 notes: ")

                # 不订阅：调用依然成功，但不会有进度回调
                steps.clear()
                quiet = await session.call_tool("search_note", {"keyword": "AI"})
                assert steps == [] and quiet.content[0].text.startswith("Found 1 notes: ")

        # JSON 端点即使订阅也收不到进度帧（服务端一次性返回 application/json）
        steps.clear()
        read = await _call(endpoints["json"], "read_note", {"id": 1}, on_progress=collect)
        assert steps == [] and read.content[0].text.startswith("Note Details: ")

    asyncio.run(scenario())


# ============================================================================
# 6. 错误语义：工具失败必须是 isError 结果，而不是协议错误
# ============================================================================
def test_errors_are_is_error_results(endpoints: Dict[str, str]) -> None:
    """业务异常 / 参数校验失败 / 权限拦截都要落在 isError 结果里。

    步骤与预期：
    1. search_note(keyword="")（stream）→ isError，文本含 "Execution failed: keyword is required"；
    2. read_note(id="abc")（json）→ isError，文本含类型校验信息（valid integer）；
    3. delete_note(id=3)（json）→ isError，文本含"权限不足"（mock 权限拦截）；
    4. 紧接着 read_note(id=1) → 成功，证明错误不会污染会话/连接。

    为什么必须是 isError 而不是 JSON-RPC 错误：MCP 规范要求让模型看到失败原因并纠错；
    写成协议错误会让 ReAct 循环直接中断。
    """

    async def scenario() -> None:
        empty = await _call(endpoints["stream"], "search_note", {"keyword": ""})
        assert empty.isError is True
        assert "Execution failed: keyword is required" in empty.content[0].text

        bad_type = await _call(endpoints["json"], "read_note", {"id": "abc"})
        assert bad_type.isError is True
        assert "valid integer" in bad_type.content[0].text

        forbidden = await _call(endpoints["json"], "delete_note", {"id": 3})
        assert forbidden.isError is True
        assert "权限不足" in forbidden.content[0].text

        ok = await _call(endpoints["json"], "read_note", {"id": 1})
        assert ok.isError is False

    asyncio.run(scenario())


# ============================================================================
# 7. 配置异常：未配置地址必须降级为 isError
# ============================================================================
def test_unconfigured_api_url_degrades_to_is_error(
    endpoints: Dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """未配置 FLOMO_API_URL 时，两个端点都不能崩，只能返回配置错误。

    步骤：把 server.api_url patch 成空串，然后分别调用两个端点的工具。
    预期：两次都返回 isError，且文本提示"未配置 FLOMO_API_URL"。

    用 monkeypatch 而不是改环境变量：服务端与测试在同一进程，
    改模块变量即可模拟"运行期配置缺失"，且用例结束会自动还原，不影响其它用例。
    """

    async def scenario() -> None:
        stream_result = await _call(endpoints["stream"], "search_note", {"keyword": "AI"})
        assert stream_result.isError is True
        assert "未配置 FLOMO_API_URL" in stream_result.content[0].text

        json_result = await _call(endpoints["json"], "read_note", {"id": 1})
        assert json_result.isError is True
        assert "未配置 FLOMO_API_URL" in json_result.content[0].text

    monkeypatch.setattr(server, "api_url", "")
    asyncio.run(scenario())


# ============================================================================
# 8. 约束守卫：flomo.py 必须是 src/flomo.py 的原样副本
# ============================================================================
def test_flomo_copy_is_identical_to_src() -> None:
    """守住"flomo.py 不要动"的约束。

    比较字节而不是文本：行尾、空白、BOM 的差异也会被捕获。
    这条用例的价值在于：一旦有人为了加日志/改行为去改副本，
    它会立刻红，提醒改为修改 src 或另建文件。
    """
    root = Path(__file__).resolve().parent.parent
    assert (root / "streamable_http" / "flomo.py").read_bytes() == (root / "src" / "flomo.py").read_bytes()
