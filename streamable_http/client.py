"""flomo MCP 客户端：按端点分流（流式 / 普通 JSON）。

端点约定（与服务端一致）
------------------------
- ``/mcp/stream``：``write_note`` / ``search_note``，SSE 流式；
  传 ``progress_callback`` 即订阅进度（逐条推送），不传则只收最终结果；
- ``/mcp/json``：``read_note`` / ``delete_note``，``application/json`` 一次性返回。

两个端点都是无状态服务端：不下发 ``mcp-session-id``，``get_session_id()`` 返回 None。

运行（先启动服务端）：
    python -m streamable_http.client \
        --stream-url http://127.0.0.1:8766/mcp/stream \
        --json-url http://127.0.0.1:8766/mcp/json

测试步骤见 ``tests/test_streamable_http.py`` 文件头说明。
"""

from __future__ import annotations

import argparse
import asyncio
from contextlib import asynccontextmanager
from typing import AsyncIterator

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

# 与服务端 server.py 的 STREAM_PATH / JSON_PATH 对应；写成常量便于统一修改
DEFAULT_STREAM_URL = "http://127.0.0.1:8766/mcp/stream"
DEFAULT_JSON_URL = "http://127.0.0.1:8766/mcp/json"


async def on_progress(progress: float, total: float | None, message: str | None) -> None:
    """进度回调（必须 async，SDK 会 await 它）。

    作为 ``progress_callback`` 传给 ``call_tool`` 时，SDK 会在请求里附带 progressToken，
    服务端才推送 ``notifications/progress``；不传回调则完全不订阅。
    """
    print(f"    · 进度 {int(progress)}/{int(total) if total else '-'} {message or ''}")


@asynccontextmanager
async def connect(url: str) -> AsyncIterator[ClientSession]:
    """建立一次 MCP 会话：传输 → 会话 → initialize 握手，退出时自动关闭。

    用 ``async with`` 托管两层上下文，保证传输与会话在同一任务内成对进入/退出；
    anyio 的取消作用域不允许跨任务退出，手动 enter/exit 很容易踩到该错误。
    """
    async with streamable_http_client(url) as (read_stream, write_stream, get_session_id):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            # 无状态服务端没有会话；这里如实打印，便于确认服务端形态
            print(f"    · 已连接 {url}（session={get_session_id() or '无（无状态）'}）")
            yield session


async def run(stream_url: str, json_url: str) -> None:
    """演示全链路：先走流式端点（写 + 搜），再走 JSON 端点（读 + 删）。"""
    print("[1] 流式端点（SSE，按需订阅进度）")
    async with connect(stream_url) as session:
        # 流式端点只暴露 write_note / search_note
        print(f"    tools -> {[tool.name for tool in (await session.list_tools()).tools]}")

        # 订阅进度：SDK 附带 progressToken，服务端逐条推送 1/3、2/3、3/3
        result = await session.call_tool(
            "write_note", {"content": "Streamable HTTP 写入 #AI"}, progress_callback=on_progress
        )
        print(f"[2] write_note -> {result.content[0].text}")

        # 同样的订阅方式，检索有 1/2、2/2 两条进度
        result = await session.call_tool("search_note", {"keyword": "AI"}, progress_callback=on_progress)
        print(f"[3] search_note -> {result.content[0].text}")

    print("[4] JSON 端点（application/json，一次性返回）")
    async with connect(json_url) as session:
        # JSON 端点只暴露 read_note / delete_note
        print(f"    tools -> {[tool.name for tool in (await session.list_tools()).tools]}")

        # 不传 progress_callback：即使传了，JSON 端点也不会下发通知帧
        result = await session.call_tool("read_note", {"id": 1})
        print(f"[5] read_note -> {result.content[0].text}")

        result = await session.call_tool("delete_note", {"id": 2})
        print(f"[6] delete_note -> {result.content[0].text}")


def main() -> None:
    """命令行入口：解析两个端点地址后运行演示。"""
    parser = argparse.ArgumentParser(description="flomo MCP 客户端（Streamable HTTP）")
    parser.add_argument("--stream-url", default=DEFAULT_STREAM_URL, help="流式端点（write/search）")
    parser.add_argument("--json-url", default=DEFAULT_JSON_URL, help="JSON 端点（read/delete）")
    args = parser.parse_args()
    asyncio.run(run(args.stream_url, args.json_url))


if __name__ == "__main__":  # pragma: no cover
    main()
