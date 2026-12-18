"""flomo MCP 客户端：官方 SDK 示例，按端点分流（流式 / 普通 JSON）。

角色定位
--------
本文件是 ``server.py`` 的配套演示客户端，用来证明"服务端形态"真的成立，
而不是只停留在配置层面：

- ``/mcp/stream``：``write_note`` / ``search_note``，SSE 流式；
  传 ``progress_callback`` 即订阅进度（逐条推送），不传则只收最终结果；
- ``/mcp/json``：``read_note`` / ``delete_note``，``application/json`` 一次性返回。

两个端点都是**无状态**服务端：不下发 ``mcp-session-id``，``get_session_id()`` 返回 None。
因此每次调用都可以独立建连（本文件的 ``connect`` 就是"用完即关"），
不需要像有状态模式那样维护长连接、也不存在"会话过期要重连"的问题。

工具清单为什么要合并两次
------------------------
因为服务端把四个工具拆到了两个端点（``json_response`` 是 server 级配置，
详见 ``server.py`` 模块 docstring），所以单看任意一个端点的 ``tools/list``
都只有两个工具。真实 MCP Host 集成时需要把两个端点的工具列表合并后再展示给模型——
本文件在第 [1] 步和第 [4] 步各打印一次，就是为了让这个"分裂"肉眼可见。

运行（先在另一个终端启动服务端）：
    python -m streamable_http.client \\
        --stream-url http://127.0.0.1:8766/mcp/stream \\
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

# 与服务端 server.py 的 STREAM_PATH / JSON_PATH 对应；写成常量便于统一修改。
# 路径本身无法从服务端发现（MCP 没有"端点自描述"机制），所以只能两端靠约定保持一致。
DEFAULT_STREAM_URL = "http://127.0.0.1:8766/mcp/stream"
DEFAULT_JSON_URL = "http://127.0.0.1:8766/mcp/json"


async def on_progress(progress: float, total: float | None, message: str | None) -> None:
    """进度回调（必须 async，SDK 会 await 它）。

    作为 ``progress_callback`` 传给 ``call_tool`` 时，SDK 会在请求里附带 progressToken，
    服务端才推送 ``notifications/progress``；不传回调则完全不订阅。
    换句话说："是否流式"由这行回调的有无决定，而不是由端点决定——
    这也是"按需进度"能被单测证明的原因。

    :param progress: 当前步数；无状态场景下服务端显式给出 1、2、3 这类序号
    :param total:    总步数，服务端未提供时为 None（这里统一按字符串 ``-`` 兜底显示）
    :param message:  阶段描述（"校验参数与配置" / "提交到 flomo" 等），可能为 None
    :return: 无；返回值不会被 SDK 使用
    """
    print(f"    · 进度 {int(progress)}/{int(total) if total else '-'} {message or ''}")


@asynccontextmanager
async def connect(url: str) -> AsyncIterator[ClientSession]:
    """建立一次 MCP 会话：传输 → 会话 → initialize 握手，退出时自动关闭。

    用 ``async with`` 托管两层上下文，保证传输与会话在同一任务内成对进入/退出；
    anyio 的取消作用域不允许跨任务退出，手动 enter/exit 很容易踩到该错误
    （典型现象是退出时报 "Attempted to exit cancel scope in a different task"）。

    :param url: Streamable HTTP 端点地址（``.../mcp/stream`` 或 ``.../mcp/json``）
    :yield: 已完成 ``initialize`` 的 :class:`ClientSession`，可直接 ``list_tools`` / ``call_tool``
    :raises Exception: 连不上、HTTP 状态非 2xx、握手失败等传输层问题会直接向上抛；
        工具失败不会走到这里（它们以 ``isError`` 结果返回，见 ``server.py`` 的错误语义）
    """
    async with streamable_http_client(url) as (read_stream, write_stream, get_session_id):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            # 无状态服务端没有会话；这里如实打印，便于确认服务端形态。
            # 如果哪天这里打印出真实 ID，说明服务端被人改成了 stateless_http=False，
            # 那时水平扩容就会因为"请求落到别的副本查不到会话"而 404。
            print(f"    · 已连接 {url}（session={get_session_id() or '无（无状态）'}）")
            yield session


async def run(stream_url: str, json_url: str) -> None:
    """演示全链路：先走流式端点（写 + 搜），再走 JSON 端点（读 + 删）。

    顺序是刻意安排的：写和搜必须发生在读和删之前，否则内存库里没有新数据、
    删除目标也不存在；同时两端点共用同一份进程内库，跨端点才能串起"写→搜→读→删"。

    :param stream_url: 流式端点地址（只暴露 write_note / search_note）
    :param json_url:   JSON 端点地址（只暴露 read_note / delete_note）
    :return: 无；结果直接打印到标准输出
    """
    print("[1] 流式端点（SSE，按需订阅进度）")
    async with connect(stream_url) as session:
        # 流式端点只暴露 write_note / search_note —— 打印是为了暴露"工具被拆到两个端点"的事实
        print(f"    tools -> {[tool.name for tool in (await session.list_tools()).tools]}")

        # 订阅进度：SDK 附带 progressToken，服务端逐条推送 1/3、2/3、3/3
        result = await session.call_tool(
            "write_note", {"content": "Streamable HTTP 写入 #AI"}, progress_callback=on_progress
        )
        # 只取 content[0].text：工具返回的是文本结果，进度帧不会混进 content 里
        print(f"[2] write_note -> {result.content[0].text}")

        # 同样的订阅方式，检索有 1/2、2/2 两条进度
        result = await session.call_tool("search_note", {"keyword": "AI"}, progress_callback=on_progress)
        print(f"[3] search_note -> {result.content[0].text}")

    # 退出 async with 即关闭连接：无状态服务端不需要保留会话，下一段调用重新握手即可
    print("[4] JSON 端点（application/json，一次性返回）")
    async with connect(json_url) as session:
        # JSON 端点只暴露 read_note / delete_note
        print(f"    tools -> {[tool.name for tool in (await session.list_tools()).tools]}")

        # 不传 progress_callback：即使传了，JSON 端点也不会下发通知帧
        # （服务端一次性返回 application/json，没有 SSE 通道承载通知）
        result = await session.call_tool("read_note", {"id": 1})
        print(f"[5] read_note -> {result.content[0].text}")

        result = await session.call_tool("delete_note", {"id": 2})
        print(f"[6] delete_note -> {result.content[0].text}")


def main() -> None:
    """命令行入口：解析两个端点地址后运行演示。

    两个地址都给了默认值（本机 8766 端口的两个路径），所以最常用的场景
    直接 ``python -m streamable_http.client`` 即可，不需要任何参数。
    """
    parser = argparse.ArgumentParser(description="flomo MCP 客户端（Streamable HTTP）")
    parser.add_argument("--stream-url", default=DEFAULT_STREAM_URL, help="流式端点（write/search）")
    parser.add_argument("--json-url", default=DEFAULT_JSON_URL, help="JSON 端点（read/delete）")
    args = parser.parse_args()
    # asyncio.run：客户端是纯消费者，没有需要跨次保留的 event loop 或连接池
    asyncio.run(run(args.stream_url, args.json_url))


if __name__ == "__main__":  # pragma: no cover
    main()
