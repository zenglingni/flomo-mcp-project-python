"""flomo MCP Server：Streamable HTTP 原生实现（无状态协议 + 按工具分流响应形态）。

定位
----
``streamable_http/`` 是 MCP **Streamable HTTP** 传输的原生实现：同一个进程内
起一个 ASGI 应用，用官方 SDK 把四个 flomo 工具暴露成两个 HTTP 端点。
这一层不做代理，也不复用 ``src/server.py`` 的 FastMCP 实例，而是直接
``@mcp.tool()`` 声明工具；业务实现来自 ``flomo.py``（``src/flomo.py`` 的逐字节副本）。

响应形态（为什么按工具分流）
----------------------------
- ``write_note`` / ``search_note`` → ``POST /mcp/stream``：
  SSE（``text/event-stream``）流式响应，工具内用 ``ctx.report_progress`` 上报阶段进度；
- ``read_note`` / ``delete_note`` → ``POST /mcp/json``：
  普通 ``application/json`` 一次性响应，没有中间阶段，不产生通知帧。

为什么是两个端点，而不是一个端点内部判断
------------------------------------------
官方 SDK 的 ``json_response`` 是 **server 级** 配置（构建
``StreamableHTTPSessionManager`` 时一次性传入），不能在请求级别按工具切换。
想要"写/搜走 SSE、读/删走 JSON"，只能：
1. 建两个 FastMCP 实例，分别设置 ``json_response=False/True``；
2. 用 Starlette 把两个实例的 Streamable HTTP ASGI 路由挂到两个路径上；
3. 用一个 lifespan 同时启动两个 session manager。

代价是"工具清单被拆到两个端点"：客户端（或 MCP Host 配置）必须合并两个端点的
``tools/list`` 才能看到完整的四个工具。这是 server 级配置带来的结构性约束，
不是实现疏漏，详见 ``streamable_http/README.md`` 的排查表。

"无状态"的确切含义
------------------
两个实例都设 ``stateless_http=True``：
- 协议层不保存会话：不下发 ``mcp-session-id``，客户端 ``get_session_id()`` 返回 None；
- 不维护独立的 GET 推送流，因此服务端无法主动下发消息；
- 每个 POST 请求独立完成 initialize / tools/list / tools/call，任意实例都能处理；
- 便于水平扩容与滚动发布（请求落到哪个副本都成立）。

注意"无状态"只描述 **传输层**：业务状态（笔记数据）显式放在 ``flomo.py`` 的
进程内库里，不依赖会话来保存——这也是多副本部署时必须换成外部存储的原因。

按需进度机制
------------
工具内部调用 ``ctx.report_progress(step, total, message)``。是否真的产生进度帧
取决于客户端有没有"订阅"：
- 客户端传了 ``progress_callback`` → SDK 在请求里附带 ``_meta.progressToken``
  → 服务端逐条推送 ``notifications/progress`` 帧，最后一条才是结果；
- 客户端没传 → 没有 progressToken，``report_progress`` 直接返回 None，不产生任何帧，
  响应里只有一个结果帧。

也就是说服务端不是"永远流式刷屏"，而是按客户端意愿推送，省流量也省解析开销。
JSON 端点没有 SSE 通道，即使客户端订阅也收不到进度帧。

错误语义
--------
参数校验失败、业务异常、未配置地址统一由工具抛出 ``ValueError``，FastMCP 会把它
转成 ``isError: true`` 的 **工具结果**（``content[0].text`` 里带原因）；
只有传输层 / 协议层故障才由 SDK 返回 **JSON-RPC 错误**。
两者的区别很关键：``isError`` 能让大模型看到原因并自我纠错，JSON-RPC 错误会让
ReAct 循环直接中断。因此工具内部不吞异常，也不把异常抛成协议错误。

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
注意它在 **模块导入时** 读取一次，所以测试必须在 import 之前设置 ``FLOMO_API_URL``。
"""


def get_client() -> FlomoClient:
    """统一的 Service 出口：配置校验与地址安全校验都收口在这里。

    四个工具都从这里取客户端，好处是"未配置 / 地址不安全"的判定只有一处，
    不会出现 write 检查了、search 没检查的行为不一致。

    安全规则：只允许 https；``http`` 仅限本机回环（本地联调）。
    这样可以挡住"环境变量被劫持后把整库笔记发往明文公网"的攻击。
    含 ``mock.test`` 的地址会在 ``FlomoClient.write_note`` 里短路，不真实触网。

    :return: 绑定到已校验地址的 :class:`FlomoClient` 实例（每次调用新建，无连接池状态）
    :raises ValueError: 未配置地址，或地址不满足上述约束；
        调用方（工具函数）不捕获它，最终表现为 ``isError`` 工具结果而非协议错误
    """
    if not api_url:
        raise ValueError("未配置 FLOMO_API_URL，请设置环境变量")

    url = api_url.strip()
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    # 安全分支：http 只允许回环地址（本机联调）；https 不限制主机
    # （生产环境仍建议再叠一层域名白名单 / 出网代理）。
    safe = parts.scheme == "https" or (parts.scheme == "http" and host in {"localhost", "127.0.0.1", "::1"})
    if not safe:
        raise ValueError(f"UNSAFE_API_URL: 仅允许 https（本机调试可用 http://127.0.0.1），实际为 {url!r}")
    return FlomoClient(url)


def _build_mcp(path: str, json_response: bool) -> FastMCP:
    """创建一个无状态的 FastMCP 实例（服务级配置的唯一差异点是 ``json_response``）。

    两个端点共用同一份构建逻辑，避免"一个实例记得开 stateless、另一个忘了"这类偏差；
    同时也保证服务名、日志级别等配置在两个端点上完全一致。

    :param path:          Streamable HTTP 端点路径，会写进
                          ``mcp.settings.streamable_http_path``，供挂载时取内部 ASGI 路由
    :param json_response: True 时该实例只回 ``application/json``（一次性）；
                          False 时回 SSE，工具上报的进度可以随响应逐条推送
    :return: 新建的 :class:`FastMCP` 实例；session manager 已创建但尚未 ``run()``，
        需要由应用 lifespan 统一启动
    """
    return FastMCP(
        "flomo-mcp-http",  # 两个端点上报同一个服务名：对外表现为同一个逻辑服务
        stateless_http=True,  # 无状态：不保存会话，任意实例都能处理任意请求
        json_response=json_response,
        streamable_http_path=path,
        log_level=os.getenv("MCP_LOG_LEVEL", "INFO"),
    )


stream_mcp = _build_mcp(STREAM_PATH, json_response=False)
"""流式端点实例：只注册 write_note / search_note，响应为 SSE + 进度帧。"""

json_mcp = _build_mcp(JSON_PATH, json_response=True)
"""JSON 端点实例：只注册 read_note / delete_note，响应为 application/json。"""


# ============================================================================
# 1. 流式工具（SSE + 进度上报）
# ============================================================================
# 说明：下面四个工具函数的 docstring **必须与 src/server.py 的 stdio 版逐字一致**。
# FastMCP 用 docstring 生成 Tool.description，而 tests/test_streamable_http.py 会断言
# "两个端点的 description / inputSchema 与 stdio 版完全相同"，所以这里不能扩写
# docstring（哪怕只是加一句参数说明都会让契约测试变红）。详细的参数 / 返回 /
# 异常语义写在每个函数体开头的注释块里。
@stream_mcp.tool()
async def write_note(content: str, ctx: Context) -> str:
    """Write note to flomo"""
    # 参数：content —— 笔记正文；带 #标签 时按 flomo 语义归入对应 tag。
    #       ctx     —— FastMCP 按类型注解自动注入，不进入 inputSchema，
    #                  客户端无需传，仅用于进度上报。
    # 返回：固定前缀 "Write success: {...}"，后半段是 Service 层写入结果。
    # 异常：get_client() 的配置/安全校验错误在 try 之外抛出，不包装成
    #       "Execution failed"，这样模型能直接看到"未配置 / 地址不安全"的真实原因；
    #       写入过程异常则包装成 "Execution failed: ..."。两者都由 FastMCP 转成
    #       isError 工具结果，不会变成 JSON-RPC 错误。
    client = get_client()
    try:
        # report_progress：客户端订阅进度（progress_callback）时是 SSE 进度帧；
        # 客户端没订阅时 SDK 直接返回 None，不产生任何帧 —— 即"按需流式"。
        # 三个阶段对应"校验 → 提交 → 完成"，与 README / 客户端演示的 1/3、2/3、3/3 对齐。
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
    # 参数：keyword —— 检索词，正文或 tag 命中即算匹配；空串会被 Service 层拒绝。
    #       ctx     —— 仅用于上报"开始 / 完成"两个阶段。
    # 返回："Found {total} notes: [...]"，把命中数据一起返回。
    # 异常：keyword 为空 / 未配置地址 / 检索异常 → ValueError → isError 结果。
    client = get_client()
    try:
        # 检索有"开始 / 完成"两个可观察阶段；真实大库可扩展为逐条扫描上报（total 用扫描总量）。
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
    # 参数：id —— 笔记 ID（整数）；类型不符由 SDK 在进入函数前就拦下，
    #       错误文本里会带 "valid integer"，同样以 isError 结果返回。
    # 返回："Note Details: {...}"，即内存库中的整条笔记。
    # 异常：找不到 ID / 未配置地址 → ValueError → isError 结果。
    # 注意：本工具不接收 ctx —— 一次性响应没有中间阶段可上报。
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
    # 参数：id —— 要删除的笔记 ID。
    # 返回：Service 层给出的成功文案 "笔记 (ID: x) 已成功删除"。
    # 异常：ID=3 被 mock 成"权限不足"，用于演示异常链路；同样落到 isError 结果里。
    client = get_client()
    try:
        res = await client.delete_note(id)
        # 只回文案而不是整块 dict：删除语义的结果对模型来说是"成功与否"，多余字段只会占 token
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
    "/mcp/stream" → "/mcp/stream/" 的 307 重定向（每请求多一次往返，
    部分客户端还会在重定向时丢掉 POST body）。

    :param mcp: 已构建的 FastMCP 实例
    :return: 路径匹配 ``streamable_http_path`` 的 :class:`starlette.routing.Route`
    :raises StopIteration: SDK 内部路由结构变化、找不到对应路径时抛错；
        这里刻意不兜底 —— 宁可启动即失败，也不要挂出一个永远 404 的端点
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
    写成单个 ``async with`` 的多重上下文，保证任一实例启动失败时另一个也会被正确回收。

    :param _app: Starlette 传入的应用对象，这里不需要使用
    :yield: 无值；仅在 yield 期间两个端点可用
    """
    async with stream_mcp.session_manager.run(), json_mcp.session_manager.run():
        yield


# 复用内部 ASGI 处理对象：GET / POST / DELETE 的方法集合由 SDK 路由决定，这里原样继承
_stream_route = _asgi_route(stream_mcp)
_json_route = _asgi_route(json_mcp)

app = Starlette(
    routes=[
        # 精确路径注册，不做 Mount，避免尾斜杠重定向（见 _asgi_route 的说明）。
        # methods 直接沿用 SDK 路由：POST 用于请求，DELETE 用于（有状态模式下的）会话终止，
        # 无状态模式下 DELETE 不会命中任何会话，但仍保留以兼容标准客户端行为。
        Route(STREAM_PATH, endpoint=_stream_route.endpoint, methods=_stream_route.methods),
        Route(JSON_PATH, endpoint=_json_route.endpoint, methods=_json_route.methods),
    ],
    lifespan=_lifespan,
)
"""ASGI 应用：``uvicorn streamable_http.server:app`` 可直接拉起（测试也用它）。"""


def main() -> None:
    """命令行启动入口：解析参数后交给 uvicorn 常驻。

    CLI 参数与环境变量的关系是"命令行优先"：
    ``--host/--port`` 覆盖 ``MCP_HOST/MCP_PORT``，``--api-url`` 覆盖 ``FLOMO_API_URL``。
    注意 ``--api-url`` 只负责覆盖，**安全校验仍在** :func:`get_client` 里逐次执行，
    所以命令行也能传 ``http://127.0.0.1`` 之外的地址而不需要额外判断分支。

    :return: 无（uvicorn 阻塞直到进程收到退出信号）
    """
    parser = argparse.ArgumentParser(description="flomo MCP Server（Streamable HTTP，无状态）")
    # 默认只监听 127.0.0.1：示例服务没有鉴权，默认暴露到 0.0.0.0 等于把写库能力开放给内网
    parser.add_argument("--host", default=os.getenv("MCP_HOST", "127.0.0.1"), help="监听地址，默认仅本机")
    parser.add_argument("--port", type=int, default=int(os.getenv("MCP_PORT", "8766")), help="监听端口")
    parser.add_argument("--api-url", default=None, help="覆盖 FLOMO_API_URL（调用时做安全校验）")
    parser.add_argument("--log-level", default="info", help="uvicorn 日志级别")
    args = parser.parse_args()

    # 命令行参数优先于环境变量；具体安全校验在 get_client() 里统一做（每次调用都会校验）。
    # 必须声明 global：get_client() 读的是模块级 api_url，局部赋值不会生效。
    global api_url
    if args.api_url:
        api_url = args.api_url

    # 直接传 app 对象而不是 import 字符串：避免 uvicorn 在子进程/重载模式下重复导入，
    # 导致两个 session manager 被创建两遍
    uvicorn.run(app, host=args.host, port=args.port, log_level=args.log_level)


if __name__ == "__main__":  # pragma: no cover
    main()
