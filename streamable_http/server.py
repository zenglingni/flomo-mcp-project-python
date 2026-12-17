"""基于 MCP Streamable HTTP 规范的服务端实现（传输层骨架 + 内置 demo 工具集）。

职责边界
--------
本模块只负责协议搬运：会话生命周期、SSE 分帧与心跳、事件续传、错误码翻译。
"工具从哪来"由 `ToolRegistry` 决定：
- 模块自带的 `DemoRegistry` 提供 echo / stream_progress，保证本文件可独立运行与自测；
- `flomo_bridge.FlomoRegistry` 把 `src/server.py` 的 FastMCP 工具挂到同一端点，
  使 stdio 与 Streamable HTTP 两种传输共享同一份业务实现，避免逻辑漂移。

设计目标
--------
1. 单一端点 `POST/GET/DELETE /mcp`，由 HTTP 方法区分"发送请求 / 订阅推送 / 终止会话"。
2. 响应二选一：普通方法返回 `application/json`，流式方法返回 `text/event-stream`（SSE）。
3. 会话管理：initialize 下发 `mcp-session-id`，后续请求必须携带；未知会话返回 404 让客户端重新握手。
4. 断线续传：会话内保留近期事件环形缓冲，GET 流带 `Last-Event-ID` 时从断点之后补发。
5. 异常不传染：单条消息解析失败 / 方法不存在 / 参数非法 / 未捕获异常，都降级为 JSON-RPC 错误，
   连接与会话保持可用。

为什么这样实现（与旧 HTTP+SSE 方案的差别）
------------------------------------------
旧方案需要两个端点、两条长连接，且服务端无法回到无状态模式。Streamable HTTP 把所有交互压到
一个 URL：POST 即可完成"请求-响应"，服务端需要主动推送时再让客户端 GET 一条 SSE 流。
好处是服务端可以完全无状态（不 GET 也能工作），也更容易穿过只允许短连接的网关。

注意事项
--------
- 本实现把会话保存在**进程内存**中，因此只适用于单 worker（`uvicorn --workers 1`）。
  多 worker / 多副本部署必须把 `SessionStore` 换成 Redis 之类的共享存储，否则请求会落到
  没有该会话的进程上并收到 404。
- SSE 响应必须禁用中间层缓冲（`X-Accel-Buffering: no`），否则 Nginx 会把事件攒到连接关闭才吐出，
  表现为"流式不流"。
- 会话 ID 是唯一凭证，本实现只做存在性校验；生产环境应叠加鉴权（Token / mTLS），
  并且不要把会话 ID 写进日志的明文行里。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Deque, Dict, List, Optional, Set

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from streamable_http.protocol import (
    CONTENT_TYPE_JSON,
    CONTENT_TYPE_SSE,
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    JSONRPC_VERSION,
    LAST_EVENT_ID_HEADER,
    MCP_ENDPOINT,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    PROTOCOL_VERSION,
    SERVER_ERROR,
    SESSION_HEADER,
    jsonrpc_error,
    jsonrpc_notification,
    jsonrpc_result,
    new_session_id,
    sse_comment,
    sse_event,
)

logger = logging.getLogger("streamable_http.server")

HISTORY_SIZE = 256
"""每个会话保留的事件条数上限。

这是"断线续传"与"内存占用"之间的权衡：保留越多，断线越久也能续上，但内存随会话数线性增长。
256 条足够覆盖分钟级抖动；更长时间的断线应被当作新会话处理。
"""

HEARTBEAT_SECONDS = 15.0
"""SSE 心跳间隔。

空闲连接如果长时间没有字节流动，会被负载均衡或 NAT 超时静默丢弃。
定期写一个 SSE 注释帧即可保活。
"""


# ============================================================================
# 1. 会话与事件缓冲
# ============================================================================
@dataclass
class Session:
    """一个 Streamable HTTP 会话。

    生命周期：initialize 创建 → 后续请求携带 session id → DELETE 或 TTL 过期销毁。
    """

    session_id: str
    created_at: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    next_event_id: int = 1
    """事件 ID 分配器。必须单调递增，客户端靠它做 `Last-Event-ID` 断点续传。"""

    history: Deque[str] = field(default_factory=lambda: deque(maxlen=HISTORY_SIZE))
    """已发送的 SSE 帧原文（含 id 行）。

    存原文而不是结构化对象，是为了续传时能逐字节还原，避免"重新序列化"引入字段顺序差异。
    """

    history_ids: Deque[int] = field(default_factory=lambda: deque(maxlen=HISTORY_SIZE))
    """与 history 一一对应的事件 ID，用于按 `Last-Event-ID` 定位起点。"""

    subscribers: Set[asyncio.Queue] = field(default_factory=set)
    """当前挂在该会话上的 GET 流队列（可能多个，例如桌面端与移动端同时订阅）。"""

    def touch(self) -> None:
        """刷新活跃时间，供 TTL 清理判断。"""
        self.last_seen = time.time()

    def new_event_id(self) -> int:
        """分配下一个事件 ID。"""
        event_id = self.next_event_id
        self.next_event_id += 1
        return event_id

    def publish(self, frame: str, event_id: int) -> None:
        """记录并广播一个 SSE 帧。

        两个动作必须同时做：
        - 写入历史 —— 让晚到或断线重连的 GET 流可以补发；
        - 投递队列 —— 让当前在线的订阅者立刻收到。
        """
        self.history.append(frame)
        self.history_ids.append(event_id)
        for queue in list(self.subscribers):
            try:
                queue.put_nowait(frame)
            except asyncio.QueueFull:
                # 订阅者消费太慢：丢弃这一条而不是阻塞发布方。
                # 实时推送场景下，过期事件的价值低于"不拖垮服务端"。
                logger.warning("订阅队列已满，丢弃事件 id=%s session=%s", event_id, self.session_id)

    def replay(self, last_event_id: Optional[int]) -> List[str]:
        """返回 `last_event_id` 之后的所有帧。

        :param last_event_id: 客户端上次收到的 ID；None 表示"我一条都没收到"，返回空列表
                              （不重放全部历史，避免新连接被历史消息淹没）
        """
        if last_event_id is None:
            return []
        frames: List[str] = []
        for event_id, frame in zip(self.history_ids, self.history):
            if event_id > last_event_id:
                frames.append(frame)
        return frames


class SessionStore:
    """会话表（进程内存版）。

    TTL 清理采用**惰性**策略：只在有请求进来时顺带清理，不额外起后台任务。
    这样没有请求时进程完全静默，也不会因为后台任务的异常把服务拖垮。
    """

    def __init__(self, ttl_seconds: float = 300.0, max_sessions: int = 100) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_sessions = max_sessions
        self._sessions: Dict[str, Session] = {}

    def create(self) -> Session:
        """创建会话。超过上限时先淘汰最久未活动的会话，避免内存无上限增长。"""
        self._purge_expired()
        if len(self._sessions) >= self.max_sessions:
            oldest = min(self._sessions.values(), key=lambda item: item.last_seen)
            logger.warning("会话数达到上限 %s，淘汰最久未活动的会话 %s", self.max_sessions, oldest.session_id)
            self._sessions.pop(oldest.session_id, None)
        session = Session(session_id=new_session_id())
        self._sessions[session.session_id] = session
        logger.info("创建会话 %s（当前 %s 个）", session.session_id, len(self._sessions))
        return session

    def get(self, session_id: Optional[str]) -> Optional[Session]:
        """按 ID 取出会话并刷新活跃时间；过期或不存在返回 None（调用方应回 404）。"""
        if not session_id:
            return None
        self._purge_expired()
        session = self._sessions.get(session_id)
        if session is not None:
            session.touch()
        return session

    def delete(self, session_id: Optional[str]) -> bool:
        """销毁会话，返回是否真的存在（用于决定 204 还是 404）。"""
        if not session_id:
            return False
        removed = self._sessions.pop(session_id, None)
        if removed is not None:
            logger.info("销毁会话 %s（剩余 %s 个）", session_id, len(self._sessions))
        return removed is not None

    def _purge_expired(self) -> None:
        """清理超过 TTL 未活动的会话。"""
        now = time.time()
        expired = [sid for sid, item in self._sessions.items() if now - item.last_seen > self.ttl_seconds]
        for sid in expired:
            self._sessions.pop(sid, None)
            logger.info("会话 %s 超过 %ss 未活动，已回收", sid, self.ttl_seconds)


STORE = SessionStore()
"""模块级会话表。uvicorn 单进程下等价于全局状态；多 worker 需替换为共享存储。"""


# ============================================================================
# 2. 业务方法（演示用：一个回显工具 + 一个流式进度方法）
# ============================================================================
TOOLS: List[Dict[str, Any]] = [
    {
        "name": "echo",
        "description": "原样回显一段文本，用于验证请求-响应链路",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string", "description": "要回显的文本"}},
            "required": ["text"],
        },
    },
    {
        "name": "stream_progress",
        "description": "分块上报进度，用于验证 SSE 流式传输",
        "inputSchema": {
            "type": "object",
            "properties": {
                "steps": {"type": "integer", "minimum": 1, "maximum": 50, "description": "进度块数"},
                "delay_ms": {"type": "integer", "minimum": 0, "maximum": 2000, "description": "每块间隔毫秒"},
            },
        },
    },
]


def _tool_echo(params: Dict[str, Any]) -> Dict[str, Any]:
    """同步工具：参数校验后直接返回。

    参数非法一律抛 ValueError，由上层统一翻译成 -32602，
    保证"客户端错误"与"服务端错误"在错误码上可区分。
    """
    text = params.get("text")
    if not isinstance(text, str) or not text:
        raise ValueError("参数 text 必须是非空字符串")
    return {"content": [{"type": "text", "text": text}]}


class ToolRegistry:
    """工具注册表接口：把"协议搬运"与"工具实现"解耦。

    解耦的动机：本项目已有基于 FastMCP 的 stdio Server（`src/server.py`），
    若把工具逻辑复制一份到传输层，两份实现会随时间漂移（改了一处忘另一处）。
    让传输层只依赖这个三方法接口后，同一套业务代码可以同时挂在 stdio 与 Streamable HTTP 上：
    - `DemoRegistry`：本文件内置，用于自测传输层本身；
    - `FlomoRegistry`：见 `flomo_bridge.py`，直接代理 `src/server.py` 的 FastMCP 工具。

    子类实现约定：
    - `call` 成功返回**可 JSON 序列化**的 MCP `tools/call` 结果；
    - 参数非法或工具不存在抛 `ValueError`，传输层翻译为 `-32602`（客户端错误）；
    - 其它异常由传输层兜底为 `-32603`，不会让会话不可用。
    """

    server_name: str = "streamable-http-demo-server"
    """initialize 响应里上报的服务名，便于客户端区分挂的是哪套工具集。"""

    async def list_tools(self) -> List[Dict[str, Any]]:
        """返回 MCP 工具定义列表（name / description / inputSchema）。"""
        raise NotImplementedError

    async def call(self, name: str, arguments: Dict[str, Any]) -> Any:
        """执行一次工具调用。"""
        raise NotImplementedError

    def is_streaming(self, name: str) -> bool:
        """该工具是否以 SSE 流式返回。

        返回 True 时由传输层统一实现"多事件 + 最终结果"的分块逻辑，
        注册表只需声明，不必关心 SSE 分帧、事件 ID 与心跳。
        """
        return False


class DemoRegistry(ToolRegistry):
    """内置演示工具集：`echo`（普通）与 `stream_progress`（流式）。"""

    server_name = "streamable-http-demo-server"

    async def list_tools(self) -> List[Dict[str, Any]]:
        return TOOLS

    async def call(self, name: str, arguments: Dict[str, Any]) -> Any:
        if name == "echo":
            return _tool_echo(arguments)
        raise ValueError(f"未知工具: {name}")

    def is_streaming(self, name: str) -> bool:
        return name == "stream_progress"


# ============================================================================
# 3. HTTP 处理
# ============================================================================
def _accepts(request: Request) -> bool:
    """校验 Accept 头。

    规范要求客户端同时声明 `application/json` 与 `text/event-stream`。
    放宽到兼容 `*/*`，是为了让 curl / 简单脚本也能调试；真实客户端应显式声明两者。
    """
    accept = request.headers.get("accept", "")
    return CONTENT_TYPE_JSON in accept or CONTENT_TYPE_SSE in accept or "*/*" in accept or accept == ""


def _sse_headers(session: Session) -> Dict[str, str]:
    """SSE 响应的公共头。三项都不能省：

    - `Cache-Control: no-cache`：防止中间缓存把事件流缓存成静态响应；
    - `Connection: keep-alive`：保持长连接语义；
    - `X-Accel-Buffering: no`：显式要求 Nginx 不缓冲，否则流式会退化成"攒一大块再吐"。
    """
    return {
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
        SESSION_HEADER: session.session_id,
    }


async def _stream_progress(session: Session, request_id: Any, params: Dict[str, Any]) -> StreamingResponse:
    """把一次调用变成 SSE 流：先若干条进度通知，最后一条带 id 的结果。

    实现要点：
    1. 每个事件都分配单调递增的事件 ID，并写入会话历史，使断线重连的 GET 流能补发；
    2. 生成器内部必须自己兜住异常——响应头一旦发出，就无法再改成 5xx，
       只能以一条 JSON-RPC 错误事件收尾；
    3. 客户端中途断开时 asyncio 会向生成器抛 CancelledError，必须原样上抛，
       否则协程无法正常取消，表现为连接泄漏。
    """
    steps = int(params.get("steps", 5))
    if not 1 <= steps <= 50:
        raise ValueError("参数 steps 必须在 1..50 之间")
    delay = max(0, int(params.get("delay_ms", 150))) / 1000.0
    text = str(params.get("text", ""))

    async def event_stream() -> AsyncIterator[str]:
        try:
            for index in range(1, steps + 1):
                await asyncio.sleep(delay)
                event_id = session.new_event_id()
                frame = sse_event(
                    jsonrpc_notification(
                        "notifications/progress",
                        {"requestId": request_id, "step": index, "total": steps, "text": text},
                    ),
                    event_id=event_id,
                    event="message",
                )
                session.publish(frame, event_id)
                yield frame

            event_id = session.new_event_id()
            final = sse_event(
                jsonrpc_result(request_id, {"steps": steps, "text": text}),
                event_id=event_id,
                event="message",
            )
            session.publish(final, event_id)
            yield final
        except asyncio.CancelledError:
            # 客户端提前关闭连接：属于正常路径，不记录为错误
            logger.info("流式响应被客户端取消 session=%s request=%s", session.session_id, request_id)
            raise
        except Exception as exc:  # noqa: BLE001 - 流已开始，只能以错误事件收尾
            logger.exception("流式响应异常 session=%s", session.session_id)
            event_id = session.new_event_id()
            yield sse_event(jsonrpc_error(request_id, INTERNAL_ERROR, f"流式处理失败: {exc}"), event_id=event_id)

    return StreamingResponse(event_stream(), media_type=CONTENT_TYPE_SSE, headers=_sse_headers(session))


async def _handle_single(session: Session, message: Dict[str, Any], registry: ToolRegistry) -> Response:
    """处理单条 JSON-RPC 消息，返回对应的 HTTP 响应。

    分支顺序即规范约定的处理顺序：通知 → 流式方法 → 普通方法 → 未知方法。
    """
    if message.get("jsonrpc") != JSONRPC_VERSION or not isinstance(message.get("method"), str):
        return JSONResponse(jsonrpc_error(message.get("id"), INVALID_REQUEST, "不是合法的 JSON-RPC 2.0 请求"))

    method = message["method"]
    raw_params = message.get("params")
    params: Dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
    request_id = message.get("id")
    is_notification = "id" not in message

    if is_notification:
        # 通知不得有响应体，用 202 表示"已接受、无内容"
        logger.debug("收到通知 %s", method)
        return Response(status_code=202)

    if method == "ping":
        return JSONResponse(jsonrpc_result(request_id, {}))

    if method == "tools/list":
        return JSONResponse(jsonrpc_result(request_id, {"tools": await registry.list_tools()}))

    if method == "tools/call":
        name = params.get("name")
        raw_arguments = params.get("arguments")
        if not isinstance(name, str) or not name:
            return JSONResponse(jsonrpc_error(request_id, INVALID_PARAMS, "参数 name 必须是非空字符串"))
        if raw_arguments is not None and not isinstance(raw_arguments, dict):
            return JSONResponse(jsonrpc_error(request_id, INVALID_PARAMS, "参数 arguments 必须是对象"))
        arguments: Dict[str, Any] = raw_arguments or {}

        if registry.is_streaming(name):
            # 注意：参数校验必须在构造 StreamingResponse 之前完成，
            # 因为流式响应一旦开始就无法再修改状态码或 Content-Type。
            try:
                return await _stream_progress(session, request_id, arguments)
            except ValueError as exc:
                return JSONResponse(jsonrpc_error(request_id, INVALID_PARAMS, str(exc)))

        try:
            return JSONResponse(jsonrpc_result(request_id, await registry.call(name, arguments)))
        except ValueError as exc:
            # 注册表用 ValueError 表达"客户端调用方式有问题"，对应 -32602
            return JSONResponse(jsonrpc_error(request_id, INVALID_PARAMS, str(exc)))

    if method == "tasks/stream":
        try:
            return await _stream_progress(session, request_id, params)
        except ValueError as exc:
            return JSONResponse(jsonrpc_error(request_id, INVALID_PARAMS, str(exc)))

    return JSONResponse(jsonrpc_error(request_id, METHOD_NOT_FOUND, f"未实现的方法: {method}"))


async def handle_post(request: Request, registry: ToolRegistry) -> Response:
    """POST /mcp：发送 JSON-RPC 消息（可为单条或批量）。

    会话规则：
    - `initialize` 不需要会话，处理成功后**创建**会话并通过响应头下发 ID；
    - 其余方法必须携带有效的 `mcp-session-id`，否则返回 404 —— 这是规范约定的
      "会话失效"信号，客户端收到后应重新 initialize，而不是把 404 当成业务错误重试。
    """
    if not _accepts(request):
        return JSONResponse(
            jsonrpc_error(None, INVALID_REQUEST, "Accept 必须包含 application/json 或 text/event-stream"),
            status_code=406,
        )

    raw = await request.body()
    try:
        payload = json.loads(raw or b"null")
    except json.JSONDecodeError as exc:
        # 解析失败连 id 都取不到，规范允许 id 为 null
        return JSONResponse(jsonrpc_error(None, PARSE_ERROR, f"JSON 解析失败: {exc}"), status_code=400)

    if isinstance(payload, list):
        return await _handle_batch(request, payload, registry)
    if not isinstance(payload, dict):
        return JSONResponse(jsonrpc_error(None, INVALID_REQUEST, "报文必须是对象或数组"), status_code=400)

    return await _handle_message(request, payload, registry)


async def _handle_message(request: Request, message: Dict[str, Any], registry: ToolRegistry) -> Response:
    """单条消息的统一入口：会话校验 → 分派 → 兜底异常。"""
    method = message.get("method")

    if method == "initialize":
        session = STORE.create()
        result = {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}, "streaming": True},
            "serverInfo": {"name": registry.server_name, "version": "1.0.0"},
            "sessionId": session.session_id,
        }
        response = JSONResponse(jsonrpc_result(message.get("id"), result))
        response.headers[SESSION_HEADER] = session.session_id
        return response

    session = STORE.get(request.headers.get(SESSION_HEADER))
    if session is None:
        # 404 是规范指定的"会话不存在/已过期"信号，客户端据此重新握手
        return JSONResponse(
            jsonrpc_error(message.get("id"), SERVER_ERROR, "会话不存在或已过期，请重新 initialize"),
            status_code=404,
        )

    try:
        return await _handle_single(session, message, registry)
    except Exception as exc:  # noqa: BLE001 - 兜底：任何未捕获异常都不能让连接或会话不可用
        logger.exception("处理消息失败 method=%s", method)
        return JSONResponse(jsonrpc_error(message.get("id"), INTERNAL_ERROR, f"服务端内部错误: {exc}"), status_code=500)


async def _handle_batch(request: Request, messages: List[Any], registry: ToolRegistry) -> Response:
    """批量请求。

    规范允许批量，但**流式方法不能出现在批量里**：一个 HTTP 响应只能有一种 Content-Type，
    批量中的 SSE 与其他 JSON 响应无法共存。因此批量中遇到流式方法直接判 -32600。
    """
    if not messages:
        return JSONResponse(jsonrpc_error(None, INVALID_REQUEST, "批量请求不能为空"), status_code=400)

    responses: List[Dict[str, Any]] = []
    for item in messages:
        if not isinstance(item, dict):
            responses.append(jsonrpc_error(None, INVALID_REQUEST, "批量元素必须是对象"))
            continue
        if item.get("method") == "tasks/stream" or (
            item.get("method") == "tools/call"
            and isinstance(item.get("params"), dict)
            and registry.is_streaming(str(item["params"].get("name")))
        ):
            responses.append(jsonrpc_error(item.get("id"), INVALID_REQUEST, "流式方法不支持批量调用"))
            continue
        result = await _handle_message(request, item, registry)
        body = json.loads(bytes(result.body).decode("utf-8")) if isinstance(result, JSONResponse) else None
        if body is not None:
            responses.append(body)
    return JSONResponse(responses)


async def handle_get(request: Request) -> Response:
    """GET /mcp：建立 SSE 长连接，接收服务端主动推送。

    三件事按顺序做：
    1. 校验会话（无会话 400、会话失效 404）；
    2. 若带 `Last-Event-ID`，先补发断点之后的历史事件；
    3. 进入循环：有事件就写、超时就写心跳注释帧，直到客户端断开。
    """
    session = STORE.get(request.headers.get(SESSION_HEADER))
    if session is None:
        return JSONResponse(
            jsonrpc_error(None, SERVER_ERROR, "GET 流缺少有效会话，请先 POST initialize"),
            status_code=400 if not request.headers.get(SESSION_HEADER) else 404,
        )

    raw_last_id = request.headers.get(LAST_EVENT_ID_HEADER)
    try:
        last_event_id = int(raw_last_id) if raw_last_id else None
    except ValueError:
        # 非法值当成"没有断点"处理，比直接 400 更宽容：这是可恢复的客户端瑕疵
        logger.warning("忽略非法的 Last-Event-ID: %r", raw_last_id)
        last_event_id = None

    queue: asyncio.Queue = asyncio.Queue(maxsize=HISTORY_SIZE)
    session.subscribers.add(queue)

    async def stream() -> AsyncIterator[str]:
        try:
            for frame in session.replay(last_event_id):
                yield frame
            while True:
                try:
                    yield await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_SECONDS)
                except asyncio.TimeoutError:
                    yield sse_comment()
        except asyncio.CancelledError:
            logger.info("GET 流被客户端关闭 session=%s", session.session_id)
            raise
        finally:
            # 必须移除，否则断开的连接会一直被 publish 遍历到（内存与 CPU 双重泄漏）
            session.subscribers.discard(queue)

    return StreamingResponse(stream(), media_type=CONTENT_TYPE_SSE, headers=_sse_headers(session))


async def handle_delete(request: Request) -> Response:
    """DELETE /mcp：显式终止会话。返回 204 表示已销毁，404 表示本来就不存在。"""
    if STORE.delete(request.headers.get(SESSION_HEADER)):
        return Response(status_code=204)
    return JSONResponse(jsonrpc_error(None, SERVER_ERROR, "会话不存在"), status_code=404)


async def _unhandled_error(request: Request, exc: Exception) -> JSONResponse:
    """应用级兜底：连路由层都没兜住的异常。"""
    logger.exception("未处理的应用级异常 path=%s", request.url.path)
    return JSONResponse(jsonrpc_error(None, INTERNAL_ERROR, f"服务端内部错误: {exc}"), status_code=500)


def create_app(registry: ToolRegistry) -> Starlette:
    """按给定工具集组装一个 Streamable HTTP 应用。

    同一个 `create_app` 可以创建多个互不干扰的应用实例（各自持有自己的 registry），
    会话表 `STORE` 仍是进程级共享——因为同一进程内会话 ID 全局唯一，共享不会串话。

    这里用闭包而不是 `functools.partial` 包 handler：Starlette 会把非函数对象
    当作 ASGI application 直接调用，`partial` 会导致路由分派出错。
    """

    async def post(request: Request) -> Response:
        return await handle_post(request, registry)

    return Starlette(
        routes=[
            # 同一端点三种方法，由 Starlette 按 method 分派
            Route(MCP_ENDPOINT, post, methods=["POST"]),
            Route(MCP_ENDPOINT, handle_get, methods=["GET"]),
            Route(MCP_ENDPOINT, handle_delete, methods=["DELETE"]),
        ],
        exception_handlers={Exception: _unhandled_error},
    )


app = create_app(DemoRegistry())
"""默认应用：挂 demo 工具集，保证本模块可独立运行与自测。"""


# ============================================================================
# 4. 独立运行入口
# ============================================================================
def main() -> None:
    """命令行启动入口。

    示例：
        python -m streamable_http.server --port 8765
        curl -sN -X POST localhost:8765/mcp -H 'content-type: application/json' \\
             -H 'accept: application/json, text/event-stream' \\
             -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}'
    """
    parser = argparse.ArgumentParser(description="Streamable HTTP 演示服务端")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认仅本机")
    parser.add_argument("--port", type=int, default=8765, help="监听端口")
    parser.add_argument("--ttl", type=float, default=300.0, help="会话空闲过期秒数")
    parser.add_argument("--max-sessions", type=int, default=100, help="最大会话数，超出淘汰最久未活动者")
    parser.add_argument("--log-level", default="info", help="uvicorn 日志级别")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.log_level == "debug" else logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    STORE.ttl_seconds = args.ttl
    STORE.max_sessions = args.max_sessions
    logger.info("端点 http://%s:%s%s（单 worker，会话存内存）", args.host, args.port, MCP_ENDPOINT)
    uvicorn.run(app, host=args.host, port=args.port, log_level=args.log_level)


if __name__ == "__main__":
    main()
