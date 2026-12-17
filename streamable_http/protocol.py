"""Streamable HTTP 服务端与客户端的共享协议层。

本模块只放"双方必须一致"的东西，不放任何网络逻辑：
- JSON-RPC 2.0 消息构造与错误码（MCP 的载荷格式就是 JSON-RPC 2.0）
- Streamable HTTP 传输层的常量（端点、会话头、事件类型、协议版本）
- SSE（Server-Sent Events）单条事件的序列化函数

为什么单独拆一个文件而不是各写一份：
    客户端与服务端对"字段名、错误码、SSE 分帧格式"的任何一处不一致，
    都会表现为难以定位的协议错误（例如多一个空格导致 data 解析失败）。
    把这些常量收敛到一处，是这类传输层实现最基本的可维护性要求。

参考资料：MCP 规范 2025-03-26 版本的 Streamable HTTP 传输章节。
"""

from __future__ import annotations

import json
import secrets
from typing import Any, Dict, Optional

# ============================================================================
# 1. 协议常量
# ============================================================================
JSONRPC_VERSION = "2.0"
"""JSON-RPC 2.0 版本号，每条请求与响应都必须携带。"""

PROTOCOL_VERSION = "2025-03-26"
"""MCP 协议版本。Streamable HTTP 传输就是在这个版本引入的，用于取代旧的 HTTP+SSE 双端点方案。"""

MCP_ENDPOINT = "/mcp"
"""Streamable HTTP 的单一端点。

规范要求 POST（发送）、GET（接收服务端推送）、DELETE（终止会话）都打在同一个 URL 上，
由 HTTP 方法区分语义；这与旧方案"两个端点、两个连接"完全不同。
"""

SESSION_HEADER = "mcp-session-id"
"""会话标识头。

服务端在 initialize 响应里下发，客户端必须在后续每个请求里原样带回。
规范约定：服务端对不认识的会话返回 404，客户端据此重新初始化。
"""

LAST_EVENT_ID_HEADER = "last-event-id"
"""SSE 断线续传头。

客户端带着上次收到的事件 id 重连 GET 流，服务端从该 id 之后开始补发，
这是 Streamable HTTP 唯一内建的"至少一次"投递能力。
"""

CONTENT_TYPE_JSON = "application/json"
CONTENT_TYPE_SSE = "text/event-stream"

# JSON-RPC 2.0 标准错误码（服务端会用这些码回应异常，客户端据此决定是否重试）
PARSE_ERROR = -32700
"""收到的报文不是合法 JSON。属于客户端错误，重试同样的报文没有意义。"""

INVALID_REQUEST = -32600
"""报文是合法 JSON，但不是合法的 JSON-RPC 结构（缺 method、id 类型非法等）。"""

METHOD_NOT_FOUND = -32601
"""方法不存在。客户端重试没有意义。"""

INVALID_PARAMS = -32602
"""方法参数非法（缺字段、类型错、工具不存在等）。"""

INTERNAL_ERROR = -32603
"""服务端内部异常（未捕获异常的兜底码）。"""

SERVER_ERROR = -32000
"""实现自定义的服务端错误起点（规范允许 -32000 至 -32099 用于实现定义错误）。"""


class JsonRpcError(Exception):
    """JSON-RPC 业务错误。

    与"网络错误"的关键区别：它表示服务端**已经正常处理并明确拒绝**了这次调用。
    因此客户端绝不能把它当作可重试错误（重试只会得到同样的拒绝）。
    """

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.data = data


class TransportError(Exception):
    """传输层错误（连接失败、超时、5xx、SSE 流异常中断）。

    这类错误是"可能瞬时"的，客户端应当按指数退避重试。
    """


# ============================================================================
# 2. JSON-RPC 消息构造
# ============================================================================
def jsonrpc_request(request_id: int | str, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """构造一条 JSON-RPC 请求。

    :param request_id: 请求标识，服务端必须在响应里原样回填；同一连接内应单调递增
    :param method:     方法名，如 "tools/call"
    :param params:     参数字典；空参数时省略该字段（部分实现不接受 null）
    """
    message: Dict[str, Any] = {"jsonrpc": JSONRPC_VERSION, "id": request_id, "method": method}
    if params is not None:
        message["params"] = params
    return message


def jsonrpc_notification(method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """构造一条 JSON-RPC 通知。

    通知**没有 id**，接收方不得回复任何消息——Streamable HTTP 里它通常表现为
    SSE 流中的中间事件（例如进度上报）。
    """
    message: Dict[str, Any] = {"jsonrpc": JSONRPC_VERSION, "method": method}
    if params is not None:
        message["params"] = params
    return message


def jsonrpc_result(request_id: int | str, result: Any) -> Dict[str, Any]:
    """构造成功响应。"""
    return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "result": result}


def jsonrpc_error(request_id: int | str | None, code: int, message: str, data: Any = None) -> Dict[str, Any]:
    """构造错误响应。

    :param request_id: 解析失败时可能拿不到 id，此时规范允许填 null
    """
    error: Dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "error": error}


def new_session_id() -> str:
    """生成不可猜测的会话 ID。

    用 secrets 而不是 uuid4：会话 ID 是后续所有请求的唯一凭证，
    uuid4 虽然够用但 secrets 更明确地表达"这是安全敏感值"。
    """
    return secrets.token_urlsafe(24)


def message_id(message: Dict[str, Any]) -> Optional[int | str]:
    """安全地取出消息 id；返回 None 表示这是一条通知（规范禁止回复通知）。"""
    return message.get("id") if isinstance(message, dict) else None


# ============================================================================
# 3. SSE 事件序列化
# ============================================================================
def sse_event(payload: Dict[str, Any] | str, event_id: Optional[int] = None, event: Optional[str] = None) -> str:
    """把一条载荷编码成 SSE 帧文本。

    SSE 的帧格式是逐行文本，空行表示"事件结束"：
        id: 12
        event: message
        data: {"jsonrpc": "2.0", ...}
        <空行>

    注意事项：
    1. data 里不能出现裸换行——JSON 序列化后天然没有换行，所以直接 json.dumps 即可；
       如果传入的是多行字符串，会被拆成多个 data 行，接收端需要按规范用 \\n 拼接。
    2. 每行必须以 \\n 结尾，且帧尾必须有额外的一个空行，否则标准 SSE 客户端会一直等待，
       表现为"消息卡住不触发"。
    3. id 一旦给出，就必须单调递增并允许客户端在重连时回传，用于断点续传。
    """
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    lines = []
    if event_id is not None:
        lines.append(f"id: {event_id}")
    if event:
        lines.append(f"event: {event}")
    for line in text.split("\n"):
        lines.append(f"data: {line}")
    return "\n".join(lines) + "\n\n"


def sse_comment(text: str = "keep-alive") -> str:
    """生成 SSE 注释帧（以冒号开头）。

    注释帧不会触发任何事件回调，作用只是"往连接里写点字节"，
    防止中间代理（Nginx、云负载均衡）把长时间静默的连接判定为空闲并切断。
    """
    return f": {text}\n\n"
