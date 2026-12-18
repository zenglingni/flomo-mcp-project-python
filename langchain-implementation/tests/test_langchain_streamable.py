"""langchain-implementation 三模块的功能验证（server / flomo / client 协同）。

测试步骤
--------
1. 安装依赖（项目根目录）：

       .venv/bin/pip install -r langchain-implementation/requirements.txt

2. 只跑本套件：

       .venv/bin/python -m pytest langchain-implementation/tests -v

   预期：全部 PASSED。测试会在后台线程用真实 uvicorn 拉起服务端（随机端口），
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
    """申请一个空闲端口。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="module")
def base_url() -> Iterator[str]:
    """后台线程启动真实 uvicorn（module 作用域：起停一次，减少开销）。"""
    port = _free_port()
    config = uvicorn.Config(lc_server.app, host="127.0.0.1", port=port, log_level="warning")
    uvicorn_server = uvicorn.Server(config)
    thread = threading.Thread(target=lambda: asyncio.run(uvicorn_server.serve()), daemon=True)
    thread.start()

    deadline = time.time() + 10
    while not uvicorn_server.started and time.time() < deadline:
        time.sleep(0.02)
    assert uvicorn_server.started, "服务端在 10s 内未启动"

    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        uvicorn_server.should_exit = True
        thread.join(timeout=10)
        assert not thread.is_alive(), "服务端线程未能退出"


@pytest.fixture(autouse=True)
def _reset_database() -> Iterator[None]:
    """每个用例前恢复种子数据，隔离"写→删"造成的状态串扰。"""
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
    """POST 到流式端点，逐帧读取并返回 (content-type, 事件列表)。"""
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
                if buffer:
                    events.append(_parse_sse_block(buffer))
                    buffer = []
            if buffer:
                events.append(_parse_sse_block(buffer))
    return content_type, events


# ============================================================================
# 1. LangChain 链：阶段事件顺序（不经过 HTTP，验证 run_name 契约）
# ============================================================================
def test_chain_stage_events_are_ordered() -> None:
    """写链必须依次出现 validate → submit → finalize；搜索链为 validate → search。

    这是服务端进度帧的源头：run_name 一旦改名或漏挂，SSE 进度就会缺帧。
    """

    async def scenario() -> None:
        write_names: List[str] = []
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
    """健康检查必须标明 langchain 引擎；工具清单 Schema 来自 LangChain args_schema。"""

    async def scenario() -> None:
        async with httpx.AsyncClient() as client:
            health = await client.get(f"{base_url}/healthz")
            tools_resp = await client.get(f"{base_url}/v1/tools")
        assert health.json()["status"] == "ok"
        assert health.json()["engine"] == "langchain"

        tools = {tool["name"]: tool for tool in tools_resp.json()["tools"]}
        assert set(tools) == {"write_note", "search_note", "read_note", "delete_note"}
        assert tools["write_note"]["streaming"] is True
        assert tools["read_note"]["streaming"] is False
        assert "properties" in tools["write_note"]["input_schema"]

    asyncio.run(scenario())


# ============================================================================
# 3. 流式写入：时序、完整性、无乱序
# ============================================================================
def test_write_stream_order_and_completeness(base_url: str) -> None:
    """写入流 = 3 条进度 + 1 条结果；事件 ID 连续递增，结果完整。"""

    async def scenario() -> None:
        content_type, events = await _stream(base_url, "/v1/notes", {"content": "LangChain #AI"})
        assert content_type.startswith("text/event-stream")
        assert [event["event"] for event in events] == ["progress", "progress", "progress", "result"]
        assert [event["id"] for event in events] == [1, 2, 3, 4]
        assert [(event["data"]["step"], event["data"]["total"]) for event in events[:3]] == [(1, 3), (2, 3), (3, 3)]
        assert events[-1]["data"] == {"success": True, "message": "mock写入成功"}

    asyncio.run(scenario())


def test_search_stream(base_url: str) -> None:
    """搜索流 = 2 条进度 + 1 条结果，结果含命中笔记。"""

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
    """读/删走 JSON；删除后再次搜索立刻反映（共享同一份内存库）。"""

    async def scenario() -> None:
        async with httpx.AsyncClient(timeout=10) as client:
            assert (await client.get(f"{base_url}/v1/notes/1")).json()["content"].endswith("#AI")
            assert (await client.delete(f"{base_url}/v1/notes/2")).json()["success"] is True
            missing = await client.get(f"{base_url}/v1/notes/2")
            assert missing.status_code == 404
            assert missing.json()["error"]["code"] == "note_not_found"

        _, events = await _stream(base_url, "/v1/notes/search", {"keyword": "生活"})
        assert events[-1]["data"]["total"] == 0

    asyncio.run(scenario())


# ============================================================================
# 5. 错误分层：403 / 404 / 422 / 流内 error
# ============================================================================
def test_error_mapping(base_url: str) -> None:
    """权限 403、不存在 404、非法路径参数 422，错误体统一且带 request_id。"""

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
    """空白内容 / 空白关键词 / 类型错误都在开流前被拦成 422。"""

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
    """client 与 server 协同：进度序列、结果聚合、JSON 调用、远端错误识别。"""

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

            with pytest.raises(lc_client.FlomoClientError) as excinfo:
                await client.delete(3)
            assert excinfo.value.code == "remote_error"
            assert "403" in excinfo.value.message

    asyncio.run(scenario())


def test_client_detects_truncated_stream(base_url: str) -> None:
    """缺少终止事件的 SSE 流必须判为 protocol_error，不能当成功。"""

    def handler(_request: httpx.Request) -> httpx.Response:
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
    """正文规范化 + 标签提取（去重、保序），webhook 载荷只带 content。"""
    text, tags = lc_flomo.format_content("  第一行  \r\n\r\n\r\n\r\n第二行 #AI #AI #接口-测试 ")
    assert text == "第一行\n\n第二行 #AI #AI #接口-测试"
    assert tags == ["AI", "接口-测试"]
    assert lc_flomo.build_webhook_payload("带标签 #AI") == {"content": "带标签 #AI"}


def test_with_retry_then_success() -> None:
    """上游连续 1 次 5xx 后成功：with_retry 应重试并最终返回成功。"""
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
    """上游持续 5xx：重试 max_attempts 次后抛出可重试异常，不无限重试。"""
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
