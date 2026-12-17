"""Streamable HTTP 传输层的冒烟测试。

定位
----
只验证"传输层契约"是否成立，不重复 `evals/evalscope` 里的业务语义评测：
握手、流式收发、会话失效重登、JSON-RPC 错误码、断点续传、重试耗尽。

为什么用真实 uvicorn 而不是 ASGI 直连
------------------------------------
`httpx.ASGITransport` 会缓冲整个响应体，SSE 长连接在其上会表现为"永远读不到事件"，
拿到的是假通过的结论。这里在后台线程里跑真实 uvicorn（随机空闲端口），
保证测的是真实 HTTP + 分块传输路径。

隔离与清理
----------
每个用例自建客户端并在结束时 `close()`（内部会 DELETE 会话），
服务端在用例结束时通过 `should_exit` 优雅停止，线程 daemon + join 兜底，
确保不留下监听端口或后台任务。
"""
from __future__ import annotations

import asyncio
import contextlib
import socket
import threading
import time
from typing import Iterator

import httpx
import pytest
import uvicorn

from streamable_http.client import ClientState, StreamableHTTPClient
from streamable_http.protocol import INVALID_PARAMS, METHOD_NOT_FOUND, JsonRpcError, TransportError
from streamable_http.server import app


def _free_port() -> int:
    """向系统申请一个空闲端口。

    先 bind 再立即释放存在极小的竞争窗口，但比硬编码端口可靠得多；
    测试串行执行时并发占用该端口的概率可以忽略。
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@contextlib.contextmanager
def running_server() -> Iterator[str]:
    """在后台线程启动真实服务端，产出其基地址。

    用独立线程 + 独立事件循环（`asyncio.run` 内部自建）隔离 uvicorn 的生命周期，
    避免与测试体自己的 `asyncio.run` 争用同一个 loop（那会导致 loop 已关闭的错误）。
    """
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=lambda: asyncio.run(server.serve()), daemon=True)
    thread.start()

    deadline = time.time() + 10
    while not server.started and time.time() < deadline:
        time.sleep(0.02)
    if not server.started:
        raise RuntimeError("服务端在 10s 内未完成启动")

    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        assert not thread.is_alive(), "服务端线程未能退出，可能存在连接泄漏"


def test_handshake_and_tool_calls() -> None:
    """主链路：握手下发会话、tools/list 返回工具清单、tools/call 回显正确。"""

    async def scenario(base: str) -> None:
        async with StreamableHTTPClient(base) as client:
            assert client.state is ClientState.CONNECTED
            assert client.session_id, "initialize 必须下发会话 ID"

            tools = await client.call("tools/list")
            assert {tool["name"] for tool in tools["tools"]} == {"echo", "stream_progress"}

            echoed = await client.call("tools/call", {"name": "echo", "arguments": {"text": "冒烟"}})
            assert echoed["content"][0]["text"] == "冒烟"

        assert client.state is ClientState.CLOSED

    with running_server() as base:
        asyncio.run(scenario(base))


def test_streaming_progress_and_final_result() -> None:
    """流式方法：中间以通知推进度，最后一条带同一 id 的结果作为返回值。"""

    async def scenario(base: str) -> None:
        async with StreamableHTTPClient(base) as client:
            progress: list[int] = []

            def on_progress(message: dict) -> None:
                progress.append(message["params"]["step"])

            final = await client.stream(
                "tools/call",
                {"name": "stream_progress", "arguments": {"steps": 3, "delay_ms": 1, "text": "流式"}},
                on_progress=on_progress,
            )
            assert final == {"steps": 3, "text": "流式"}
            # 进度必须齐、且按序到达；GET 旁路推送不会触发 on_progress，因此这里可以精确断言
            assert progress == [1, 2, 3]
            assert client.stats.sse_events >= 4, "至少 3 条进度 + 1 条结果事件"

    with running_server() as base:
        asyncio.run(scenario(base))


def test_session_invalidation_triggers_relogin() -> None:
    """会话在服务端被销毁后，客户端应自动重新握手并重放一次请求。"""

    async def scenario(base: str) -> None:
        client = StreamableHTTPClient(base, max_retries=3, backoff_base=0.05)
        await client.connect()
        old_session = client.session_id

        # 用原始 HTTP 客户端绕过业务层，模拟"服务端侧会话过期/被清理"
        async with httpx.AsyncClient(timeout=5) as raw:
            resp = await raw.delete(f"{base}/mcp", headers={"mcp-session-id": old_session or ""})
            assert resp.status_code == 204

        # 旧会话已失效：服务端返回 404，客户端应重新 initialize 后成功
        assert await client.call("ping") == {}
        assert client.session_id != old_session, "会话 ID 必须已更换"
        assert client.state is ClientState.CONNECTED
        await client.close()

    with running_server() as base:
        asyncio.run(scenario(base))


def test_jsonrpc_error_codes_are_not_retried() -> None:
    """业务错误必须原样上抛，且不得消耗重试次数。"""

    async def scenario(base: str) -> None:
        async with StreamableHTTPClient(base, max_retries=3, backoff_base=0.05) as client:
            with pytest.raises(JsonRpcError) as unknown_method:
                await client.call("no/such")
            assert unknown_method.value.code == METHOD_NOT_FOUND

            with pytest.raises(JsonRpcError) as bad_tool:
                await client.call("tools/call", {"name": "nope", "arguments": {}})
            assert bad_tool.value.code == INVALID_PARAMS

            assert client.stats.retries == 0, "确定性错误不允许重试"

    with running_server() as base:
        asyncio.run(scenario(base))


def test_last_event_id_replay() -> None:
    """断点续传：以较小的事件 ID 重连 GET 流，应补发其后的所有历史事件。"""

    async def scenario(base: str) -> None:
        headers = {"accept": "application/json, text/event-stream", "content-type": "application/json"}
        async with httpx.AsyncClient(timeout=10) as raw:
            init = await raw.post(f"{base}/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, headers=headers)
            session_id = init.headers["mcp-session-id"]
            session_headers = {**headers, "mcp-session-id": session_id}

            produced: list[int] = []
            async with raw.stream(
                "POST",
                f"{base}/mcp",
                json={"jsonrpc": "2.0", "id": 2, "method": "tasks/stream", "params": {"steps": 2, "delay_ms": 1}},
                headers=session_headers,
            ) as response:
                async for line in response.aiter_lines():
                    if line.startswith("id: "):
                        produced.append(int(line[4:]))
            assert len(produced) >= 3, "2 条进度 + 1 条结果"

            replayed: list[int] = []
            async with raw.stream(
                "GET",
                f"{base}/mcp",
                headers={**session_headers, "last-event-id": str(produced[0])},
            ) as response:
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(2):
                        async for line in response.aiter_lines():
                            if line.startswith("id: "):
                                replayed.append(int(line[4:]))

            assert replayed == produced[1:], "必须从断点之后按序补发，且不重复"

            cleanup = await raw.delete(f"{base}/mcp", headers={"mcp-session-id": session_id})
            assert cleanup.status_code == 204

    with running_server() as base:
        asyncio.run(scenario(base))


def test_retry_exhaustion_on_unreachable_server() -> None:
    """连接被拒时应按配置重试，耗尽后抛 TransportError，且状态回到可重连的 NEW。"""

    client = StreamableHTTPClient(f"http://127.0.0.1:{_free_port()}", max_retries=1, backoff_base=0.02)
    with pytest.raises(TransportError):
        asyncio.run(client.connect())
    assert client.stats.retries == 1
    assert client.state is ClientState.NEW
