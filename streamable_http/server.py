"""flomo MCP Server：Streamable HTTP 原生实现（无状态 + 按工具分流）。

响应形态
--------
- ``write_note`` / ``search_note`` → ``POST /mcp/stream``：
  SSE（``text/event-stream``）流式响应，工具内用 ``ctx.report_progress`` 上报阶段进度；
- ``read_note`` / ``delete_note`` → ``POST /mcp/json``：
  普通 ``application/json`` 一次性响应，没有中间阶段，不产生通知帧。

为什么是两个端点，而不是一个端点内部判断
------------------------------------------
官方 SDK 的 ``json_response`` 是 **server 级** 配置（传给 StreamableHTTPSessionManager），
不能在请求级别按工具切换。想要"写/搜走 SSE、读/删走 JSON"，只能：
1. 建两个 FastMCP 实例，分别设置 ``json_response=False/True``；
2. 用 Starlette 把两个实例的 Streamable HTTP ASGI 路由挂到两个路径上；
3. 用一个 lifespan 同时启动两个 session manager。

两个实例都 ``stateless_http=True``：协议层不保存会话（不下发 ``mcp-session-id``、
不维护独立 GET 推送流），每个 POST 独立完成 initialize / tools/list / tools/call，
任意实例都能处理任意请求，便于水平扩容与滚动发布。业务状态（笔记数据）显式放在
``flomo.py`` 的进程内库里，不依赖传输层会话。

运行
----
    FLOMO_API_URL=https://mock.test python -m streamable_http.server --port 8766

- 流式端点：``http://127.0.0.1:8766/mcp/stream``
- JSON 端点：``http://127.0.0.1:8766/mcp/json``

测试步骤见 ``tests/test_streamable_http.py`` 的文件头说明。
"""

from __future__ import annotations

import argparse
import contextlib
import os
from typing import Any
from urllib.parse import urlsplit

import uvicorn
from mcp.server.fastmcp import Context, FastMCP
from starlette.applications import Starlette
from starlette.routing import Route

from streamable_http.flomo import FlomoClient

# 两个端点的路径常量。测试与客户端都直接复用这两个常量，避免"改了服务端忘改调用方"。
STREAM_PATH = "/mcp/stream"
JSON_PATH = "/mcp/json"

api_url: str = os.getenv("FLOMO_API_URL", "")
"""模块级配置：四个工具统一从这里取。

放在模块级而不是每次读环境变量，是为了让测试能 patch 成"未配置 / 被劫持成明文地址"
等场景，而不必改进程环境（改环境会影响同进程内的其它用例）。
"""


def get_client() -> FlomoClient:
    """统一的 Service 出口：配置校验与地址安全校验都收口在这里。

    安全规则：只允许 https；``http`` 仅限本机回环（本地联调）。
    这样可以挡住"环境变量被劫持后把整库笔记发往明文公网"的攻击。
    含 ``mock.test`` 的地址会在 ``FlomoClient.write_note`` 里短路，不真实触网。

    :raises ValueError: 未配置地址，或地址不满足上述约束
    """
    if not api_url:
        raise ValueError("未配置 FLOMO_API_URL，请设置环境变量")

    url = api_url.strip()
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    # http 只允许回环地址；https 不限制主机（但仍建议生产环境配置域名白名单）
    safe = parts.scheme == "https" or (parts.scheme == "http" and host in {"localhost", "127.0.0.1", "::1"})
    if not safe:
        raise ValueError(f"UNSAFE_API_URL: 仅允许 https（本机调试可用 http://127.0.0.1），实际为 {url!r}")
    return FlomoClient(url)


def _build_mcp(path: str, json_response: bool) -> FastMCP:
    """创建一个无状态的 FastMCP 实例。

    :param path:          Streamable HTTP 端点路径（挂载时按此路径取内部 ASGI 路由）
    :param json_response: True 时该实例只回 ``application/json``；
                          False 时回 SSE，工具上报的进度可以随响应逐条推送
    """
    return FastMCP(
        "flomo-mcp-http",  # 两个端点上报同一个服务名：对外表现为同一个逻辑服务
        stateless_http=True,  # 无状态：不保存会话，任意实例都能处理任意请求
        json_response=json_response,
        streamable_http_path=path,
        log_level=os.getenv("MCP_LOG_LEVEL", "INFO"),
    )


stream_mcp = _build_mcp(STREAM_PATH, json_response=False)
"""流式端点实例：只注册 write_note / search_note。"""

json_mcp = _build_mcp(JSON_PATH, json_response=True)
"""JSON 端点实例：只注册 read_note / delete_note。"""


# ============================================================================
# 1. 流式工具（SSE + 进度上报）
# ============================================================================
@stream_mcp.tool()
async def write_note(content: str, ctx: Context) -> str:
    """Write note to flomo"""
    # 参数校验与地址校验在 try 之外：配置类错误不包装成 "Execution failed"，
    # 这样模型能直接看到"未配置 / 地址不安全"的原因。
    client = get_client()
    try:
        # report_progress：客户端订阅进度（progress_callback）时是 SSE 进度帧；
        # 客户端没订阅时 SDK 直接返回 None，不产生任何帧 —— 即"按需流式"。
        await ctx.report_progress(1, 3, "校验参数与配置")
        await ctx.report_progress(2, 3, "提交到 flomo")
        res = await client.write_note(content)
        await ctx.report_progress(3, 3, "写入完成")
        return f"Write success: {res}"
    except Exception as e:
        # from e 保留原始异常链；FastMCP 会把它转成 isError 结果，供大模型自我纠错
        raise ValueError(f"Execution failed: {str(e)}") from e


@stream_mcp.tool()
async def search_note(keyword: str, ctx: Context) -> str:
    """Search notes in flomo"""
    client = get_client()
    try:
        # 检索有"开始 / 完成"两个可观察阶段；真实大库可扩展为逐条扫描上报
        await ctx.report_progress(1, 2, "开始检索")
        res = await client.search_note(keyword)
        await ctx.report_progress(2, 2, "检索完成")
        # 把命中的数据一起返回：只给条数的话，大模型还得再调一次 read_note 才知道内容
        return f"Found {res['total']} notes: {res['data']}"
    except Exception as e:
        raise ValueError(f"Execution failed: {str(e)}") from e


# ============================================================================
# 2. 普通 JSON 工具（一次性响应，无进度）
# ============================================================================
@json_mcp.tool()
async def read_note(id: int) -> str:
    """Read a specific note by ID"""
    client = get_client()
    try:
        # 单条读取没有中间阶段，不需要 ctx：响应固定为一次性 JSON，省一次分帧开销
        res = await client.read_note(id)
        return f"Note Details: {res}"
    except Exception as e:
        raise ValueError(f"Execution failed: {str(e)}") from e


@json_mcp.tool()
async def delete_note(id: int) -> str:
    """Delete a note by ID"""
    client = get_client()
    try:
        res = await client.delete_note(id)
        return res["message"]
    except Exception as e:
        raise ValueError(f"Execution failed: {str(e)}") from e


# ============================================================================
# 3. 组合 ASGI 应用
# ============================================================================
def _asgi_route(mcp: FastMCP) -> Route:
    """取出 FastMCP 内部生成的 Streamable HTTP 路由。

    ``mcp.streamable_http_app()`` 返回一个内嵌 Starlette 应用，其路由路径等于
    ``mcp.settings.streamable_http_path``，endpoint 是一个可直接挂载的 ASGI 处理对象。
    这里把该路由对象取出来，再用精确路径重新注册，避免 Mount 带来的
    "/mcp/stream" → "/mcp/stream/" 的 307 重定向（每请求多一次往返）。
    """
    inner = mcp.streamable_http_app()
    return next(
        route
        for route in inner.routes
        if isinstance(route, Route) and route.path == mcp.settings.streamable_http_path
    )


@contextlib.asynccontextmanager
async def _lifespan(_app: Starlette) -> Any:
    """应用生命周期：同时启动两个 session manager。

    session manager 的 ``run()`` 内部会创建 anyio task group 并开始接收请求；
    两个实例必须各自进入自己的上下文，否则对应端点在处理首个请求时会因
    "No read stream writer available" 失败。退出时按相反顺序优雅关闭。
    """
    async with stream_mcp.session_manager.run(), json_mcp.session_manager.run():
        yield


# 复用内部 ASGI 处理对象：GET / POST / DELETE 的方法集合由 SDK 路由决定，这里原样继承
_stream_route = _asgi_route(stream_mcp)
_json_route = _asgi_route(json_mcp)

app = Starlette(
    routes=[
        # 精确路径注册，不做 Mount，避免尾斜杠重定向
        Route(STREAM_PATH, endpoint=_stream_route.endpoint, methods=_stream_route.methods),
        Route(JSON_PATH, endpoint=_json_route.endpoint, methods=_json_route.methods),
    ],
    lifespan=_lifespan,
)
"""ASGI 应用：``uvicorn streamable_http.server:app`` 可直接拉起（测试也用它）。"""


def main() -> None:
    """命令行启动入口。"""
    parser = argparse.ArgumentParser(description="flomo MCP Server（Streamable HTTP，无状态）")
    parser.add_argument("--host", default=os.getenv("MCP_HOST", "127.0.0.1"), help="监听地址，默认仅本机")
    parser.add_argument("--port", type=int, default=int(os.getenv("MCP_PORT", "8766")), help="监听端口")
    parser.add_argument("--api-url", default=None, help="覆盖 FLOMO_API_URL（调用时做安全校验）")
    parser.add_argument("--log-level", default="info", help="uvicorn 日志级别")
    args = parser.parse_args()

    # 命令行参数优先于环境变量；具体安全校验在 get_client() 里统一做（每次调用都会校验）
    global api_url
    if args.api_url:
        api_url = args.api_url

    uvicorn.run(app, host=args.host, port=args.port, log_level=args.log_level)


if __name__ == "__main__":  # pragma: no cover
    main()
