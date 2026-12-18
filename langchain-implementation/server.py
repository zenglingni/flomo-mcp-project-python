"""LangChain 版 flomo 流式 HTTP 服务端（FastAPI + SSE）。

职责
----
把 ``flomo.py`` 构建好的 LangChain 链包装成 HTTP 接口：流式端点输出 SSE，
一次性端点输出 JSON。本文件不含业务逻辑，只负责协议转换、错误映射与连接生命周期。

实现思路
--------
1. 业务能力全部来自 ``flomo.py`` 的 LangChain Chain（``RunnableSequence``）；
2. 服务端用 ``chain.astream_events(version="v2")`` 消费链上事件：
   - ``on_chain_start`` 且 ``name`` 命中阶段表 → 输出 ``progress`` 帧；
   - 根链 ``on_chain_end`` 的 ``output`` → 输出 ``result`` 帧；
   - 任意异常 → 输出 ``error`` 帧（HTTP 已是 200，SSE 无法改状态码）。
3. 事件消费放在独立 task 中，通过队列交给生成器，从而支持心跳与客户端断连取消。

为什么进度帧来自 run_name 事件
------------------------------
链上每一步都用 ``with_config(run_name=...)`` 命名，``astream_events`` 会为这些具名节点
产出 ``on_chain_start``。用事件驱动进度意味着"实际执行的步骤"与"上报给客户端的步骤"
是同一份事实：既不需要业务代码额外埋点，也不会出现跳过了某步却仍上报该步进度的情况。

为什么读/写用两类端点
--------------------
写与搜需要多步进度和流式反馈，因此用 SSE；读与删是单步、结果很小，
一次 JSON 往返更简单，还能用 403/404/422 直接表达语义——SSE 一旦开流就只能用
error 帧表达失败，无法再改状态码，不适合承载"参数错误就该 4xx"的契约。

SSE 帧格式
----------
``id: <自增序号>`` / ``event: progress|result|error`` / ``data: <单行 JSON>``，空行分帧；
另有 ``: ping`` 注释帧用于心跳（客户端与解析器必须忽略以 ``:`` 开头的行）。

接口
----
| 方法 | 路径 | 响应 |
| :--- | :--- | :--- |
| GET | ``/healthz`` | 存活探针 |
| GET | ``/v1/tools`` | LangChain 工具清单（名称/描述/Schema/是否流式） |
| POST | ``/v1/notes`` | SSE：写笔记（validate → submit → finalize） |
| POST | ``/v1/notes/search`` | SSE：搜索（validate → search） |
| GET | ``/v1/notes/{id}`` | JSON |
| DELETE | ``/v1/notes/{id}`` | JSON |

运行：``FLOMO_API_URL=https://mock.test .venv/bin/python langchain-implementation/server.py --port 8766``
（目录名含连字符，不能作为包名 ``python -m`` 导入，直接以脚本方式启动即可。）
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import os
import time
import uuid
from typing import Any, AsyncIterator, Awaitable, Callable

import uvicorn
from fastapi import FastAPI, Path, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from langchain_core.runnables import Runnable
from pydantic import BaseModel

from flomo import (
    STAGE_SEARCH,
    STAGE_WRITE,
    FlomoError,
    FlomoService,
    FlomoSettings,
    Note,
    NoteIdInput,
    SearchNotesInput,
    WriteNoteInput,
    build_delete_chain,
    build_read_chain,
    build_search_chain,
    build_tools,
    build_write_chain,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("langchain_impl.server")

# 进程级单例：配置与业务实例在导入时创建一次。
# 好处是链可以复用同一份 service（共享内存库与重试配置）；代价是配置变更需要重启进程，
# 这也是测试用 monkeypatch 直接改 ``settings.api_url`` 的原因。
settings = FlomoSettings.from_env()
service = FlomoService(settings)

# 阶段表：打开流式工具的服务端契约，测试与客户端都以此断言进度序列。
# key 必须与 flomo.py 中链节点的 run_name 完全一致，value 与 STAGE_WRITE / STAGE_SEARCH 同源。
STAGE_MAP: dict[str, dict[str, tuple[int, int, str]]] = {
    "write_note": STAGE_WRITE,
    "search_note": STAGE_SEARCH,
}

# 构建期一次性组装链，避免每请求重建（Runnable 无状态，可安全复用）。
# 每请求重建会重复构造 Runnable 图，且 with_retry 配置也要重新解析，属于无谓开销。
WRITE_CHAIN: Runnable = build_write_chain(service)
SEARCH_CHAIN: Runnable = build_search_chain(service)
READ_CHAIN: Runnable = build_read_chain(service)
DELETE_CHAIN: Runnable = build_delete_chain(service)
TOOLS = build_tools(service)

# 心跳间隔：队列在此时长内没有新事件就发一条注释帧，避免中间代理因"长时间无数据"掐连接。
HEARTBEAT_S = float(os.getenv("SSE_HEARTBEAT_S", "10"))
# 整条链执行的总超时（含重试），防止上游一直挂起导致连接永不释放。
TOTAL_TIMEOUT_S = float(os.getenv("SSE_TOTAL_TIMEOUT_S", "60"))

# X-Accel-Buffering: no 用于关闭 nginx 一类反向代理的响应缓冲，
# 否则代理会先攒满缓冲区再下发，SSE 就退化成"一次性返回"。
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"}

app = FastAPI(title="flomo LangChain SSE Gateway", version="1.0.0")


# ---------------------------------------------------------------------------
# 中间件 / 异常处理
# ---------------------------------------------------------------------------
@app.middleware("http")
async def request_context(request: Request, call_next: Callable[[Request], Awaitable[Any]]) -> Any:
    """分配 / 透传 X-Request-ID，并记录访问日志与耗时。

    参数：
        request: 当前请求；若调用方已带 ``x-request-id`` 则复用它，便于跨服务串日志。
        call_next: FastAPI 的后续处理链。
    返回：
        原样返回下游响应，额外补上 ``x-request-id`` 响应头。
    异常：
        不吞异常——异常继续向上抛，交给已注册的 exception_handler 映射。
    """
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
    # 挂到 request.state 上，异常处理器即可在响应体里回带同一个 ID 用于排障。
    request.state.request_id = request_id
    started = time.perf_counter()
    response = await call_next(request)
    response.headers["x-request-id"] = request_id
    logger.info(
        "请求完成",
        extra={
            "request_id": request_id,
            "method": request.method,
            "path": request.url.path,
            "status": response.status_code,
            # 注意：SSE 响应到这里已返回 StreamingResponse 对象，耗时只代表"建立流"的时间。
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
        },
    )
    return response


def _error_body(request: Request, code: str, message: str) -> dict[str, Any]:
    """统一错误体：code 供程序判断，message 供人/模型阅读，request_id 供排障。"""
    return {"error": {"code": code, "message": message, "request_id": getattr(request.state, "request_id", "")}}


@app.exception_handler(FlomoError)
async def handle_flomo_error(request: Request, exc: FlomoError) -> JSONResponse:
    """业务异常 → 语义化状态码。

    映射规则由异常类自带（403 / 404 / 422 / 500 / 502），这里只负责记录日志并套统一错误体，
    这样新增业务异常时不必再改路由层。
    """
    logger.warning(
        "业务异常",
        # extra 的 key 不能叫 message（LogRecord 已占用，会抛 KeyError），所以用 detail。
        extra={"request_id": getattr(request.state, "request_id", ""), "code": exc.code, "detail": exc.message},
    )
    return JSONResponse(_error_body(request, exc.code, exc.message), status_code=exc.http_status)


@app.exception_handler(RequestValidationError)
async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    """参数校验失败 → 422，只回字段级原因，不回内部栈。

    把 ``loc`` 与 ``msg`` 拼成一行，客户端能直接看出是哪个字段不合法；
    这是流式端点"开流前拦截"的最终出口（一旦开流就只能用 error 帧了）。
    """
    details = "; ".join(
        f"{'.'.join(str(part) for part in err.get('loc', ()))}: {err.get('msg', '')}" for err in exc.errors()
    )
    return JSONResponse(_error_body(request, "invalid_request", details or "请求参数不合法"), status_code=422)


@app.exception_handler(Exception)
async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    """兜底 500：完整栈只进日志，响应体不泄露内部细节。"""
    logger.exception("未处理异常", extra={"request_id": getattr(request.state, "request_id", "")})
    return JSONResponse(_error_body(request, "internal_error", "服务内部错误"), status_code=500)


# ---------------------------------------------------------------------------
# SSE：把 Chain 事件流翻译成 SSE 帧
# ---------------------------------------------------------------------------
def _sse_frame(event: str, data: dict[str, Any], event_id: int) -> str:
    """序列化一帧 SSE：id + event + 单行 JSON data（保证空行分帧语义不被破坏）。

    参数：
        event: 事件名，取 ``progress`` / ``result`` / ``error``。
        data: 已可 JSON 序列化的载荷。
        event_id: 本次流内自增序号，客户端据此检测乱序/丢帧。
    返回：
        以空行结尾的完整帧文本。

    用 ``separators`` 去掉多余空格，并让 JSON 保持单行——多行 data 虽在 SSE 规范内，
    但会让"以空行判断帧边界"的实现更容易出错。
    """
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"id: {event_id}\nevent: {event}\ndata: {payload}\n\n"


def _dump(value: Any) -> Any:
    """把 Pydantic 模型 / 基本类型转成可 JSON 序列化结构。

    只处理实际会出现的两层（模型与列表），其余类型原样返回——
    链的输出只有 ``WriteNoteResult`` / ``SearchNotesResult`` 两种，无需通用序列化器。
    """
    if isinstance(value, BaseModel):
        return value.model_dump()
    if isinstance(value, list):
        return [_dump(item) for item in value]
    return value


async def _stream_chain(chain: Runnable, tool_name: str, payload: dict[str, Any]) -> AsyncIterator[str]:
    """消费 LangChain 事件流并输出 SSE 帧。

    参数：
        chain: 已构建好的链（``WRITE_CHAIN`` / ``SEARCH_CHAIN``）。
        tool_name: 与 ``STAGE_MAP`` 的 key 对应的工具名，同时作为根链 ``run_name``。
        payload: 已通过路由校验的入参。
    返回：
        异步生成器，产出已序列化的 SSE 帧字符串。
    异常：
        不向外抛——流内任何失败都转成 ``error`` 帧，因为 HTTP 状态码此时已发出 200。

    事件映射：
        - ``on_chain_start`` 且 name 在阶段表 → progress 帧（阶段序号、总数、文案）
        - 根链 ``on_chain_end``（parent_ids 为空）→ result 帧
        - 异常 → error 帧（config / permission / not_found / upstream / internal）

    为什么要 worker task + 队列：
        生成器里既要做"取事件"又要做"心跳"，直接 ``async for`` 会阻塞在链上，
        心跳无从发送；拆成 task 后生成器可用 ``wait_for`` 带超时等待，同时保持
        "客户端断连 → 取消 task → 取消链上 HTTP 调用"的级联取消。
    """
    stages = STAGE_MAP[tool_name]
    root_name = tool_name
    queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

    async def worker() -> None:
        """消费链事件，把 SSE 语义的终止事件压入队列。"""
        try:
            result: Any = None
            async with asyncio.timeout(TOTAL_TIMEOUT_S):  # 整段链执行的总超时（含内部重试）
                async for event in chain.astream_events(payload, version="v2"):
                    kind = event.get("event")
                    name = event.get("name")
                    if kind == "on_chain_start" and name in stages:
                        step, total, message = stages[name]
                        await queue.put(("progress", {"step": step, "total": total, "message": message}))
                    elif kind == "on_chain_end" and name == root_name and not event.get("parent_ids"):
                        # parent_ids 为空才能确认是"根链"结束；子链同名事件会带父 ID，需排除。
                        result = event.get("data", {}).get("output")
            # 链跑完却没有输出：说明事件流与链实现不一致，按内部错误兜底，避免返回空 result。
            if result is None:
                raise RuntimeError("Chain 结束但未拿到输出")
            await queue.put(("result", _dump(result)))
        except TimeoutError:
            # 注意：asyncio.timeout 在 3.11+ 抛的是内建 TimeoutError，需在 FlomoError 之前捕获。
            await queue.put(("error", {"code": "tool_timeout", "message": "业务执行超时"}))
        except FlomoError as exc:
            # 业务异常保留原始 code（config_error / permission_denied ...），便于客户端分支处理。
            await queue.put(("error", {"code": exc.code, "message": exc.message}))
        except Exception:  # noqa: BLE001 - 流内错误必须转成 error 事件，不能炸连接
            logger.exception("链式业务异常")
            await queue.put(("error", {"code": "internal_error", "message": "服务内部错误"}))
        finally:
            # 无论成功失败都投递哨兵，保证生成器一定能退出循环、释放连接。
            await queue.put(("done", None))

    task = asyncio.create_task(worker())
    event_id = 0
    try:
        while True:
            try:
                # 带超时等队列：超时即认为"暂时无进展"，改发心跳而不是让连接静默。
                kind, data = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_S)
            except asyncio.TimeoutError:
                # 心跳注释帧：客户端忽略，中间代理据此保持连接。
                yield ": ping\n\n"
                continue
            if kind == "done":
                break
            event_id += 1
            if kind == "progress":
                yield _sse_frame("progress", data, event_id)
            elif kind == "result":
                yield _sse_frame("result", data, event_id)
            else:
                yield _sse_frame("error", data, event_id)
    finally:
        # 客户端断连 / 生成器被取消：终止链消费，避免后台任务空转并占着上游连接。
        if not task.done():
            logger.info("流式连接关闭，取消链任务")
            task.cancel()
        # 抑制自身的 CancelledError：这是"我们主动取消"，不应向上冒泡成 500。
        with contextlib.suppress(asyncio.CancelledError):
            await task


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------
@app.get("/healthz")
async def healthz() -> dict[str, Any]:
    """存活探针：只反映进程与配置状态，不触达上游。

    返回：
        ``status`` 固定 ok；``api_url_configured`` 告知是否配了地址（未配也不影响探活成功）；
        ``engine`` 固定 ``langchain``，便于与 streamable_http 版本做对比。
    """
    return {"status": "ok", "api_url_configured": bool(settings.api_url), "engine": "langchain"}


@app.get("/v1/tools")
async def list_tools() -> dict[str, Any]:
    """工具清单：Schema 直接来自 LangChain 工具的 args_schema，与路由校验同源。

    返回：
        ``{"tools": [{name, description, streaming, input_schema}, ...]}``。
    ``streaming`` 描述了"该能力是否走 SSE 端点"：写/搜为 True，读/删为 False。
    """
    streaming = {"write_note": True, "search_note": True, "read_note": False, "delete_note": False}
    return {
        "tools": [
            {
                "name": tool.name,
                "description": tool.description,
                "streaming": streaming[tool.name],
                # 用 model_json_schema() 而不是手写 Schema，保证与 Pydantic 校验永远一致。
                "input_schema": tool.args_schema.model_json_schema(),
            }
            for tool in TOOLS
        ]
    }


@app.post("/v1/notes")
async def write_note(payload: WriteNoteInput) -> StreamingResponse:
    """写笔记：SSE 返回 validate → submit → finalize 三段进度与最终结果。

    参数：
        payload: 已由 FastAPI 校验的 ``WriteNoteInput``（非法请求在开流前就 422）。
    返回：
        ``text/event-stream`` 响应；帧序列为 3 条 progress + 1 条 result（或 error 收尾）。
    """
    return StreamingResponse(
        _stream_chain(WRITE_CHAIN, "write_note", payload.model_dump()),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@app.post("/v1/notes/search")
async def search_notes(payload: SearchNotesInput) -> StreamingResponse:
    """搜索：SSE 返回 validate → search 两段进度与命中列表。

    参数：
        payload: 已校验的 ``SearchNotesInput``。
    返回：
        ``text/event-stream`` 响应；帧序列为 2 条 progress + 1 条 result（或 error 收尾）。
    """
    return StreamingResponse(
        _stream_chain(SEARCH_CHAIN, "search_note", payload.model_dump()),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@app.get("/v1/notes/{note_id}", response_model=Note)
async def read_note(note_id: int = Path(..., ge=1, description="笔记 ID，必须为正整数")) -> Note:
    """读取单条笔记：单步链，一次性 JSON。

    ``ge=1`` 让 ``/v1/notes/0`` 直接得到 422（而不是走到业务层再报 404）；
    笔记不存在时由 ``NoteNotFoundError`` 映射成 404 + ``note_not_found``。
    """
    return await READ_CHAIN.ainvoke(NoteIdInput(id=note_id).model_dump())


@app.delete("/v1/notes/{note_id}")
async def delete_note(note_id: int = Path(..., ge=1, description="笔记 ID，必须为正整数")) -> dict[str, Any]:
    """删除笔记：单步链，一次性 JSON。

    ID=3 固定返回 403 ``permission_denied``（mock 的权限演示）；
    不存在的 ID 返回 404；成功返回 ``{"success": true, "message": ...}``。
    """
    result = await DELETE_CHAIN.ainvoke(NoteIdInput(id=note_id).model_dump())
    return _dump(result)


# ---------------------------------------------------------------------------
# 启动入口
# ---------------------------------------------------------------------------
def configure(api_url: str | None = None) -> None:
    """运行期覆盖配置（命令行优先于环境变量）。

    参数：
        api_url: 非空时覆盖 ``settings.api_url``；为空则保留环境变量里的值。
    返回：
        无。
    注意：
        只改单例 ``settings``，链持有的是同一个实例，因此下一次请求即可生效。
    """
    if api_url:
        settings.api_url = api_url


def main() -> None:
    """命令行入口：``python langchain-implementation/server.py --port 8766``。

    默认只监听 127.0.0.1（演示用途不暴露公网）；``--api-url`` 可临时覆盖环境变量。
    目录名含连字符无法 ``python -m`` 导入，所以提供这个脚本式入口。
    """
    parser = argparse.ArgumentParser(description="flomo LangChain SSE 服务端")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认仅本机")
    parser.add_argument("--port", type=int, default=8766, help="监听端口")
    parser.add_argument("--api-url", default=None, help="覆盖 FLOMO_API_URL")
    parser.add_argument("--log-level", default="info", help="uvicorn 日志级别")
    args = parser.parse_args()

    configure(args.api_url)
    logger.info("服务启动", extra={"host": args.host, "port": args.port, "api_url_configured": bool(settings.api_url)})
    uvicorn.run(app, host=args.host, port=args.port, log_level=args.log_level)


if __name__ == "__main__":  # pragma: no cover
    main()
