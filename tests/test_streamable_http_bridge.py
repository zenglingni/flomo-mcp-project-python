"""桥接层测试：验证 `src/server.py` 的 FastMCP 工具能通过 Streamable HTTP 暴露。

关注点
------
不是重复验证业务逻辑（那由 L1/L2 覆盖），而是验证"同一套工具定义在两种传输上一致"：
工具清单是否完整、参数校验是否仍然生效、错误是否按 MCP 语义落在正确的层级
（协议错误 -32602 vs 工具失败 isError）。

环境说明
--------
`FLOMO_API_URL` 必须在 import `src.server` **之前**设置，因为它在模块导入时只读一次环境变量。
这里固定为 `https://mock.test`，`src/flomo.py` 会短路所有网络请求，测试不触网。
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import socket
import threading
import time
from typing import Iterator

import pytest
import uvicorn

os.environ.setdefault("FLOMO_API_URL", "https://mock.test")

from streamable_http.client import StreamableHTTPClient  # noqa: E402
from streamable_http.flomo_bridge import FlomoRegistry  # noqa: E402
from streamable_http.flomo_bridge import app as flomo_app
from streamable_http.protocol import INVALID_PARAMS, JsonRpcError  # noqa: E402


def _free_port() -> int:
    """申请一个空闲端口，避免固定端口在并行/残留场景下冲突。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@contextlib.contextmanager
def running_bridge() -> Iterator[str]:
    """在后台线程启动挂载 flomo 工具的 Streamable HTTP 服务端。"""
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(flomo_app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=lambda: asyncio.run(server.serve()), daemon=True)
    thread.start()

    deadline = time.time() + 10
    while not server.started and time.time() < deadline:
        time.sleep(0.02)
    if not server.started:
        raise RuntimeError("桥接服务端在 10s 内未启动")

    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        assert not thread.is_alive(), "服务端线程未退出，可能存在连接泄漏"


@pytest.mark.asyncio
async def test_registry_exposes_all_fastmcp_tools() -> None:
    """工具清单必须与 stdio 端完全一致（4 个），且带可用的 inputSchema。"""
    tools = await FlomoRegistry().list_tools()
    assert {tool["name"] for tool in tools} == {"write_note", "search_note", "read_note", "delete_note"}
    for tool in tools:
        assert tool["description"], f"{tool['name']} 缺少 description，大模型无法判断用途"
        assert tool["inputSchema"]["type"] == "object"
    read_note = next(tool for tool in tools if tool["name"] == "read_note")
    # 类型提示 int 必须被翻译成 integer，否则大模型会传字符串导致参数校验失败
    assert read_note["inputSchema"]["properties"]["id"]["type"] == "integer"


@pytest.mark.asyncio
async def test_initialize_reports_bridge_server_name() -> None:
    """握手应上报桥接服务名，便于客户端区分挂的是 demo 工具集还是真实 flomo 工具。"""
    with running_bridge() as base:
        client = StreamableHTTPClient(base, max_retries=1, backoff_base=0.05)
        info = await client.connect()
        try:
            assert info["serverInfo"]["name"] == "flomo-mcp-http"
            assert client.session_id
        finally:
            await client.close()


@pytest.mark.asyncio
async def test_tool_call_success_over_http() -> None:
    """正常调用：文本结果应按 MCP 规定包在 content 数组里返回。"""
    with running_bridge() as base:
        async with StreamableHTTPClient(base, max_retries=1, backoff_base=0.05) as client:
            result = await client.call("tools/call", {"name": "search_note", "arguments": {"keyword": "AI"}})
            assert "isError" not in result, "成功调用不应带 isError 字段"
            assert result["content"][0]["type"] == "text"
            # 不断言具体条数：mock 内存库是类级共享的，可能被其它用例增删过
            assert result["content"][0]["text"].startswith("Found")


@pytest.mark.asyncio
async def test_unknown_tool_is_protocol_error() -> None:
    """工具名不存在属于"调用方式错误"，必须是 -32602，而不是 isError 结果。"""
    with running_bridge() as base:
        async with StreamableHTTPClient(base, max_retries=1, backoff_base=0.05) as client:
            with pytest.raises(JsonRpcError) as exc_info:
                await client.call("tools/call", {"name": "no_such_tool", "arguments": {}})
            assert exc_info.value.code == INVALID_PARAMS


@pytest.mark.asyncio
async def test_invalid_argument_type_returns_is_error() -> None:
    """参数类型不符合类型提示时，FastMCP 校验失败 → 工具失败（isError），不是协议错误。

    这样 Agent 能看到"id 应该是整数"并自行纠正，而不是整条调用以协议错误中断。
    """
    with running_bridge() as base:
        async with StreamableHTTPClient(base, max_retries=1, backoff_base=0.05) as client:
            result = await client.call("tools/call", {"name": "read_note", "arguments": {"id": "abc"}})
            assert result["isError"] is True
            assert "Error executing tool" in result["content"][0]["text"]


@pytest.mark.asyncio
async def test_business_error_returns_is_error() -> None:
    """业务异常（空关键词）同样走 isError，保留原始原因供模型纠错。"""
    with running_bridge() as base:
        async with StreamableHTTPClient(base, max_retries=1, backoff_base=0.05) as client:
            result = await client.call("tools/call", {"name": "search_note", "arguments": {"keyword": ""}})
            assert result["isError"] is True
            assert "keyword is required" in result["content"][0]["text"]
