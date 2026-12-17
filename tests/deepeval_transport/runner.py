"""场景执行器：起真实服务端、发真实请求、采集可断言的观测数据。

为什么用真实 uvicorn 而不是 ASGI 直连
------------------------------------
`httpx.ASGITransport` 会缓冲整个响应体，SSE 长连接在它上面读不到分块事件，
只能得到"看起来通过"的假象。本文件所有场景都在后台线程起真实 uvicorn（随机端口），
确保测的是真实 HTTP 分块传输、真实 TCP 断开与真实 404。

异常注入的两条路径
------------------
1. 真实路径：非法 JSON、未知方法、会话失效、Accept 不合法——直接打真实服务端；
2. 模拟路径：5xx 重试、半截 SSE 流——用 `httpx.MockTransport` 精确控制响应，
   否则要构造"第一次 503、第二次 200"这种时序需要额外服务端配合，成本高且不稳定。

观测数据的形态
--------------
每个场景返回一个 `Observation`，其中 `extra` 携带该场景的关键证据
（事件 id 序列、状态码、重试次数、每请求耗时……）。
指标负责**独立复核**这些证据，而不是直接相信 `passed` 字段——
否则执行器一有 bug，指标会全盘放行（这一点由 `metrics.self_check()` 守住）。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterator, List, Optional

import httpx
import uvicorn
from deepeval.test_case import LLMTestCase

from streamable_http.client import ClientState, StreamableHTTPClient
from streamable_http.protocol import INVALID_REQUEST, JsonRpcError, TransportError
from streamable_http.server import DemoRegistry, create_app

from .cases import scenario_by_id

JSON_HEADERS = {"accept": "application/json, text/event-stream", "content-type": "application/json"}


@dataclass
class Observation:
    """一条场景的执行结果。

    :param passed:      执行器自身的判定（指标会独立复核，不完全依赖它）
    :param detail:      人类可读的结论，失败时写清"期望 vs 实际"
    :param duration_ms: 该场景端到端耗时（并发场景为整体墙钟时间）
    :param extra:       结构化证据，供指标复核与报告展示
    """

    scenario_id: str
    category: str
    passed: bool
    detail: str
    duration_ms: float
    extra: Dict[str, Any] = field(default_factory=dict)

    def to_test_case(self) -> LLMTestCase:
        """转成 DeepEval 的单轮测试用例。

        数据装进 `actual_output`（JSON 文本）而不是拆成工具轨迹：
        这些场景断言的是协议行为（状态码、事件 id、重试次数），
        塞进 `tools_called` 会把语义扭曲成"工具调用"，反而让指标难以复核。
        """
        payload = {
            "scenario_id": self.scenario_id,
            "category": self.category,
            "passed": self.passed,
            "detail": self.detail,
            "extra": self.extra,
        }
        return LLMTestCase(
            input=f"{self.scenario_id} {scenario_by_id(self.scenario_id).title}",
            actual_output=json.dumps(payload, ensure_ascii=False),
            expected_output=json.dumps({"passed": True}, ensure_ascii=False),
            completion_time=self.duration_ms / 1000.0,
        )


# ============================================================================
# 服务端生命周期
# ============================================================================
def _free_port() -> int:
    """申请空闲端口，避免固定端口被占用导致场景间互相干扰。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@contextlib.contextmanager
def running_server() -> Iterator[str]:
    """在后台线程启动 demo 工具集服务端，产出基地址。

    用独立线程 + 独立事件循环隔离 uvicorn 生命周期，
    避免与场景自身的 `asyncio.run` 争用同一个 loop。
    """
    app = create_app(DemoRegistry())
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=lambda: asyncio.run(server.serve()), daemon=True)
    thread.start()

    deadline = time.time() + 10
    while not server.started and time.time() < deadline:
        time.sleep(0.02)
    if not server.started:
        raise RuntimeError("服务端未能在 10s 内启动")

    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        if thread.is_alive():
            raise RuntimeError("服务端线程未能退出，可能存在连接泄漏")


# ============================================================================
# 原始 HTTP 辅助（用于精确观察协议层细节）
# ============================================================================
async def _raw_initialize(client: httpx.AsyncClient, base: str) -> str:
    """裸握手，返回 session id。

    不用封装客户端：这里要拿未经包装的响应头与状态码，
    封装层会把 404 转成异常，反而看不清协议细节。
    """
    resp = await client.post(
        f"{base}/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        headers=JSON_HEADERS,
    )
    resp.raise_for_status()
    return resp.headers["mcp-session-id"]


async def _stream_events(
    client: httpx.AsyncClient, base: str, session_id: str, payload: Dict[str, Any]
) -> tuple[List[int], List[int], Optional[Dict[str, Any]]]:
    """发起一次流式请求，返回 (事件 id 列表, 进度 step 列表, 最终结果)。

    逐个解析 SSE 帧：`id:` 行拿事件 ID，`data:` 行拿 JSON-RPC 消息。
    带 id 的消息是结果，无 id 的是进度通知——这就是 Streamable HTTP 区分
    "中间事件"与"最终响应"的唯一依据。
    """
    event_ids: List[int] = []
    steps: List[int] = []
    final: Optional[Dict[str, Any]] = None

    async with client.stream(
        "POST", f"{base}/mcp", json=payload, headers={**JSON_HEADERS, "mcp-session-id": session_id}
    ) as response:
        async for line in response.aiter_lines():
            if line.startswith("id: "):
                event_ids.append(int(line[4:]))
            elif line.startswith("data: "):
                message = json.loads(line[6:])
                if "id" in message:
                    final = message
                else:
                    steps.append(message.get("params", {}).get("step"))

    return event_ids, steps, final


# ============================================================================
# 场景实现：每个函数返回 Observation
# ============================================================================
async def _conn_01(base: str) -> Observation:
    """CONN-01 握手与会话下发。"""
    started = time.perf_counter()
    client = StreamableHTTPClient(base, max_retries=1, backoff_base=0.05)
    try:
        info = await client.connect()
        tools = await client.call("tools/list")
        names = sorted(tool["name"] for tool in tools["tools"])
        elapsed = (time.perf_counter() - started) * 1000
        ok = (
            client.state is ClientState.CONNECTED
            and bool(client.session_id)
            and info["protocolVersion"]
            and names == ["echo", "stream_progress"]
        )
        return Observation(
            "CONN-01",
            "connection",
            ok,
            f"state={client.state.value} 工具={names}",
            elapsed,
            {"states": [client.state.value], "session_hint": (client.session_id or "")[:8], "tools": names},
        )
    finally:
        await client.close()


async def _conn_02(base: str) -> Observation:
    """CONN-02 显式关闭与失效校验。"""
    started = time.perf_counter()
    client = StreamableHTTPClient(base, max_retries=1, backoff_base=0.05)
    await client.connect()
    session_id = client.session_id or ""
    states = [client.state.value]
    await client.close()
    states.append(client.state.value)

    async with httpx.AsyncClient(timeout=5) as raw:
        resp = await raw.post(
            f"{base}/mcp",
            json={"jsonrpc": "2.0", "id": 9, "method": "ping"},
            headers={**JSON_HEADERS, "mcp-session-id": session_id},
        )
    elapsed = (time.perf_counter() - started) * 1000
    ok = states == ["connected", "closed"] and resp.status_code == 404
    return Observation(
        "CONN-02",
        "connection",
        ok,
        f"状态序列={states} 旧会话调用={resp.status_code}",
        elapsed,
        {"states": states, "post_close_status": resp.status_code},
    )


async def _conn_03(base: str) -> Observation:
    """CONN-03 未握手直接调用。"""
    started = time.perf_counter()
    client = StreamableHTTPClient(base, max_retries=1, backoff_base=0.05)
    raised: Optional[str] = None
    try:
        await client.call("ping")
    except RuntimeError as exc:
        raised = type(exc).__name__
    finally:
        await client.close()
    elapsed = (time.perf_counter() - started) * 1000
    ok = raised == "RuntimeError" and client.stats.requests == 0
    return Observation(
        "CONN-03",
        "connection",
        ok,
        f"异常={raised} 网络请求数={client.stats.requests}",
        elapsed,
        {"raised": raised, "requests": client.stats.requests},
    )


async def _conn_04(base: str) -> Observation:
    """CONN-04 重复 close 幂等。"""
    started = time.perf_counter()
    client = StreamableHTTPClient(base, max_retries=1, backoff_base=0.05)
    await client.connect()
    errors: List[str] = []
    for _ in range(2):
        try:
            await client.close()
        except Exception as exc:  # noqa: BLE001 - 这里就是要把异常暴露出来
            errors.append(type(exc).__name__)
    elapsed = (time.perf_counter() - started) * 1000
    return Observation(
        "CONN-04",
        "connection",
        not errors and client.state is ClientState.CLOSED,
        f"异常={errors} 状态={client.state.value}",
        elapsed,
        {"errors": errors, "states": [client.state.value]},
    )


async def _stream_01(base: str) -> Observation:
    """STREAM-01 进度流完整性与事件连续性（3 块 + 结果）。"""
    started = time.perf_counter()
    async with httpx.AsyncClient(timeout=10) as raw:
        session_id = await _raw_initialize(raw, base)
        event_ids, steps, final = await _stream_events(
            raw,
            base,
            session_id,
            {"jsonrpc": "2.0", "id": 2, "method": "tasks/stream", "params": {"steps": 3, "delay_ms": 1}},
        )
        await raw.delete(f"{base}/mcp", headers={"mcp-session-id": session_id})
    elapsed = (time.perf_counter() - started) * 1000
    contiguous = all(b == a + 1 for a, b in zip(event_ids, event_ids[1:]))
    ok = steps == [1, 2, 3] and contiguous and (final or {}).get("result", {}).get("steps") == 3
    return Observation(
        "STREAM-01",
        "streaming",
        ok,
        f"进度={steps} 事件id={event_ids} 最终={final is not None}",
        elapsed,
        {
            "event_ids": event_ids,
            "steps": steps,
            "contiguous": contiguous,
            "final_steps": (final or {}).get("result", {}).get("steps"),
        },
    )


async def _stream_02(base: str) -> Observation:
    """STREAM-02 进度块数上限（50 块）。"""
    started = time.perf_counter()
    async with httpx.AsyncClient(timeout=30) as raw:
        session_id = await _raw_initialize(raw, base)
        event_ids, steps, final = await _stream_events(
            raw,
            base,
            session_id,
            {"jsonrpc": "2.0", "id": 2, "method": "tasks/stream", "params": {"steps": 50, "delay_ms": 0}},
        )
        await raw.delete(f"{base}/mcp", headers={"mcp-session-id": session_id})
    elapsed = (time.perf_counter() - started) * 1000
    ok = steps == list(range(1, 51)) and final is not None
    return Observation(
        "STREAM-02",
        "streaming",
        ok,
        f"收到 {len(steps)} 块，最终结果={'有' if final else '无'}",
        elapsed,
        {
            "event_ids": event_ids,
            "steps_count": len(steps),
            "final_steps": (final or {}).get("result", {}).get("steps"),
        },
    )


async def _stream_03(base: str) -> Observation:
    """STREAM-03 进度参数越界拒绝（0 与 99）。"""
    started = time.perf_counter()
    codes: List[Any] = []
    content_types: List[str] = []
    async with httpx.AsyncClient(timeout=10) as raw:
        session_id = await _raw_initialize(raw, base)
        for steps in (0, 99):
            resp = await raw.post(
                f"{base}/mcp",
                json={"jsonrpc": "2.0", "id": 5, "method": "tasks/stream", "params": {"steps": steps}},
                headers={**JSON_HEADERS, "mcp-session-id": session_id},
            )
            content_types.append(resp.headers.get("content-type", ""))
            codes.append(resp.json().get("error", {}).get("code"))
        await raw.delete(f"{base}/mcp", headers={"mcp-session-id": session_id})
    elapsed = (time.perf_counter() - started) * 1000
    ok = codes == [-32602, -32602] and all("json" in item for item in content_types)
    return Observation(
        "STREAM-03",
        "streaming",
        ok,
        f"错误码={codes} 响应类型={['json' if 'json' in c else c for c in content_types]}",
        elapsed,
        {"codes": codes, "content_types": content_types},
    )


async def _mux_01(base: str) -> Observation:
    """MUX-01 独立会话并发隔离（5 客户端）。"""
    started = time.perf_counter()
    clients = [StreamableHTTPClient(base, max_retries=1, backoff_base=0.05) for _ in range(5)]
    errors: List[str] = []

    async def one(index: int, client: StreamableHTTPClient) -> str:
        await client.connect()
        result = await client.call("tools/call", {"name": "echo", "arguments": {"text": f"mux-{index}"}})
        return result["content"][0]["text"]

    try:
        results = await asyncio.gather(
            *(one(index, client) for index, client in enumerate(clients)), return_exceptions=True
        )
    finally:
        for client in clients:
            await client.close()
    elapsed = (time.perf_counter() - started) * 1000

    texts: List[str] = []
    for item in results:
        if isinstance(item, BaseException):
            errors.append(type(item).__name__)
        else:
            texts.append(item)
    sessions = [client.session_id for client in clients]
    ok = not errors and sorted(texts) == sorted(f"mux-{index}" for index in range(5)) and len(set(sessions)) == 5
    return Observation(
        "MUX-01",
        "multiplex",
        ok,
        f"成功={len(texts)} 错误={errors} 会话唯一={len(set(sessions)) == 5}",
        elapsed,
        {"errors": errors, "sessions_unique": len(set(sessions)) == 5, "results": sorted(texts)},
    )


async def _mux_02(base: str) -> Observation:
    """MUX-02 单会话并发请求复用（5 路并发调用）。"""
    started = time.perf_counter()
    client = StreamableHTTPClient(base, max_retries=1, backoff_base=0.05)
    await client.connect()
    try:
        results = await asyncio.gather(
            *(
                client.call("tools/call", {"name": "echo", "arguments": {"text": f"same-{index}"}})
                for index in range(5)
            ),
            return_exceptions=True,
        )
    finally:
        await client.close()
    elapsed = (time.perf_counter() - started) * 1000

    texts: List[str] = []
    errors: List[str] = []
    for item in results:
        if isinstance(item, BaseException):
            errors.append(type(item).__name__)
        else:
            texts.append(item["content"][0]["text"])
    ok = not errors and sorted(texts) == sorted(f"same-{index}" for index in range(5))
    return Observation(
        "MUX-02",
        "multiplex",
        ok,
        f"成功={len(texts)} 错误={errors} 乱序错配={'无' if ok else '有'}",
        elapsed,
        {"errors": errors, "results": sorted(texts)},
    )


async def _err_01(base: str) -> Observation:
    """ERR-01 非法 JSON 报文 → 400 / -32700。"""
    started = time.perf_counter()
    async with httpx.AsyncClient(timeout=5) as raw:
        resp = await raw.post(f"{base}/mcp", content=b"{bad json", headers=JSON_HEADERS)
    elapsed = (time.perf_counter() - started) * 1000
    code = resp.json().get("error", {}).get("code")
    return Observation(
        "ERR-01",
        "error",
        resp.status_code == 400 and code == -32700,
        f"HTTP={resp.status_code} 错误码={code}",
        elapsed,
        {"status": resp.status_code, "code": code},
    )


async def _err_02(base: str) -> Observation:
    """ERR-02 未知方法 → -32601。"""
    started = time.perf_counter()
    async with httpx.AsyncClient(timeout=5) as raw:
        session_id = await _raw_initialize(raw, base)
        resp = await raw.post(
            f"{base}/mcp",
            json={"jsonrpc": "2.0", "id": 3, "method": "no/such", "params": {}},
            headers={**JSON_HEADERS, "mcp-session-id": session_id},
        )
        await raw.delete(f"{base}/mcp", headers={"mcp-session-id": session_id})
    elapsed = (time.perf_counter() - started) * 1000
    code = resp.json().get("error", {}).get("code")
    return Observation(
        "ERR-02", "error", code == -32601, f"错误码={code}", elapsed, {"status": resp.status_code, "code": code}
    )


async def _err_03(base: str) -> Observation:
    """ERR-03 未知工具 → -32602。"""
    started = time.perf_counter()
    async with httpx.AsyncClient(timeout=5) as raw:
        session_id = await _raw_initialize(raw, base)
        resp = await raw.post(
            f"{base}/mcp",
            json={"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "nope", "arguments": {}}},
            headers={**JSON_HEADERS, "mcp-session-id": session_id},
        )
        await raw.delete(f"{base}/mcp", headers={"mcp-session-id": session_id})
    elapsed = (time.perf_counter() - started) * 1000
    code = resp.json().get("error", {}).get("code")
    return Observation(
        "ERR-03", "error", code == -32602, f"错误码={code}", elapsed, {"status": resp.status_code, "code": code}
    )


async def _err_04(base: str) -> Observation:
    """ERR-04 缺少工具名 → -32602。"""
    started = time.perf_counter()
    async with httpx.AsyncClient(timeout=5) as raw:
        session_id = await _raw_initialize(raw, base)
        resp = await raw.post(
            f"{base}/mcp",
            json={"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"arguments": {}}},
            headers={**JSON_HEADERS, "mcp-session-id": session_id},
        )
        await raw.delete(f"{base}/mcp", headers={"mcp-session-id": session_id})
    elapsed = (time.perf_counter() - started) * 1000
    code = resp.json().get("error", {}).get("code")
    return Observation(
        "ERR-04", "error", code == -32602, f"错误码={code}", elapsed, {"status": resp.status_code, "code": code}
    )


async def _err_05(base: str) -> Observation:
    """ERR-05 Accept 头不合法 → 406。"""
    started = time.perf_counter()
    async with httpx.AsyncClient(timeout=5) as raw:
        resp = await raw.post(
            f"{base}/mcp",
            json={"jsonrpc": "2.0", "id": 7, "method": "ping"},
            headers={"accept": "text/plain", "content-type": "application/json"},
        )
    elapsed = (time.perf_counter() - started) * 1000
    return Observation(
        "ERR-05", "error", resp.status_code == 406, f"HTTP={resp.status_code}", elapsed, {"status": resp.status_code}
    )


async def _err_06(base: str) -> Observation:
    """ERR-06 批量请求语义（正常 2 条 / 流式拒绝 / 空批量 400）。"""
    started = time.perf_counter()
    async with httpx.AsyncClient(timeout=5) as raw:
        session_id = await _raw_initialize(raw, base)
        ok_batch = await raw.post(
            f"{base}/mcp",
            json=[{"jsonrpc": "2.0", "id": 11, "method": "ping"}, {"jsonrpc": "2.0", "id": 12, "method": "tools/list"}],
            headers={**JSON_HEADERS, "mcp-session-id": session_id},
        )
        stream_batch = await raw.post(
            f"{base}/mcp",
            json=[
                {"jsonrpc": "2.0", "id": 13, "method": "ping"},
                {"jsonrpc": "2.0", "id": 14, "method": "tasks/stream", "params": {"steps": 2}},
            ],
            headers={**JSON_HEADERS, "mcp-session-id": session_id},
        )
        empty = await raw.post(f"{base}/mcp", json=[], headers={**JSON_HEADERS, "mcp-session-id": session_id})
        await raw.delete(f"{base}/mcp", headers={"mcp-session-id": session_id})
    elapsed = (time.perf_counter() - started) * 1000

    bodies = ok_batch.json()
    stream_bodies = stream_batch.json()
    stream_code = stream_bodies[1].get("error", {}).get("code")
    ok = (
        ok_batch.status_code == 200 and len(bodies) == 2 and stream_code == INVALID_REQUEST and empty.status_code == 400
    )
    return Observation(
        "ERR-06",
        "error",
        ok,
        f"正常批量={len(bodies)} 条，流式条目错误码={stream_code}，空批量={empty.status_code}",
        elapsed,
        {"batch_size": len(bodies), "stream_code": stream_code, "empty_status": empty.status_code},
    )


async def _err_07(base: str) -> Observation:
    """ERR-07 GET 推送流的会话校验（缺会话 400 / 伪造会话 404）。"""
    started = time.perf_counter()
    async with httpx.AsyncClient(timeout=5) as raw:
        no_session = await raw.get(f"{base}/mcp", headers={"accept": "text/event-stream"})
        fake = await raw.get(f"{base}/mcp", headers={"accept": "text/event-stream", "mcp-session-id": "forged-session"})
    elapsed = (time.perf_counter() - started) * 1000
    ok = no_session.status_code == 400 and fake.status_code == 404
    return Observation(
        "ERR-07",
        "error",
        ok,
        f"无会话={no_session.status_code} 伪造会话={fake.status_code}",
        elapsed,
        {"no_session": no_session.status_code, "fake": fake.status_code},
    )


async def _err_08(base: str) -> Observation:
    """ERR-08 非法 Last-Event-ID 容错（忽略并照常建流）。"""
    started = time.perf_counter()
    replayed: List[int] = []
    status = 0
    async with httpx.AsyncClient(timeout=5) as raw:
        session_id = await _raw_initialize(raw, base)
        async with raw.stream(
            "GET",
            f"{base}/mcp",
            headers={
                "accept": "text/event-stream",
                "mcp-session-id": session_id,
                "last-event-id": "not-a-number",
            },
        ) as response:
            status = response.status_code
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(0.4):
                    async for line in response.aiter_lines():
                        if line.startswith("id: "):
                            replayed.append(int(line[4:]))
        await raw.delete(f"{base}/mcp", headers={"mcp-session-id": session_id})
    elapsed = (time.perf_counter() - started) * 1000
    return Observation(
        "ERR-08",
        "error",
        status == 200 and replayed == [],
        f"GET={status} 回放事件={replayed}",
        elapsed,
        {"status": status, "replayed": replayed},
    )


async def _err_09(base: str) -> Observation:
    """ERR-09 半截 SSE 流 → TransportError（异常注入，用 MockTransport 精确控制）。"""
    started = time.perf_counter()
    client = StreamableHTTPClient(base, max_retries=0, backoff_base=0.01)
    # 直接进入已连接状态，绕过真实握手：本场景只关心 SSE 消费逻辑
    client.state = ClientState.CONNECTED
    client.session_id = "mock-session"

    body = (
        # 非 JSON 的事件：应被跳过并记日志
        "data: not-json\n\n"
        # 合法通知：应进入通知队列
        'data: {"jsonrpc":"2.0","method":"notifications/progress","params":{"step":1}}\n\n'
        # id 不匹配的结果：不应作为本次调用的返回值
        'data: {"jsonrpc":"2.0","id":999,"result":{"ok":true}}\n\n'
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode())

    client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    raised: Optional[str] = None
    try:
        await client.call("tools/call", {"name": "echo", "arguments": {"text": "x"}})
    except TransportError as exc:
        raised = str(exc)
    finally:
        client.state = ClientState.CLOSED
        await client._client.aclose()
        client._client = httpx.AsyncClient()

    elapsed = (time.perf_counter() - started) * 1000
    notifications = len(client.notifications)
    ok = raised is not None and "SSE" in raised and notifications >= 2
    return Observation(
        "ERR-09",
        "error",
        ok,
        f"异常={raised} 收集通知={notifications} 条",
        elapsed,
        {"raised": raised, "notifications": notifications, "sse_events": client.stats.sse_events},
    )


async def _retry_01(base: str) -> Observation:
    """RETRY-01 连接不可达重试耗尽。"""
    started = time.perf_counter()
    client = StreamableHTTPClient(f"http://127.0.0.1:{_free_port()}", max_retries=2, backoff_base=0.02)
    raised: Optional[str] = None
    try:
        await client.connect()
    except TransportError as exc:
        raised = type(exc).__name__
    elapsed = (time.perf_counter() - started) * 1000
    ok = raised == "TransportError" and client.stats.retries == 2 and client.state is ClientState.NEW
    return Observation(
        "RETRY-01",
        "retry",
        ok,
        f"异常={raised} 重试={client.stats.retries}/2 状态={client.state.value}",
        elapsed,
        {"raised": raised, "retries": client.stats.retries, "max_retries": 2, "states": [client.state.value]},
    )


async def _retry_02(base: str) -> Observation:
    """RETRY-02 会话失效自动重登（404 → 重新握手 → 重放一次）。"""
    started = time.perf_counter()
    client = StreamableHTTPClient(base, max_retries=2, backoff_base=0.02)
    await client.connect()
    old_session = client.session_id
    requests_before = client.stats.requests

    async with httpx.AsyncClient(timeout=5) as raw:
        # 服务端侧销毁会话，模拟过期；客户端本地仍持有旧 ID
        await raw.delete(f"{base}/mcp", headers={"mcp-session-id": old_session or ""})

    result = await client.call("ping")
    requests_after = client.stats.requests
    new_session = client.session_id
    state = client.state.value
    await client.close()
    elapsed = (time.perf_counter() - started) * 1000

    ok = result == {} and new_session != old_session and state == "connected"
    return Observation(
        "RETRY-02",
        "retry",
        ok,
        f"会话更换={'是' if new_session != old_session else '否'} 请求数增量={requests_after - requests_before}",
        elapsed,
        {
            "session_changed": new_session != old_session,
            "requests_delta": requests_after - requests_before,
            "retries": client.stats.retries,
        },
    )


async def _retry_03(base: str) -> Observation:
    """RETRY-03 5xx 退避后恢复（异常注入：首次 503，第二次 200）。"""
    started = time.perf_counter()
    client = StreamableHTTPClient(base, max_retries=2, backoff_base=0.02, listen=False)
    attempts: List[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content or b"{}")
        method = payload.get("method")
        # 握手与握手后的通知不计入故障序列：它们属于连接建立阶段，
        # 若在这里注入 503，测到的就是"握手失败"而不是"业务请求重试"。
        if method == "initialize":
            return httpx.Response(
                200,
                headers={"content-type": "application/json", "mcp-session-id": "mock-session"},
                json={"jsonrpc": "2.0", "id": payload.get("id"), "result": {"protocolVersion": "2025-03-26"}},
            )
        if method == "notifications/initialized":
            return httpx.Response(202)
        attempts.append(1)
        if len(attempts) == 1:
            return httpx.Response(503, text="temporarily unavailable")
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            json={"jsonrpc": "2.0", "id": payload.get("id"), "result": {"ok": True}},
        )

    client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    error: Optional[str] = None
    result: Any = None
    try:
        await client.connect()
        result = await client.call("ping")
    except Exception as exc:  # noqa: BLE001 - 失败要进报告而不是中断整批
        error = f"{type(exc).__name__}: {exc}"
    finally:
        await client.close()

    elapsed = (time.perf_counter() - started) * 1000
    # 结果内容必须是第二次响应的 {"ok": True}，这样才能证明"重试后拿到的是新响应"，
    # 而不是把第一次失败的返回当成了成功。
    ok = error is None and result == {"ok": True} and client.stats.retries == 1
    return Observation(
        "RETRY-03",
        "retry",
        ok,
        f"结果={result} 重试次数={client.stats.retries} 异常={error}",
        elapsed,
        {"retries": client.stats.retries, "result": result, "error": error, "attempts": len(attempts)},
    )


async def _retry_04(base: str) -> Observation:
    """RETRY-04 4xx 不重试（异常注入：直接 400）。"""
    started = time.perf_counter()
    client = StreamableHTTPClient(base, max_retries=3, backoff_base=0.02)
    client.state = ClientState.CONNECTED
    client.session_id = "mock-session"
    hits: List[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hits.append(1)
        return httpx.Response(400, text="bad request")

    client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    raised_code: Optional[int] = None
    try:
        await client.call("ping")
    except JsonRpcError as exc:
        raised_code = exc.code
    finally:
        client.state = ClientState.CLOSED
        await client._client.aclose()
        client._client = httpx.AsyncClient()

    elapsed = (time.perf_counter() - started) * 1000
    ok = raised_code is not None and client.stats.retries == 0 and len(hits) == 1
    return Observation(
        "RETRY-04",
        "retry",
        ok,
        f"错误码={raised_code} 重试={client.stats.retries} 请求次数={len(hits)}",
        elapsed,
        {"code": raised_code, "retries": client.stats.retries, "hits": len(hits)},
    )


async def _perf_01(base: str) -> Observation:
    """PERF-01 10 路并发吞吐与延迟。"""
    client = StreamableHTTPClient(base, max_retries=1, backoff_base=0.02)
    await client.connect()

    async def one(index: int) -> float:
        begin = time.perf_counter()
        await client.call("tools/call", {"name": "echo", "arguments": {"text": f"perf-{index}"}})
        return (time.perf_counter() - begin) * 1000

    try:
        # 吞吐只统计并发请求区间，排除握手与关闭的固定开销，
        # 否则 connect/close 的耗时会被摊进"吞吐"里，指标失去可比性。
        gather_started = time.perf_counter()
        results = await asyncio.gather(*(one(index) for index in range(10)), return_exceptions=True)
        wall = time.perf_counter() - gather_started
    finally:
        await client.close()

    latencies = [item for item in results if isinstance(item, float)]
    errors = [type(item).__name__ for item in results if isinstance(item, BaseException)]
    throughput = len(latencies) / wall if wall > 0 else 0.0
    worst = max(latencies) if latencies else 0.0
    return Observation(
        "PERF-01",
        "performance",
        not errors and len(latencies) == 10 and throughput >= 5.0 and worst <= 3000.0,
        f"成功={len(latencies)} 错误={errors} 吞吐={throughput:.1f} req/s 最慢={worst:.0f}ms",
        wall * 1000,
        {
            "latencies_ms": [round(item, 2) for item in latencies],
            "errors": errors,
            "throughput_rps": round(throughput, 2),
            "worst_ms": round(worst, 2),
        },
    )


# ============================================================================
# 注册表与批量执行
# ============================================================================
EXECUTORS: Dict[str, Callable[[str], Any]] = {
    "CONN-01": _conn_01,
    "CONN-02": _conn_02,
    "CONN-03": _conn_03,
    "CONN-04": _conn_04,
    "STREAM-01": _stream_01,
    "STREAM-02": _stream_02,
    "STREAM-03": _stream_03,
    "MUX-01": _mux_01,
    "MUX-02": _mux_02,
    "ERR-01": _err_01,
    "ERR-02": _err_02,
    "ERR-03": _err_03,
    "ERR-04": _err_04,
    "ERR-05": _err_05,
    "ERR-06": _err_06,
    "ERR-07": _err_07,
    "ERR-08": _err_08,
    "ERR-09": _err_09,
    "RETRY-01": _retry_01,
    "RETRY-02": _retry_02,
    "RETRY-03": _retry_03,
    "RETRY-04": _retry_04,
    "PERF-01": _perf_01,
}


def assert_registry_consistent() -> None:
    """启动校验：场景元数据与执行器必须一一对应。

    漏实现会让报告出现"从未执行"的假绿灯，多实现则是死代码，
    两类问题都必须在跑测试前就暴露，而不是等到读报告时才发现。
    """
    from .cases import scenario_ids

    declared, implemented = scenario_ids(), set(EXECUTORS)
    if declared != implemented:
        missing = sorted(declared - implemented)
        extra = sorted(implemented - declared)
        raise AssertionError(f"场景与执行器不一致：未实现={missing}，多余={extra}")


async def _run_one(base: str, scenario_id: str) -> Observation:
    """执行单个场景，并把未预期异常收敛成失败观测（不中断整批）。"""
    executor = EXECUTORS[scenario_id]
    started = time.perf_counter()
    try:
        return await executor(base)
    except Exception as exc:  # noqa: BLE001 - 单场景异常不应导致整批无结果
        elapsed = (time.perf_counter() - started) * 1000
        return Observation(
            scenario_id,
            scenario_by_id(scenario_id).category,
            False,
            f"执行异常：{type(exc).__name__}: {exc}",
            elapsed,
            {"error": f"{type(exc).__name__}: {exc}"},
        )


async def run_all() -> List[Observation]:
    """在同一个服务端实例上串行执行全部场景。

    串行而非并发的原因：并发场景内部自己会并发，外层再并发会让
    "延迟分布"混入别的场景的排队时间，指标就失去解释力。
    """
    assert_registry_consistent()
    observations: List[Observation] = []
    with running_server() as base:
        for scenario_id in EXECUTORS:
            observations.append(await _run_one(base, scenario_id))
    return observations
