"""langchain-implementation 三模块的功能验证（server / flomo / client 协同）。

测试步骤
--------
1. 安装依赖（项目根目录）：

       .venv/bin/pip install -r langchain-implementation/requirements.txt

2. 只跑本套件：

       .venv/bin/python -m pytest langchain-implementation/tests -v

   预期：13 passed。测试会在后台线程用真实 uvicorn 拉起服务端（随机端口），
   不依赖外部服务；``FLOMO_API_URL`` 固定为 ``https://mock.test``，写入走 mock 分支。

3. 手工联调（可选）：

       # 终端 A
       FLOMO_API_URL=https://mock.test .venv/bin/python langchain-implementation/server.py --port 8766
       # 终端 B
       .venv/bin/python langchain-implementation/client.py --base-url http://127.0.0.1:8766

   预期：B 端打印 healthz / tools，再逐帧打印 1/3→2/3→3/3 与 1/2→2/2，最后打印读/删结果。

为什么用真实 uvicorn
--------------------
``TestClient`` 会缓冲整个响应体，SSE 的"逐帧到达"无法验证；
这里用 httpx 流式读取真实 uvicorn，断言的是实际分块传输行为。

用例↔覆盖点
-----------
1. ``test_chain_stage_events_are_ordered``：链上 run_name 顺序（进度帧的源头）
2. ``test_healthz_and_tool_manifest``：探活 + 工具清单与 args_schema
3. ``test_write_stream_order_and_completeness``：写流时序、帧 ID 连续、结果完整
4. ``test_search_stream``：搜流两段进度与命中结果
5. ``test_json_read_delete_and_consistency``：JSON 读写删与共享内存库一致性
6. ``test_error_mapping``：403 / 404 / 422 分层与 request_id
7. ``test_validation_errors``：开流前的参数校验一律 422
8. ``test_stream_error_event_when_config_missing``：流内 error 帧（config_error）
9. ``test_client_end_to_end``：client 与 server 协同、远端错误识别
10. ``test_client_detects_truncated_stream``：截断流判 protocol_error
11. ``test_format_content_and_payload``：正文规范化与标签提取
12. ``test_with_retry_then_success``：5xx 一次后成功（with_retry 生效）
13. ``test_with_retry_exhausted``：持续 5xx 重试耗尽（不无限重试）
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List

import httpx
import pytest
import uvicorn

# 让测试能 import 同目录上层的三个模块（server / flomo / client），
# 同时确保 FLOMO_API_URL 在任何模块导入前就已设置。
IMPL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(IMPL_DIR))
os.environ.setdefault("FLOMO_API_URL", "https://mock.test")

import client as lc_client  # noqa: E402

import flomo as lc_flomo  # noqa: E402
import server as lc_server  # noqa: E402


def _free_port() -> int:
    """申请一个空闲端口（监听 0 让内核分配），避免与本地已占用端口冲突。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="module")
def base_url() -> Iterator[str]:
    """后台线程启动真实 uvicorn（module 作用域：起停一次，减少开销）。

    返回：
        ``http://127.0.0.1:<随机端口>``。
    断言：
        服务端必须在 10s 内就绪，且退出后线程要真正结束（防止用例间残留端口）。
    """
    port = _free_port()
    config = uvicorn.Config(lc_server.app, host="127.0.0.1", port=port, log_level="warning")
    uvicorn_server = uvicorn.Server(config)
    # daemon 线程 + 独立事件循环：与 pytest 主线程解耦，避免阻塞测试本身。
    thread = threading.Thread(target=lambda: asyncio.run(uvicorn_server.serve()), daemon=True)
    thread.start()

    # 轮询 started 标志而不是 sleep 固定时长：既快又不受机器性能影响。
    deadline = time.time() + 10
    while not uvicorn_server.started and time.time() < deadline:
        time.sleep(0.02)
    assert uvicorn_server.started, "服务端在 10s 内未启动"

    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        # 用优雅退出标志而不是强杀，确保连接池与监听 socket 正常释放。
        uvicorn_server.should_exit = True
        thread.join(timeout=10)
        assert not thread.is_alive(), "服务端线程未能退出"


@pytest.fixture(autouse=True)
def _reset_database() -> Iterator[None]:
    """每个用例前恢复种子数据，隔离"写→删"造成的状态串扰。

    内存库是类级共享的，若不重置，删除 ID=2 的用例会让后续搜索断言失败。
    """
    lc_flomo.FlomoService.reset_mock_database()
    yield


def _parse_sse_block(lines: List[str]) -> Dict[str, Any]:
    """把一帧 SSE 的原始行解析成 ``{"id", "event", "data"}``。

    测试自己实现解析（不复用 client），避免"同一份解析 bug 两边都通过"。
    """
    event_id: int | None = None
    name = ""
    data_lines: List[str] = []
    for line in lines:
        if line.startswith(":"):
            continue  # 心跳注释
        field, _, value = line.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if field == "id":
            event_id = int(value)
        elif field == "event":
            name = value
        elif field == "data":
            data_lines.append(value)
    return {"id": event_id, "event": name, "data": json.loads("\n".join(data_lines))}


async def _stream(base: str, path: str, payload: Dict[str, Any]) -> tuple[str, List[Dict[str, Any]]]:
    """POST 到流式端点，逐帧读取并返回 (content-type, 事件列表)。

    用 ``client.stream`` 而非 ``client.post``：只有流式读取才能观察真实分块行为。
    """
    events: List[Dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=20) as client:
        async with client.stream("POST", f"{base}{path}", json=payload) as response:
            assert response.status_code == 200, await response.aread()
            content_type = response.headers["content-type"]
            buffer: List[str] = []
            async for line in response.aiter_lines():
                if line != "":
                    buffer.append(line)
                    continue
                # 空行分帧：缓冲区若非空说明攒满了一帧。
                if buffer:
                    events.append(_parse_sse_block(buffer))
                    buffer = []
            # 流末尾没有空行时也要把残帧收进来（与 client 的兼容逻辑一致）。
            if buffer:
                events.append(_parse_sse_block(buffer))
    return content_type, events


# ============================================================================
# 1. LangChain 链：阶段事件顺序（不经过 HTTP，验证 run_name 契约）
# ============================================================================
def test_chain_stage_events_are_ordered() -> None:
    """写链必须依次出现 validate → submit → finalize；搜索链为 validate → search。

    这是服务端进度帧的源头：run_name 一旦改名或漏挂，SSE 进度就会缺帧。
    本用例不经过 HTTP，直接消费链事件，从而把"链契约"与"HTTP 传输"分开定位。
    """

    async def scenario() -> None:
        write_names: List[str] = []
        # 只关心阶段表内的 on_chain_start，其余事件（lambda 内部、根链）忽略。
        async for event in lc_server.WRITE_CHAIN.astream_events({"content": "链测试 #AI"}, version="v2"):
            if event["event"] == "on_chain_start" and event.get("name") in lc_flomo.STAGE_WRITE:
                write_names.append(event["name"])
        assert write_names == ["validate", "submit", "finalize"]

        search_names: List[str] = []
        async for event in lc_server.SEARCH_CHAIN.astream_events({"keyword": "AI"}, version="v2"):
            if event["event"] == "on_chain_start" and event.get("name") in lc_flomo.STAGE_SEARCH:
                search_names.append(event["name"])
        assert search_names == ["validate", "search"]

    asyncio.run(scenario())


# ============================================================================
# 2. 探活与工具清单
# ============================================================================
def test_healthz_and_tool_manifest(base_url: str) -> None:
    """健康检查必须标明 langchain 引擎；工具清单 Schema 来自 LangChain args_schema。

    覆盖点：``engine`` 字段可用于区分实现版本；``streaming`` 标记决定调用方选 SSE 还是 JSON；
    ``input_schema`` 含 ``properties``，说明 Schema 真的由 Pydantic 模型生成而非手写常量。
    """

    async def scenario() -> None:
        async with httpx.AsyncClient() as client:
            health = await client.get(f"{base_url}/healthz")
            tools_resp = await client.get(f"{base_url}/v1/tools")
        assert health.json()["status"] == "ok"
        assert health.json()["engine"] == "langchain"

        tools = {tool["name"]: tool for tool in tools_resp.json()["tools"]}
        # 四个工具名固定，改名会破坏 Agent / 客户端的调用契约。
        assert set(tools) == {"write_note", "search_note", "read_note", "delete_note"}
        assert tools["write_note"]["streaming"] is True
        assert tools["read_note"]["streaming"] is False
        assert "properties" in tools["write_note"]["input_schema"]

    asyncio.run(scenario())


# ============================================================================
# 3. 流式写入：时序、完整性、无乱序
# ============================================================================
def test_write_stream_order_and_completeness(base_url: str) -> None:
    """写入流 = 3 条进度 + 1 条结果；事件 ID 连续递增，结果完整。

    覆盖点：
        - 媒体类型必须是 ``text/event-stream``（否则中间层会按普通响应处理）；
        - 事件顺序与阶段表的 (step, total) 完全对应，保证进度不跳步；
        - ``id`` 从 1 连续递增，说明没有丢帧/乱序；
        - 最终 result 与 mock 分支的文案逐字一致。
    """

    async def scenario() -> None:
        content_type, events = await _stream(base_url, "/v1/notes", {"content": "LangChain #AI"})
        assert content_type.startswith("text/event-stream")
        assert [event["event"] for event in events] == ["progress", "progress", "progress", "result"]
        assert [event["id"] for event in events] == [1, 2, 3, 4]
        assert [(event["data"]["step"], event["data"]["total"]) for event in events[:3]] == [(1, 3), (2, 3), (3, 3)]
        assert events[-1]["data"] == {"success": True, "message": "mock写入成功"}

    asyncio.run(scenario())


def test_search_stream(base_url: str) -> None:
    """搜索流 = 2 条进度 + 1 条结果，结果含命中笔记。

    关键词用 ``AI``：种子数据里只有 ID=1 的正文与标签同时命中，便于断言 ``total`` 与命中 ID。
    """

    async def scenario() -> None:
        _, events = await _stream(base_url, "/v1/notes/search", {"keyword": "AI"})
        assert [(event["data"]["step"], event["data"]["total"]) for event in events[:-1]] == [(1, 2), (2, 2)]
        assert events[-1]["event"] == "result"
        assert events[-1]["data"]["total"] == 1
        assert events[-1]["data"]["notes"][0]["id"] == 1

    asyncio.run(scenario())


# ============================================================================
# 4. 一次性 JSON：读 / 删与数据一致性
# ============================================================================
def test_json_read_delete_and_consistency(base_url: str) -> None:
    """读/删走 JSON；删除后再次搜索立刻反映（共享同一份内存库）。

    覆盖点：JSON 端点不受 SSE 影响；删除真的改了内存库（用搜索验证而不是再读一次），
    证明"写/搜/删"共享同一份状态，而非各自持有副本。
    """

    async def scenario() -> None:
        async with httpx.AsyncClient(timeout=10) as client:
            assert (await client.get(f"{base_url}/v1/notes/1")).json()["content"].endswith("#AI")
            assert (await client.delete(f"{base_url}/v1/notes/2")).json()["success"] is True
            missing = await client.get(f"{base_url}/v1/notes/2")
            assert missing.status_code == 404
            assert missing.json()["error"]["code"] == "note_not_found"

        # 用"生活"标签检索：ID=2 被删后应无命中，验证状态是共享的。
        _, events = await _stream(base_url, "/v1/notes/search", {"keyword": "生活"})
        assert events[-1]["data"]["total"] == 0

    asyncio.run(scenario())


# ============================================================================
# 5. 错误分层：403 / 404 / 422 / 流内 error
# ============================================================================
def test_error_mapping(base_url: str) -> None:
    """权限 403、不存在 404、非法路径参数 422，错误体统一且带 request_id。

    覆盖点：
        - ID=3 固定 403 ``permission_denied``（业务异常映射）；
        - 不存在的 ID → 404 ``note_not_found``，且错误体带 request_id（可排障）；
        - 路径参数 0 → 422 ``invalid_request``（FastAPI 校验层拦截，进不到业务）。
    """

    async def scenario() -> None:
        async with httpx.AsyncClient(timeout=10) as client:
            forbidden = await client.delete(f"{base_url}/v1/notes/3")
            assert forbidden.status_code == 403
            assert forbidden.json()["error"]["code"] == "permission_denied"

            not_found = await client.get(f"{base_url}/v1/notes/999")
            assert not_found.status_code == 404
            assert not_found.json()["error"]["request_id"]

            invalid = await client.get(f"{base_url}/v1/notes/0")
            assert invalid.status_code == 422
            assert invalid.json()["error"]["code"] == "invalid_request"

    asyncio.run(scenario())


def test_validation_errors(base_url: str) -> None:
    """空白内容 / 空白关键词 / 类型错误都在开流前被拦成 422。

    这三类都发生在 FastAPI 依赖注入阶段，因此响应是 JSON 422 而不是 SSE error 帧——
    正是"读写分离端点"的意义：能在开流前失败的问题就不该用流表达。
    """

    async def scenario() -> None:
        async with httpx.AsyncClient(timeout=10) as client:
            blank_content = await client.post(f"{base_url}/v1/notes", json={"content": "   "})
            assert blank_content.status_code == 422
            blank_keyword = await client.post(f"{base_url}/v1/notes/search", json={"keyword": ""})
            assert blank_keyword.status_code == 422
            wrong_type = await client.post(f"{base_url}/v1/notes", json={"content": 123})
            assert wrong_type.status_code == 422

    asyncio.run(scenario())


def test_stream_error_event_when_config_missing(base_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """链内配置错误必须以 error 事件收尾（HTTP 已是 200，不能改状态码）。

    注意：validate 阶段已经 on_chain_start，所以会先收到一条 progress 再收到 error，
    这是 LangChain 事件语义的真实行为，断言"终止事件是 error 且没有 result"。

    实现方式：把服务端单例 ``settings.api_url`` 置空，写入时 ``require_safe_url`` 抛
    ``FlomoConfigError``；monkeypatch 会在用例结束后自动还原，不污染其他用例。
    """

    async def scenario() -> None:
        _, events = await _stream(base_url, "/v1/notes", {"content": "x"})
        assert events[-1]["event"] == "error"
        assert events[-1]["data"]["code"] == "config_error"
        assert "未配置 FLOMO_API_URL" in events[-1]["data"]["message"]
        assert all(event["event"] != "result" for event in events)

    monkeypatch.setattr(lc_server.settings, "api_url", "")
    asyncio.run(scenario())


# ============================================================================
# 6. client 模块：流式接收、聚合、截断流识别
# ============================================================================
def test_client_end_to_end(base_url: str) -> None:
    """client 与 server 协同：进度序列、结果聚合、JSON 调用、远端错误识别。

    覆盖点：
        - ``progress_steps`` 能还原阶段时序（(1,3)(2,3)(3,3) 与 (1,2)(2,2)）；
        - ``write`` / ``search`` 聚合出最终 result，调用方无需自己遍历帧；
        - JSON 读/删可用；
        - 删 ID=3 被识别为 ``remote_error`` 且信息含 403 —— 客户端把"业务失败"
          与"链路/协议失败"分开，上层才能决定要不要重试。
    """

    async def scenario() -> None:
        async with lc_client.FlomoSSEClient(lc_client.FlomoClientSettings(base_url=base_url)) as client:
            assert (await client.healthz())["engine"] == "langchain"
            assert len(await client.list_tools()) == 4

            written = await client.write("客户端写入 #AI")
            assert written.progress_steps == [(1, 3), (2, 3), (3, 3)]
            assert written.result == {"success": True, "message": "mock写入成功"}

            searched = await client.search("AI")
            assert searched.progress_steps == [(1, 2), (2, 2)]
            assert searched.result is not None and searched.result["total"] == 1

            assert (await client.read(1))["id"] == 1
            assert (await client.delete(2))["success"] is True

            # 403 是"服务端明确拒绝"，不是网络问题：必须抛 remote_error，不能返回空结果。
            with pytest.raises(lc_client.FlomoClientError) as excinfo:
                await client.delete(3)
            assert excinfo.value.code == "remote_error"
            assert "403" in excinfo.value.message

    asyncio.run(scenario())


def test_client_detects_truncated_stream(base_url: str) -> None:
    """缺少终止事件的 SSE 流必须判为 protocol_error，不能当成功。

    用 ``httpx.MockTransport`` 伪造"只有一条 progress 就断流"的响应，模拟网关提前断开；
    断言客户端不会把半截结果当成功——这是流式场景最容易被忽略的失败模式。
    """

    def handler(_request: httpx.Request) -> httpx.Response:
        # 刻意不含 result/error：这正是"被截断"的形态。
        body = 'id: 1\nevent: progress\ndata: {"step": 1, "total": 3, "message": "x"}\n\n'
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode())

    async def scenario() -> None:
        settings = lc_client.FlomoClientSettings(base_url=base_url, transport=httpx.MockTransport(handler))
        async with lc_client.FlomoSSEClient(settings) as client:
            with pytest.raises(lc_client.FlomoClientError) as excinfo:
                await client.write("x")
        assert excinfo.value.code == "protocol_error"

    asyncio.run(scenario())


# ============================================================================
# 7. flomo 模块单测：内容格式化与 with_retry 行为
# ============================================================================
def test_format_content_and_payload() -> None:
    """正文规范化 + 标签提取（去重、保序），webhook 载荷只带 content。

    输入刻意混入 ``\\r\\n``、连续空行、多余空格与重复标签，验证四件事：
    换行统一、空行折叠、首尾空白清除、标签去重但正文保持原样。
    """
    text, tags = lc_flomo.format_content("  第一行  \r\n\r\n\r\n\r\n第二行 #AI #AI #接口-测试 ")
    assert text == "第一行\n\n第二行 #AI #AI #接口-测试"
    assert tags == ["AI", "接口-测试"]
    assert lc_flomo.build_webhook_payload("带标签 #AI") == {"content": "带标签 #AI"}


def test_with_retry_then_success() -> None:
    """上游连续 1 次 5xx 后成功：with_retry 应重试并最终返回成功。

    用 ``MockTransport`` 让第 1 次返回 503、第 2 次返回 200，
    断言链最终成功且确实调用了两次——证明重试真的发生，而不是恰好没失败。
    """
    attempts: List[int] = []

    def handler(_request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        if len(attempts) < 2:
            return httpx.Response(503)
        return httpx.Response(200, text="ok")

    service = lc_flomo.FlomoService(
        lc_flomo.FlomoSettings(
            api_url="https://flomo.example/api",
            max_attempts=2,
            transport=httpx.MockTransport(handler),
        )
    )
    chain = lc_flomo.build_write_chain(service)

    async def scenario() -> None:
        result = await chain.ainvoke({"content": "重试测试"})
        assert result.success is True
        assert len(attempts) == 2

    asyncio.run(scenario())


def test_with_retry_exhausted() -> None:
    """上游持续 5xx：重试 max_attempts 次后抛出可重试异常，不无限重试。

    断言抛出的仍是 ``RetryableUpstreamError``（语义是"可重试但已放弃"），
    且调用次数恰好等于 ``max_attempts``：次数是上界，不是下限。
    """
    attempts: List[int] = []

    def handler(_request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        return httpx.Response(500)

    service = lc_flomo.FlomoService(
        lc_flomo.FlomoSettings(
            api_url="https://flomo.example/api",
            max_attempts=2,
            transport=httpx.MockTransport(handler),
        )
    )
    chain = lc_flomo.build_write_chain(service)

    async def scenario() -> None:
        with pytest.raises(lc_flomo.RetryableUpstreamError):
            await chain.ainvoke({"content": "必失败"})
        assert len(attempts) == 2

    asyncio.run(scenario())
