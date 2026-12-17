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
            # input 带上场景标题：DeepEval 的报告与失败列表都按 input 展示，
            # 只有 ID 时读报告要来回翻 cases.py，定位成本高。
            input=f"{self.scenario_id} {scenario_by_id(self.scenario_id).title}",
            actual_output=json.dumps(payload, ensure_ascii=False),
            # 期望值只留一个"应通过"的锚点：本套件的指标不读 expected_output，
            # 它纯粹是给人看的，写多了反而会让人误以为有语义比对。
            expected_output=json.dumps({"passed": True}, ensure_ascii=False),
            # DeepEval 的 completion_time 单位是**秒**；这里从毫秒换算，
            # 让 DeepEval 报告里的延迟数字与我们的观测口径一致。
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
    # log_level 调成 warning：场景会故意打 400/404/406，info 级日志会淹没真正的失败信息
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=lambda: asyncio.run(server.serve()), daemon=True)
    thread.start()

    # 轮询 `server.started` 而不是 sleep 一个固定时长：
    # 固定等待要么慢（保守取值）要么偶发连不上（取值偏小），都是不稳定的来源。
    deadline = time.time() + 10
    while not server.started and time.time() < deadline:
        time.sleep(0.02)
    if not server.started:
        raise RuntimeError("服务端未能在 10s 内启动")

    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        # 退出阶段必须确认线程真的结束：线程仍活着说明有连接没关，
        # 若默默放过，下一个场景会连到上一个残留实例上，失败现场就再也复现不了。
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

    # 用 `client.stream` 而不是 `client.post`：后者会等整个响应体收完，
    # 分块到达顺序与"事件是否逐条下发"就观察不到了，等于把待验证的传输特性测没了。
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
    # ① 测试目的：确认 initialize 能真的建立会话并下发 session id——
    #    后续每条业务请求都靠这个 id 路由，握手错了其它场景没有意义。
    # ② 验证点：客户端状态落到 CONNECTED、session id 非空、initialize 结果里有
    #    protocolVersion、以及 session 可用（能成功执行 tools/list）。
    # ③ 预期结果：四项同时成立才是真通过；任何一项不成立都说明握手契约被破坏。
    started = time.perf_counter()
    # 重试与退避都调小：本场景只测正常路径，慢重试会把"失败"拖成"超时"，掩盖真实原因
    client = StreamableHTTPClient(base, max_retries=1, backoff_base=0.05)
    try:
        info = await client.connect()
        tools = await client.call("tools/list")
        # 排序后比对而不是直接比列表：工具声明顺序属于实现细节，
        # 顺序变化不应让"能力等价"的改动误报失败。
        names = sorted(tool["name"] for tool in tools["tools"])
        elapsed = (time.perf_counter() - started) * 1000
        # 四个条件各有分工，缺一不可：
        # - state：证明 connect() 走完了 CONNECTING → CONNECTED 的收尾；
        # - session_id：服务端确实在响应头下发了会话，而不是客户端自己编了一个；
        # - protocolVersion：initialize 的 result 没被截断（只有状态没有内容等于没握手）；
        # - names：会话真的可用——只看 state 会漏掉"能握手但后续请求 404"的半坏状态。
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
    # ① 测试目的：close() 不能只是把本地状态改成 CLOSED，必须真的让服务端销毁会话。
    # ② 验证点：状态序列恰为 connected → closed，且用旧 session id 再调用一次返回 404。
    # ③ 预期结果：两者同时成立；若服务端没销毁，旧 id 还能用，就是"假关闭"（会话泄漏）。
    started = time.perf_counter()
    client = StreamableHTTPClient(base, max_retries=1, backoff_base=0.05)
    await client.connect()
    # 先留一份旧 id：close() 之后客户端会把内部 session_id 清掉，事后就取不到了
    session_id = client.session_id or ""
    states = [client.state.value]
    await client.close()
    states.append(client.state.value)

    # 这里故意用裸 httpx 而不是封装客户端复查：封装层对 404 会自动重登并重放，
    # 用它来验"会话已销毁"会把 404 吃掉，测出来永远是成功。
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
    # ① 测试目的：在 NEW 状态调用属于编程错误，客户端应在本地就拒绝，
    #    而不是把必然 404 的请求发出去（那会把编程错误伪装成"服务端拒绝"）。
    # ② 验证点：抛 RuntimeError，且 stats.requests 仍为 0（一个网络请求都没发出）。
    # ③ 预期结果：两者都成立才算真防护；只断言抛错会漏掉"先发请求再报错"的伪防护。
    started = time.perf_counter()
    client = StreamableHTTPClient(base, max_retries=1, backoff_base=0.05)
    raised: Optional[str] = None
    try:
        await client.call("ping")
    except RuntimeError as exc:
        # 只记类型不记消息：消息文案属于可调整的展示细节，绑死会让措辞改动误报失败
        raised = type(exc).__name__
    finally:
        await client.close()
    elapsed = (time.perf_counter() - started) * 1000
    # requests == 0 是本场景的关键断言：它证明拒绝发生在"发请求之前"，
    # 若实现改成先发请求再抛错，这里会立刻变红，而单纯的异常类型断言发现不了。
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
    # ① 测试目的：关闭流程常被 finally 与显式调用各触发一次，重复关闭不能抛错，
    #    也不能把状态改坏（否则异常路径上的清理会二次失败，掩盖真实错误）。
    # ② 验证点：两次 close 均不抛异常，最终状态仍为 CLOSED。
    # ③ 预期结果：errors 为空且状态为 closed；若第二次关闭抛错，说明没有幂等短路。
    started = time.perf_counter()
    client = StreamableHTTPClient(base, max_retries=1, backoff_base=0.05)
    await client.connect()
    errors: List[str] = []
    # 连关两次：第二次就是"重复关闭"的输入，不需要额外的构造
    for _ in range(2):
        try:
            await client.close()
        except Exception as exc:  # noqa: BLE001 - 这里就是要把异常暴露出来
            # 收集而不是直接让异常冒出去：一次失败也要把状态证据带回报告，
            # 直接抛出会让 Observation 缺失，报告里只剩一行 traceback
            errors.append(type(exc).__name__)
    elapsed = (time.perf_counter() - started) * 1000
    # 同时看"没抛错"和"状态正确"：只断言无异常会漏掉第二次 close 把状态改成 NEW 之类的问题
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
    # ① 测试目的：流式方法必须逐块推送进度、用同一 request id 收尾，且事件 id 连续
    #    （事件 id 是客户端断线续传的唯一定位依据，出现空洞就会漏数据）。
    # ② 验证点：进度 step 序列为 [1,2,3]、事件 id 严格递增无跳号、最终结果的 steps 与进度一致。
    # ③ 预期结果：三项同时成立；缺任何一项都意味着"看起来流完了但续传不可靠"。
    started = time.perf_counter()
    async with httpx.AsyncClient(timeout=10) as raw:
        session_id = await _raw_initialize(raw, base)
        # delay_ms 取 1（不为 0）：留一点间隔才能确认是"逐块下发"而不是一次性 flush，
        # 太小无间隔会和 JSON 一次性返回混淆，太大则拖慢整批耗时。
        event_ids, steps, final = await _stream_events(
            raw,
            base,
            session_id,
            {"jsonrpc": "2.0", "id": 2, "method": "tasks/stream", "params": {"steps": 3, "delay_ms": 1}},
        )
        # 显式 DELETE：场景本身会反复建会话，不清理会让会话表随场景数增长
        await raw.delete(f"{base}/mcp", headers={"mcp-session-id": session_id})
    elapsed = (time.perf_counter() - started) * 1000
    # 逐对比较相邻 id 是否恰好 +1：既排除跳号（丢事件）也排除回退/重复（id 分配非单调）。
    # 只检查"数量对得上"是不够的——数量对但 id 乱序，续传仍会重投或漏投。
    contiguous = all(b == a + 1 for a, b in zip(event_ids, event_ids[1:]))
    # 最终结果里的 steps 必须与进度块一致：这是"最后一帧不是早期快照"的证据，
    # 否则服务端可能把中间状态当最终结果返回，客户端会误判任务已提前完成。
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
    # ① 测试目的：steps 取允许的最大值，验证长流不会因为事件缓冲、超时或内存上限被截断。
    # ② 验证点：恰好收到 1..50 共 50 块，且有最终结果。
    # ③ 预期结果：两块都成立；少于 50 块说明长流被提前中断，没有最终结果说明收尾丢失。
    started = time.perf_counter()
    # 超时放宽到 30s：50 帧逐条下发本身就要占时间，
    # 沿用 10s 会把"慢但正确"判成失败，制造与实现无关的抖动。
    async with httpx.AsyncClient(timeout=30) as raw:
        session_id = await _raw_initialize(raw, base)
        # delay_ms=0：本场景测的是"块数上限"而不是节奏，不额外引入等待
        event_ids, steps, final = await _stream_events(
            raw,
            base,
            session_id,
            {"jsonrpc": "2.0", "id": 2, "method": "tasks/stream", "params": {"steps": 50, "delay_ms": 0}},
        )
        await raw.delete(f"{base}/mcp", headers={"mcp-session-id": session_id})
    elapsed = (time.perf_counter() - started) * 1000
    # 用完整序列比对而不是只数个数：数量对但顺序错（比如末尾丢一帧、中间补一帧）
    # 只数个数会放过，而续传依赖的恰恰是顺序与完整性。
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
    # ① 测试目的：steps 为 0（下界外）或 99（越过上界）时，必须在"开始流之前"就返回参数错误。
    #    若先开流再中途中断，客户端会拿到半截 SSE，无法判断是参数错还是网络断。
    # ② 验证点：两次都返回 JSON-RPC -32602，且响应 Content-Type 是 JSON 而非 text/event-stream。
    # ③ 预期结果：错误码与响应形态同时正确；只看错误码会漏掉"已经发出了 200 + SSE 头"的时序问题。
    started = time.perf_counter()
    codes: List[Any] = []
    content_types: List[str] = []
    async with httpx.AsyncClient(timeout=10) as raw:
        session_id = await _raw_initialize(raw, base)
        # 同时取上下界外的两个极值：只测 0 会漏掉"上限校验写成 <= 而不是 <"这类偏差
        for steps in (0, 99):
            resp = await raw.post(
                f"{base}/mcp",
                json={"jsonrpc": "2.0", "id": 5, "method": "tasks/stream", "params": {"steps": steps}},
                headers={**JSON_HEADERS, "mcp-session-id": session_id},
            )
            # 先记 Content-Type 再解析 body：一旦实现改成流式拒绝，此时 body 不是 JSON，
            # resp.json() 会抛错，先拿到响应类型才能在报告里说清"是形态错了"。
            content_types.append(resp.headers.get("content-type", ""))
            codes.append(resp.json().get("error", {}).get("code"))
        await raw.delete(f"{base}/mcp", headers={"mcp-session-id": session_id})
    elapsed = (time.perf_counter() - started) * 1000
    # "json" in content_type 是宽松匹配（容忍 charset 等参数），但足以区分
    # application/json 与 text/event-stream——后者不含 "json" 子串。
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
    # ① 测试目的：每个客户端应拥有独立会话，并发时服务端不能把 A 的响应写进 B 的流。
    # ② 验证点：5 路零错误、5 个 session id 互不相同、每个返回值与自己的输入一一对应。
    # ③ 预期结果：三者同时成立；只查"没报错"会漏掉串写（串写常常也是 200 成功响应）。
    started = time.perf_counter()
    clients = [StreamableHTTPClient(base, max_retries=1, backoff_base=0.05) for _ in range(5)]
    errors: List[str] = []

    async def one(index: int, client: StreamableHTTPClient) -> str:
        # 每个协程带自己的序号回显：返回值里出现别人的序号即为串写
        await client.connect()
        result = await client.call("tools/call", {"name": "echo", "arguments": {"text": f"mux-{index}"}})
        return result["content"][0]["text"]

    try:
        # return_exceptions=True 而不是默认的 fail-fast：要拿到全部 5 路结果才能判断
        # "是全部失败还是某一路被串写"，否则第一个异常就会丢掉其余证据。
        results = await asyncio.gather(
            *(one(index, client) for index, client in enumerate(clients)), return_exceptions=True
        )
    finally:
        for client in clients:
            await client.close()
    elapsed = (time.perf_counter() - started) * 1000

    texts: List[str] = []
    for item in results:
        # gather 的返回值可能是异常对象，逐个分流，避免把异常当成文本参与比对
        if isinstance(item, BaseException):
            errors.append(type(item).__name__)
        else:
            texts.append(item)
    sessions = [client.session_id for client in clients]
    # 三个断言缺一不可：
    # - 无错误：排除"串写被当成异常处理"的假阳性；
    # - 结果集合正确：值必须与输入一一对应（排序是为了去掉调度顺序的影响）；
    # - 会话唯一：session id 撞车意味着服务端把不同客户端路由到了同一会话，
    #   这种情况下结果可能偶然正确，但并发隔离已经破了。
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
    # ① 测试目的：同一会话内并发请求必须靠 request id 区分响应，
    #    验证"分配 id + 发送"这段关键区没有竞态（并发拿到重复 id 会互相串响应）。
    # ② 验证点：5 路零错误，且每个返回值与自己的输入严格对应、互不重复。
    # ③ 预期结果：集合相等即通过；若出现两份相同结果，说明有一路响应被顶替。
    started = time.perf_counter()
    client = StreamableHTTPClient(base, max_retries=1, backoff_base=0.05)
    await client.connect()
    try:
        # 全部打同一个 client：这里要压的就是"单会话多请求"的 id 分配，
        # 换成多个 client 就退化成 MUX-01 的会话隔离场景了。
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
    # 比对集合而非原始顺序：并发完成顺序本来就不确定，比顺序只会测到调度器。
    # 但如果结果"少一条、重复一条"（典型串写症状），集合比对能立刻发现。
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
    # ① 测试目的：报文解析失败属于协议层错误，必须返回 -32700 而不是 500，
    #    客户端据此才能判断"重试无用、要改请求"，而不是盲目重试。
    # ② 验证点：HTTP 400 且 JSON-RPC code 为 -32700（ParseError）。
    # ③ 预期结果：两者同时正确；只判 400 会把"返回 400 但 body 是 HTML"的脏响应放过。
    started = time.perf_counter()
    async with httpx.AsyncClient(timeout=5) as raw:
        # 直接发原始字节而不是 json=...：httpx 的 json 参数会做序列化，
        # 根本发不出非法 JSON，这里必须绕过它才能真正覆盖解析失败分支。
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
    # ① 测试目的：未实现的方法必须回 -32601（MethodNotFound），客户端据此判定不可重试；
    #    若错回 -32603（内部错误），客户端会误以为服务端故障而重试。
    # ② 验证点：错误码恰为 -32601。
    # ③ 预期结果：code == -32601；这里不断言 HTTP 状态码，因为协议允许 200 + error body。
    started = time.perf_counter()
    async with httpx.AsyncClient(timeout=5) as raw:
        session_id = await _raw_initialize(raw, base)
        # 先握手再发未知方法：没有会话时会被 404 拦在更前面，测不到"方法不存在"这条分支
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
    # ① 测试目的：工具名写错属于"调用方式错误"，必须回 -32602（InvalidParams），
    #    而不是包成工具级 isError——后者会让大模型以为是工具运行时故障，从而反复重试。
    # ② 验证点：错误码恰为 -32602。
    # ③ 预期结果：code == -32602；若回 -32601 说明把"工具不存在"误判成"方法不存在"。
    started = time.perf_counter()
    async with httpx.AsyncClient(timeout=5) as raw:
        session_id = await _raw_initialize(raw, base)
        # 注意这里是"命名空间存在、具体工具不存在"：与 ERR-02 的方法不存在是两条不同分支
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
    # ① 测试目的：tools/call 缺 name 时必须直接判参数非法，
    #    而不是落到工具注册表里抛 KeyError/内部错误（那会变成 500 + -32603）。
    # ② 验证点：错误码恰为 -32602，证明校验发生在查表之前。
    # ③ 预期结果：code == -32602；若得到 -32603 说明缺参走到了内部实现里。
    started = time.perf_counter()
    async with httpx.AsyncClient(timeout=5) as raw:
        session_id = await _raw_initialize(raw, base)
        # 只给 arguments 不给 name：这是"字段缺失"而不是"字段值错误"，是独立的一条校验分支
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
    # ① 测试目的：Accept 只声明 text/plain 时，服务端无法决定返回 JSON 还是 SSE，
    #    必须回 406 而不是"猜一个"——猜错会让客户端解析失败且难以定位。
    # ② 验证点：HTTP 状态码恰为 406。
    # ③ 预期结果：status == 406；若回 200 说明服务端忽略了 Accept，客户端可能收到无法解析的响应。
    started = time.perf_counter()
    async with httpx.AsyncClient(timeout=5) as raw:
        # 这里连会话都不建：内容协商属于传输层前置校验，应在会话校验之前拦下，
        # 若实现顺序反了，会先得到 400/404，从而暴露"校验顺序不合理"的问题。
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
    # ① 测试目的：批量里混入流式方法无法用单一 Content-Type 表达，必须只拒绝该条；
    #    空批量属于非法请求，必须 400 而不是当成"空结果"成功返回。
    # ② 验证点：正常批量返回 200 且 2 条响应、混入流式的那条错误码为 -32600、空批量 400。
    # ③ 预期结果：三个数字都对才算通过；只测正常批量会漏掉"拒绝粒度"与"空批量"两条边界。
    started = time.perf_counter()
    async with httpx.AsyncClient(timeout=5) as raw:
        session_id = await _raw_initialize(raw, base)
        # 分支 1：两条都是普通方法，整批应正常返回数组
        ok_batch = await raw.post(
            f"{base}/mcp",
            json=[{"jsonrpc": "2.0", "id": 11, "method": "ping"}, {"jsonrpc": "2.0", "id": 12, "method": "tools/list"}],
            headers={**JSON_HEADERS, "mcp-session-id": session_id},
        )
        # 分支 2：第二条是流式方法。正确行为是"整批按 JSON 返回，仅把流式那条判为非法"，
        # 而不是让整批失败——否则一个坏条目会连带废掉同批的正常请求。
        stream_batch = await raw.post(
            f"{base}/mcp",
            json=[
                {"jsonrpc": "2.0", "id": 13, "method": "ping"},
                {"jsonrpc": "2.0", "id": 14, "method": "tasks/stream", "params": {"steps": 2}},
            ],
            headers={**JSON_HEADERS, "mcp-session-id": session_id},
        )
        # 分支 3：空数组。JSON-RPC 规定批量至少一个元素，这里必须走 400 而不是返回 []
        empty = await raw.post(f"{base}/mcp", json=[], headers={**JSON_HEADERS, "mcp-session-id": session_id})
        await raw.delete(f"{base}/mcp", headers={"mcp-session-id": session_id})
    elapsed = (time.perf_counter() - started) * 1000

    bodies = ok_batch.json()
    stream_bodies = stream_batch.json()
    # 取第二条（下标 1）而不是遍历找错误：位置本身也是契约的一部分——
    # 批量响应顺序必须与请求顺序一致，客户端才能不提 id 也能对上号。
    stream_code = stream_bodies[1].get("error", {}).get("code")
    # 三个断言分别覆盖"正常批量的完整性""拒绝粒度""空批量的合法性"，
    # 任何一条放宽都会让批量语义的回归无声通过。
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
    # ① 测试目的：订阅推送必须绑定有效会话，避免匿名订阅拿到不属于自己的通知。
    # ② 验证点：不带头 → 400（缺必需参数）；带伪造 id → 404（会话不存在）。
    # ③ 预期结果：两个码必须"分开"——若伪造会话也回 400，客户端会误以为改个参数就能用，
    #    而实际是需要重新握手，两种错因必须可区分。
    started = time.perf_counter()
    async with httpx.AsyncClient(timeout=5) as raw:
        # 不带 mcp-session-id：属于"请求不完整"
        no_session = await raw.get(f"{base}/mcp", headers={"accept": "text/event-stream"})
        # 带一个格式合法但不存在的 id：属于"会话缺失"，语义上应回 404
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
    # ① 测试目的：断点续传头被污染时应按"无断点"处理并照常建流，
    #    而不是拒绝连接——这是可恢复瑕疵，硬拒会让一次头部污染永久断推送。
    # ② 验证点：GET 返回 200，且 0.4s 内没有回放任何历史事件（因为没有可信断点）。
    # ③ 预期结果：状态 200 且 replayed 为空；若回放了历史，说明实现把非法值当成了某个断点。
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
            # 只读 0.4s：推送流是长连接，不设上限会永久挂住；
            # timeout 到期即认为"该发的都发了"，这足以判定有没有回放。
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
    # ① 测试目的：服务端在给出最终结果前断开时，客户端必须报传输错误，
    #    绝不能把半截响应当成功（否则上层会拿不完整数据继续执行，副作用不可回滚）。
    # ② 验证点：抛出 TransportError 且消息含 "SSE"（指明是流提前结束，而非网络层错误）；
    #    同时非 JSON 事件被跳过、id 不匹配的结果进通知队列（不被误当本次返回值）。
    # ③ 预期结果：异常发生 + 至少收集到 2 条通知，两点一起证明"该忽略的忽略、该失败的失败"。
    started = time.perf_counter()
    # max_retries=0：本场景要观察的是"最终抛错"，允许重试会把这个结论搅成"重试后成功"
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
        # 三段事件发完即结束响应体，但没有任何一帧的 id 匹配本请求：
        # 这就精确复现了"流在结果到达前中断"，且不需要真的制造网络断开。
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode())

    client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    raised: Optional[str] = None
    try:
        await client.call("tools/call", {"name": "echo", "arguments": {"text": "x"}})
    except TransportError as exc:
        raised = str(exc)
    finally:
        # 换掉 MockTransport 后的连接池必须显式关闭，再换回普通 client：
        # 否则真实 close() 会在已关闭的池上抛错，污染后续场景。
        client.state = ClientState.CLOSED
        await client._client.aclose()
        client._client = httpx.AsyncClient()

    elapsed = (time.perf_counter() - started) * 1000
    notifications = len(client.notifications)
    # "SSE" in raised 用来区分故障层级：网络层错误与"流提前结束"都必须可区分，
    # 否则上层无法判断该重试（网络）还是该判定数据不可信（流中断）。
    # notifications >= 2 同时守住另一条契约：坏帧被跳过、不匹配帧进队列，而不是静默丢弃。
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
    # ① 测试目的：网络层瞬断应重试，但必须有上限，避免服务端故障时客户端雪崩式重试。
    # ② 验证点：最终抛 TransportError、重试次数恰好等于 max_retries、状态回到 NEW（可重连）。
    # ③ 预期结果：三者同时成立；少一次说明提前放弃，多一次说明上限没生效。
    started = time.perf_counter()
    # 指向一个刚释放的空闲端口而不是 base：连接必然被拒，且不会误打真实服务端。
    # 用 max_retries=2 + 0.02 退避，让"重试耗尽"在几十毫秒内完成，不拖慢整批。
    client = StreamableHTTPClient(f"http://127.0.0.1:{_free_port()}", max_retries=2, backoff_base=0.02)
    raised: Optional[str] = None
    try:
        await client.connect()
    except TransportError as exc:
        raised = type(exc).__name__
    elapsed = (time.perf_counter() - started) * 1000
    # 状态必须回到 NEW 而不是停在 CONNECTING：停在中间态会让客户端"既不能重试也不能用"，
    # 这类僵尸状态在长跑里极难排查，所以这里把它当硬约束断言。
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
    # ① 测试目的：服务端会话过期（404）时，客户端应重新握手并只重放一次，
    #    而不是把 404 当业务错误抛给上层——否则长连接里会话一过期就要人工重启。
    # ② 验证点：调用最终成功（ping 返回空结果）、session id 已更换、状态仍为 connected。
    # ③ 预期结果：三者同时成立；session 没换说明 404 被吞掉，状态不是 connected 说明重登后没收尾。
    started = time.perf_counter()
    client = StreamableHTTPClient(base, max_retries=2, backoff_base=0.02)
    await client.connect()
    old_session = client.session_id
    # 记下调用前的请求数：报告里用"增量"而不是绝对数，才能看出重放到底发生了几次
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

    # 断言"会话换了"：这是自动重登的核心证据，只看调用成功会漏掉"404 被当成幂等空结果"的实现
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
    # ① 测试目的：服务端短暂 5xx 时应按退避重试并最终成功，且拿到的必须是"重试后"的新响应。
    # ② 验证点：无异常、结果等于第二次响应体 {"ok": True}、retries 恰为 1。
    # ③ 预期结果：三者同时成立；若 retries 是 0，说明 503 被当成了正常响应（更危险）。
    started = time.perf_counter()
    # listen=False：关掉后台 GET 推送流，否则它也会打到 MockTransport 上，
    # 让 attempts 计数混入无关请求，"第几次业务请求"就不再可控。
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
            # 首次业务请求故意失败，第二次起返回成功：靠计数而不是靠时间控制，结果确定可复现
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
    # ① 测试目的：400 属于确定性错误，重试只会重复失败并放大服务端负载，必须一次都不重试。
    # ② 验证点：抛 JsonRpcError、stats.retries == 0、服务端只被打了 1 次（hits 长度为 1）。
    # ③ 预期结果：三者同时成立；"请求次数"是关键——retries 计数偶尔会被漏加，
    #    直接数 handler 命中次数才是不可伪造的证据。
    started = time.perf_counter()
    # max_retries=3 故意给足够大的额度：若实现有 bug 就会重试 3 次，差异被放大更好观察
    client = StreamableHTTPClient(base, max_retries=3, backoff_base=0.02)
    client.state = ClientState.CONNECTED
    client.session_id = "mock-session"
    hits: List[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        # 每次命中都记一笔：这是"到底发了几次"的独立计数，不依赖客户端自己上报的统计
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
    # 断言错误码非空而不是断言具体值：本场景关心"是否重试"，具体码的映射由 ERR/补测用例单独覆盖，
    # 在这里绑死会让错误码规则一调整就误报（关注点分离）。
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
    # ① 测试目的：在并发压力下采集吞吐与延迟分布，确认无错误且单请求延迟可控
    #    （证明"并发下没有锁竞争导致的雪崩"，而不是为了测出某个漂亮数字）。
    # ② 验证点：10 路全部成功、吞吐 >= 5 req/s、最慢单请求 <= 3000ms。
    # ③ 预期结果：三个门槛同时满足；门槛刻意留宽（见 PerformanceMetric 的阈值来源说明），
    #    只对数量级退化报警，避免慢速 CI 上的正常抖动造成误报。
    client = StreamableHTTPClient(base, max_retries=1, backoff_base=0.02)
    await client.connect()

    async def one(index: int) -> float:
        # 返回单请求耗时（毫秒）而不是结果内容：本场景关心预算，内容正确性由 MUX 场景覆盖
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
    # 吞吐 = 成功请求数 / 并发区间墙钟时间。分母用 wall 而不是各延迟之和：
    # 后者算出来的是"平均延迟的倒数"，并发一开始就失去意义。
    throughput = len(latencies) / wall if wall > 0 else 0.0
    worst = max(latencies) if latencies else 0.0
    return Observation(
        "PERF-01",
        "performance",
        # 四个条件：零错误、样本数齐（少一条说明某路被吞了）、吞吐下限、最慢上限。
        # "样本数齐"常被忽略：若实现把失败当成功返回一个非 float，latencies 会变少，
        # 此时吞吐分母仍按 10 算，就会得到一个虚假的高吞吐。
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
    # 键必须与 cases.SCENARIOS 的 scenario_id 完全一致：
    # 这里同时也是执行顺序（dict 保序），报告里的场景明细按此顺序输出，便于跨次对比。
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
    # 用集合比较而不是长度比较：长度相等但内容不同（漏一个、多一个）同样会漏测，
    # 只有逐个 ID 比对才能同时抓出"未实现"和"多余"两种漂移。
    if declared != implemented:
        missing = sorted(declared - implemented)
        extra = sorted(implemented - declared)
        raise AssertionError(f"场景与执行器不一致：未实现={missing}，多余={extra}")


async def _run_one(base: str, scenario_id: str) -> Observation:
    """执行单个场景，并把未预期异常收敛成失败观测（不中断整批）。"""
    executor = EXECUTORS[scenario_id]
    # 单独计时而不是复用执行器内部的 started：执行器异常时内部计时拿不到，
    # 外层计时能保证"失败场景也有耗时数据"，报告里的 P95 不会因失败而缺样本。
    started = time.perf_counter()
    try:
        return await executor(base)
    except Exception as exc:  # noqa: BLE001 - 单场景异常不应导致整批无结果
        elapsed = (time.perf_counter() - started) * 1000
        # 异常也转成 Observation 而不是向上抛：整批 23 条里炸掉一条，
        # 若直接中断就只剩一行 traceback，其它 22 条的健康状况全丢，无法判断影响面。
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
    # 整个批次共用一个服务端实例：既省掉 23 次启动开销，
    # 也让"会话表是否随场景增长"这类资源问题在长跑中被真实暴露（而不是每次从零开始）。
    with running_server() as base:
        # 串行遍历 EXECUTORS 的声明顺序，保证每次运行的执行顺序与报告顺序一致
        for scenario_id in EXECUTORS:
            observations.append(await _run_one(base, scenario_id))
    return observations
