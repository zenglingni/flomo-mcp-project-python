"""LangChain 版 flomo 流式 HTTP 服务端（FastAPI + SSE）。

实现思路
--------
1. 业务能力全部来自 ``flomo.py`` 的 LangChain Chain（``RunnableSequence``）；
2. 服务端用 ``chain.astream_events(version="v2")`` 消费链上事件：
   - ``on_chain_start`` 且 ``name`` 命中阶段表 → 输出 ``progress`` 帧；
   - 根链 ``on_chain_end`` 的 ``output`` → 输出 ``result`` 帧；
   - 任意异常 → 输出 ``error`` 帧（HTTP 已是 200，SSE 无法改状态码）。
3. 事件消费放在独立 task 中，通过队列交给生成器，从而支持心跳与客户端断连取消。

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

settings = FlomoSettings.from_env()
service = FlomoService(settings)

# 阶段表：打开流式工具的服务端契约，测试与客户端都以此断言进度序列
STAGE_MAP: dict[str, dict[str, tuple[int, int, str]]] = {
    "write_note": STAGE_WRITE,
    "search_note": STAGE_SEARCH,
}

# 构建期一次性组装链，避免每请求重建（Runnable 无状态，可安全复用）
WRITE_CHAIN: Runnable = build_write_chain(service)
SEARCH_CHAIN: Runnable = build_search_chain(service)
READ_CHAIN: Runnable = build_read_chain(service)
DELETE_CHAIN: Runnable = build_delete_chain(service)
TOOLS = build_tools(service)

HEARTBEAT_S = float(os.getenv("SSE_HEARTBEAT_S", "10"))
TOTAL_TIMEOUT_S = float(os.getenv("SSE_TOTAL_TIMEOUT_S", "60"))

SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"}

app = FastAPI(title="flomo LangChain SSE Gateway", version="1.0.0")


# ---------------------------------------------------------------------------
# 中间件 / 异常处理
# ---------------------------------------------------------------------------
@app.middleware("http")
async def request_context(request: Request, call_next: Callable[[Request], Awaitable[Any]]) -> Any:
    """分配 / 透传 X-Request-ID，并记录访问日志与耗时。"""
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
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
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
        },
    )
    return response


def _error_body(request: Request, code: str, message: str) -> dict[str, Any]:
    """统一错误体：code 供程序判断，message 供人/模型阅读，request_id 供排障。"""
    return {"error": {"code": code, "message": message, "request_id": getattr(request.state, "request_id", "")}}


@app.exception_handler(FlomoError)
async def handle_flomo_error(request: Request, exc: FlomoError) -> JSONResponse:
    """业务异常 → 语义化状态码。"""
    logger.warning(
        "业务异常",
        # extra 的 key 不能叫 message（LogRecord 已占用，会抛 KeyError）
        extra={"request_id": getattr(request.state, "request_id", ""), "code": exc.code, "detail": exc.message},
    )
    return JSONResponse(_error_body(request, exc.code, exc.message), status_code=exc.http_status)


@app.exception_handler(RequestValidationError)
async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    """参数校验失败 → 422，只回字段级原因，不回内部栈。"""
    details = "; ".join(
        f"{'.'.join(str(part) for part in err.get('loc', ()))}: {err.get('msg', '')}" for err in exc.errors()
    )
    return JSONResponse(_error_body(request, "invalid_request", details or "请求参数不合法"), status_code=422)


@app.exception_handler(Exception)
async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    """兜底 500：完整栈只进日志。"""
    logger.exception("未处理异常", extra={"request_id": getattr(request.state, "request_id", "")})
    return JSONResponse(_error_body(request, "internal_error", "服务内部错误"), status_code=500)


# ---------------------------------------------------------------------------
# SSE：把 Chain 事件流翻译成 SSE 帧
# ---------------------------------------------------------------------------
def _sse_frame(event: str, data: dict[str, Any], event_id: int) -> str:
    """序列化一帧 SSE：id + event + 单行 JSON data（保证空行分帧语义不被破坏）。"""
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"id: {event_id}\nevent: {event}\ndata: {payload}\n\n"


def _dump(value: Any) -> Any:
    """把 Pydantic 模型 / 基本类型转成可 JSON 序列化结构。"""
    if isinstance(value, BaseModel):
        return value.model_dump()
    if isinstance(value, list):
        return [_dump(item) for item in value]
    return value


async def _stream_chain(chain: Runnable, tool_name: str, payload: dict[str, Any]) -> AsyncIterator[str]:
    """消费 LangChain 事件流并输出 SSE 帧。

    - ``on_chain_start`` 且 name 在阶段表 → progress 帧（阶段序号、总数、文案）
    - 根链 ``on_chain_end``（parent_ids 为空）→ result 帧
    - 异常 → error 帧（config / permission / not_found / upstream / internal）

    事件消费在 worker task 里跑，生成器只负责取队列 + 心跳，
    这样客户端断连时可直接取消 worker，链上的 HTTP 调用也会随之取消。
    """
    stages = STAGE_MAP[tool_name]
    root_name = tool_name
    queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

    async def worker() -> None:
        """消费链事件，把 SSE 语义的终止事件压入队列。"""
        try:
            result: Any = None
            async with asyncio.timeout(TOTAL_TIMEOUT_S):  # 整段链执行的总超时
                async for event in chain.astream_events(payload, version="v2"):
                    kind = event.get("event")
                    name = event.get("name")
                    if kind == "on_chain_start" and name in stages:
                        step, total, message = stages[name]
                        await queue.put(("progress", {"step": step, "total": total, "message": message}))
                    elif kind == "on_chain_end" and name == root_name and not event.get("parent_ids"):
                        result = event.get("data", {}).get("output")
            if result is None:
                raise RuntimeError("Chain 结束但未拿到输出")
            await queue.put(("result", _dump(result)))
        except TimeoutError:
            await queue.put(("error", {"code": "tool_timeout", "message": "业务执行超时"}))
        except FlomoError as exc:
            await queue.put(("error", {"code": exc.code, "message": exc.message}))
        except Exception:  # noqa: BLE001 - 流内错误必须转成 error 事件，不能炸连接
            logger.exception("链式业务异常")
            await queue.put(("error", {"code": "internal_error", "message": "服务内部错误"}))
        finally:
            await queue.put(("done", None))

    task = asyncio.create_task(worker())
    event_id = 0
    try:
        while True:
            try:
                kind, data = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_S)
            except asyncio.TimeoutError:
                # 心跳注释帧：客户端忽略，中间代理据此保持连接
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
        # 客户端断连 / 生成器被取消：终止链消费，避免空转
        if not task.done():
            logger.info("流式连接关闭，取消链任务")
            task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------
@app.get("/healthz")
async def healthz() -> dict[str, Any]:
    """存活探针：只反映进程与配置状态，不触达上游。"""
    return {"status": "ok", "api_url_configured": bool(settings.api_url), "engine": "langchain"}


@app.get("/v1/tools")
async def list_tools() -> dict[str, Any]:
    """工具清单：Schema 直接来自 LangChain 工具的 args_schema，与路由校验同源。"""
    streaming = {"write_note": True, "search_note": True, "read_note": False, "delete_note": False}
    return {
        "tools": [
            {
                "name": tool.name,
                "description": tool.description,
                "streaming": streaming[tool.name],
                "input_schema": tool.args_schema.model_json_schema(),
            }
            for tool in TOOLS
        ]
    }


@app.post("/v1/notes")
async def write_note(payload: WriteNoteInput) -> StreamingResponse:
    """写笔记：SSE 返回 validate → submit → finalize 三段进度与最终结果。"""
    return StreamingResponse(
        _stream_chain(WRITE_CHAIN, "write_note", payload.model_dump()),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@app.post("/v1/notes/search")
async def search_notes(payload: SearchNotesInput) -> StreamingResponse:
    """搜索：SSE 返回 validate → search 两段进度与命中列表。"""
    return StreamingResponse(
        _stream_chain(SEARCH_CHAIN, "search_note", payload.model_dump()),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@app.get("/v1/notes/{note_id}", response_model=Note)
async def read_note(note_id: int = Path(..., ge=1, description="笔记 ID，必须为正整数")) -> Note:
    """读取单条笔记：单步链，一次性 JSON。"""
    return await READ_CHAIN.ainvoke(NoteIdInput(id=note_id).model_dump())


@app.delete("/v1/notes/{note_id}")
async def delete_note(note_id: int = Path(..., ge=1, description="笔记 ID，必须为正整数")) -> dict[str, Any]:
    """删除笔记：单步链，一次性 JSON。"""
    result = await DELETE_CHAIN.ainvoke(NoteIdInput(id=note_id).model_dump())
    return _dump(result)


# ---------------------------------------------------------------------------
# 启动入口
# ---------------------------------------------------------------------------
def configure(api_url: str | None = None) -> None:
    """运行期覆盖配置（命令行优先于环境变量）。"""
    if api_url:
        settings.api_url = api_url


def main() -> None:
    """命令行入口：``python langchain-implementation/server.py --port 8766``。"""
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
