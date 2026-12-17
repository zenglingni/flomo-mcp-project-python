"""DeepEval 传输层测试的 pytest 门禁 + 覆盖率补测。

职责划分
--------
1. 门禁用例：确保 23 条场景全部通过、指标判别力自检全部通过；
2. 覆盖补测：场景不易覆盖到的分支（会话淘汰、TTL、CLI 入口、错误码映射、结果归一化）
   用便宜的单元用例补上，避免为了覆盖率去堆砌无意义的端到端场景。

为什么补测不放进 DeepEval 场景集
--------------------------------
场景集是"协议行为验收"，每条都要起真实服务端，成本高；
而"会话数超上限淘汰最旧"这类是纯内存逻辑，用单元测试更快更准。
两类测试目的不同，混在一起会让报告里的"场景通过率"含义变模糊。
"""

from __future__ import annotations

import asyncio
import os
import sys
import time

import httpx
import pytest

from streamable_http.client import StreamableHTTPClient
from streamable_http.protocol import (
    INVALID_PARAMS,
    INVALID_REQUEST,
    jsonrpc_error,
    jsonrpc_request,
    message_id,
    sse_event,
)
from streamable_http.server import STORE, SessionStore
from tests.deepeval_transport.cases import scenario_ids
from tests.deepeval_transport.metrics import build_metrics, self_check
from tests.deepeval_transport.runner import EXECUTORS, assert_registry_consistent, run_all


def test_scenario_registry_is_consistent() -> None:
    """场景元数据与执行器必须一一对应，否则报告会出现漏测假绿灯。"""
    # 先跑一致性校验再断言数量，顺序不能反：
    # 数量断言通过但集合不一致的情况下（改了一个 id 却仍是 23 条），
    # 一致性校验能给出"哪个 ID 缺失/多余"的具体信息，而数量断言只会说个数字不对。
    assert_registry_consistent()
    # 23 是硬编码常量而不是 len(scenario_ids())：这套断言的目的正是"防止场景被悄悄删掉"，
    # 若用 len() 自比，删掉一条场景后断言依然成立，等于没有门禁。
    # 代价是新增场景时需要同步改这里——这个"麻烦"本身也是一次人工确认。
    assert len(scenario_ids()) == len(EXECUTORS) == 23


@pytest.mark.asyncio
async def test_all_scenarios_pass() -> None:
    """23 条场景必须全部通过：这是本套件的核心门禁。"""
    observations = await run_all()
    # 先把全部失败收集起来再断言（而不是遇到第一个失败就 assert）：
    # 一次运行暴露全部问题，避免"修一条跑一次"的来回。
    failures = [f"{item.scenario_id}: {item.detail}" for item in observations if not item.passed]
    assert not failures, "存在失败场景：\n" + "\n".join(failures)
    # 与上一条用例重复核对数量：run_all 里若有场景被执行两次或跳过（例如注册表迭代逻辑改动），
    # 这里会变红，而"全部通过"的断言仍然成立——两个断言防的是不同的问题。
    assert len(observations) == 23


def test_metrics_have_discriminative_power() -> None:
    """指标必须能识别坏结果，否则"全部通过"毫无意义。"""
    checks = self_check()
    failed = [item for item in checks if not item["ok"]]
    assert not failed, f"以下自检未通过：{failed}"
    # 数量断言守住"指标被删/没注册"：自检只覆盖被 build_metrics 返回的指标，
    # 若某个指标忘了注册，它的 bad sample 也就不会被注入，自检依然全绿。
    assert len(build_metrics()) == 6


# ============================================================================
# 覆盖补测（纯内存/纯函数，不启服务端）
# ============================================================================
def test_session_store_evicts_oldest_when_full() -> None:
    """会话数达到上限时淘汰最久未活动者，防止内存无上限增长。"""
    # 这里改的是**模块级 STORE** 的配置：这是被测代码实际使用的单例，
    # 换新实例测不到"生产路径上的那个 STORE"，但代价是必须严格还原（见 finally）。
    original_max, original_ttl = STORE.max_sessions, STORE.ttl_seconds
    STORE.max_sessions, STORE.ttl_seconds = 1, 300.0
    try:
        first = STORE.create()
        # 刷新 first 的活跃时间，确保"最久未活动"判定有确定的比较基础
        # （不 get 的话，两个会话的 last_active 可能落在同一时间粒度上，淘汰谁不确定）
        assert STORE.get(first.session_id) is first
        second = STORE.create()
        # 核心断言：超限时必须"淘汰最旧"而不是"拒绝新建"。
        # 若实现改成超限报错，客户端会在会话数打满后彻底不可用（比淘汰更严重）。
        assert STORE.get(first.session_id) is None, "超限时应淘汰旧会话"
        assert STORE.get(second.session_id) is second
    finally:
        # 必须还原配置并清掉自建会话：
        # 状态跑偏的全局 STORE 会让后续用例（尤其是真实服务端场景）出现"莫名 404"，
        # 且失败现场与真正原因相距很远，极难排查。
        STORE.max_sessions, STORE.ttl_seconds = original_max, original_ttl
        STORE.delete(first.session_id)
        STORE.delete(second.session_id)


def test_session_store_ttl_expiry() -> None:
    """超过 TTL 未活动的会话必须被回收，否则会话表会无限膨胀。"""
    # 用独立实例而不是全局 STORE：本用例只需要很短的 TTL（0.05s），
    # 改全局会让并行的其它用例读到"会话瞬间过期"，属于不必要的污染。
    store = SessionStore(ttl_seconds=0.05, max_sessions=10)
    session = store.create()
    # 等待时间取 TTL 的 2 倍以上（0.12s > 0.1s）：小于 TTL 会偶发不失效，
    # 恰好等于 TTL 又会因时钟精度在边界上抖动。
    time.sleep(0.12)
    # 断言 get 返回 None 而不是直接查内部字典：过期回收必须发生在 get 路径上，
    # 否则"过期"只写在时间里，调用方仍然拿得到僵尸会话。
    assert store.get(session.session_id) is None


def test_server_cli_passes_options_to_uvicorn(monkeypatch: pytest.MonkeyPatch) -> None:
    """CLI 参数必须真正传到 uvicorn，否则"改了端口没生效"这类问题很难发现。"""
    import streamable_http.server as server_module

    captured: dict = {}
    # 替换 uvicorn.run 而不是真的监听 9999：真实监听会让用例依赖端口可用性，
    # 在 CI 上偶发失败；本用例要验的是"参数有没有传下去"，不是"uvicorn 能不能起来"。
    monkeypatch.setattr(server_module.uvicorn, "run", lambda app, **kwargs: captured.update(kwargs))
    monkeypatch.setattr(sys, "argv", ["server", "--port", "9999", "--ttl", "11", "--max-sessions", "3"])
    original_ttl, original_max = STORE.ttl_seconds, STORE.max_sessions
    try:
        server_module.main()
        # 三条都要断言：只查 port 会漏掉"--ttl 改了但没写进 STORE"这类静默失效。
        assert captured["port"] == 9999
        assert STORE.ttl_seconds == 11
        assert STORE.max_sessions == 3
    finally:
        # main() 会就地修改全局 STORE，必须还原，否则后续用例继承了 11s TTL / 3 会话上限，
        # 会以"会话莫名过期"的形式失败，与真实原因完全不相干。
        STORE.ttl_seconds, STORE.max_sessions = original_ttl, original_max


def test_http_error_code_mapping() -> None:
    """HTTP 状态码到 JSON-RPC 错误码的映射必须保持"客户端错误 vs 服务端错误"的区分。"""
    # 400/406 都是"请求本身不合规"，必须映射成 -32600（InvalidRequest）
    assert StreamableHTTPClient._http_error_code(400) == INVALID_REQUEST
    assert StreamableHTTPClient._http_error_code(406) == INVALID_REQUEST
    # 422 是"参数不合法"，比 -32600 更精确，客户端据此可提示用户改参数
    assert StreamableHTTPClient._http_error_code(422) == INVALID_PARAMS
    # 下面两条用 != 而不是 == 具体值：这里只关心"不能落进客户端错误档位"。
    # 404 若被映射成 -32600，上层会当成"请求写错了"而停止重试；
    # 503 若被映射成 -32600，重试策略就彻底失效（本该退避重试的瞬断被当成永久错误）。
    assert StreamableHTTPClient._http_error_code(404) != INVALID_REQUEST
    assert StreamableHTTPClient._http_error_code(503) != INVALID_REQUEST


def test_protocol_helpers_edge_cases() -> None:
    """协议辅助函数在"没有参数/没有 id"时的形态，避免产生 null 字段被对端拒绝。"""
    request = jsonrpc_request(1, "ping")
    # 无参数时必须**省略** params 字段，而不是写 "params": null：
    # 部分对端对 null 会做严格的类型校验并直接拒绝整个请求。
    assert "params" not in request
    assert message_id({"id": 7}) == 7
    # 通知（无 id）必须返回 None 而不是抛 KeyError：调用方用它区分"响应"与"通知"
    assert message_id({"method": "x"}) is None

    error = jsonrpc_error(None, -32601, "unknown", {"detail": "x"})
    # 解析失败的请求拿不到 id，规范要求 id 显式写 null（而不是省略），客户端才知道这是响应
    assert error["id"] is None
    assert error["error"]["data"]["detail"] == "x"

    # 字符串载荷与多行载荷都要能正确分帧（多行会被拆成多个 data 行）
    frame = sse_event("line1\nline2", event_id=3)
    # 三条断言分别对应：id 行在最前（续传依赖）、多行被拆成 2 个 data 行（不能原样塞一个换行）、
    # 以空行结尾（SSE 规范里空行才是帧结束标志，缺了它客户端会一直等下一行）。
    assert frame.startswith("id: 3")
    assert frame.count("data: ") == 2
    assert frame.endswith("\n\n")


def test_bridge_normalizes_dict_and_tuple_results() -> None:
    """FastMCP 的三种返回形态都要归一化成 MCP 规定的 content 结构。"""
    # setdefault 而不是直接赋值：本模块在 import 时就会读 FLOMO_API_URL 构造配置，
    # 若外部（CI）已经配了真实地址，这里不应该覆盖它；只在缺失时给一个占位值以防 import 报错。
    os.environ.setdefault("FLOMO_API_URL", "https://mock.test")
    from streamable_http.flomo_bridge import _normalize_result

    # 形态 1：结构化 dict
    # 不补这条的风险：dict 分支若被删掉，JSON 序列化会因 pydantic/自定义类型失败，
    # 表现为 500 而不是可读错误；同时 structuredContent 丢失，支持结构化输出的客户端拿不到原始对象。
    normalized = _normalize_result({"total": 2, "data": []})
    assert normalized["structuredContent"]["total"] == 2
    assert normalized["content"][0]["type"] == "text"

    # 形态 2：(unstructured, structured) 元组
    # 不补的风险：元组分支缺失时，整个元组会被 str() 成一个字符串塞进 text，
    # 客户端拿到的是 Python repr，且 structuredContent 完全消失。
    tuple_normalized = _normalize_result(([], {"ok": True}))
    assert tuple_normalized["content"][0]["text"] == ""
    assert tuple_normalized["structuredContent"] == {"ok": True}

    # 形态 3：空列表也必须给出一个文本块，否则客户端可能判定为空响应
    # （content 为空数组时，部分客户端会认为"工具没有返回任何内容"而丢掉这次调用）
    assert _normalize_result([])["content"][0]["text"] == ""


def test_client_demo_runs_against_real_server(capsys: pytest.CaptureFixture) -> None:
    """客户端自带的演示脚本必须能直接跑通，否则"独立可运行"就是空话。

    覆盖 `_demo` 的完整路径：握手 → tools/list → 普通调用 → 流式调用 →
    打印统计。这条用例同时是对"文档里写的运行方式确实可用"的回归保护。
    """
    from streamable_http.client import _demo
    from tests.deepeval_transport.runner import running_server

    # 起真实服务端而不是 mock：_demo 的价值就在于"端到端真能跑"，
    # 换成 mock 后它只会验证到我们自己的桩，文档里的运行方式仍然可能不可用。
    with running_server() as base:
        asyncio.run(_demo(base))

    output = capsys.readouterr().out
    # 三个关键字分别对应三个阶段：握手 / 工具列表 / 流式收尾。
    # 只断言"没抛异常"不够——`_demo` 里某个 print 被删或阶段被跳过时它依然不会抛错，
    # 而文档承诺的输出就悄悄缺了一块。
    assert "握手完成" in output
    assert "tools/list" in output
    assert "流式调用完成" in output


@pytest.mark.asyncio
async def test_listen_loop_degrades_on_server_error() -> None:
    """推送流出错时必须降级为 DEGRADED 并持续重连，而不是静默退出或拖垮业务调用。"""
    import contextlib

    from streamable_http.client import ClientState

    # 端口 1 不可达只是占位（后面会换成 MockTransport）；listen=False 关掉自动启动的监听任务，
    # 因为本用例要手动 create_task 只跑一个监听协程，避免两个监听互相干扰。
    client = StreamableHTTPClient("http://127.0.0.1:1", backoff_base=0.01, backoff_max=0.02, listen=False)
    client.state = ClientState.CONNECTED
    client.session_id = "mock-session"

    def handler(request: httpx.Request) -> httpx.Response:
        # 固定返回 500：验证"非 200 也要降级重连"，而不是只处理网络层异常
        return httpx.Response(500, text="listen failed")

    client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    task = asyncio.create_task(client._listen_loop())
    try:
        # 睡 0.15s 而退避上限是 0.02s：足够完成"连接失败 → 降级 → 至少重试一次"的循环，
        # 又不至于让用例变慢。
        await asyncio.sleep(0.15)
        assert client.state is ClientState.DEGRADED
        # 错误信息带 "listen" 前缀：用来区分"推送流坏了"与"业务请求坏了"，
        # 只断言 last_error 非空无法判断故障来源。
        assert client.stats.last_error and "listen" in client.stats.last_error
    finally:
        # 先把状态置 CLOSED 再 cancel：监听协程靠 state 判断是否退出，
        # 只 cancel 不置状态时，若实现里有"catch 住异常继续重连"的逻辑，任务可能又活过来。
        client.state = ClientState.CLOSED
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        # MockTransport 的 AsyncClient 必须显式关闭，否则会留下未关闭的连接池告警，
        # 在严格模式下还会让整个测试会话变红。
        await client._client.aclose()


def test_bridge_cli_warns_without_api_url(monkeypatch: pytest.MonkeyPatch) -> None:
    """未配置 FLOMO_API_URL 时应告警但继续启动（工具调用再报错），不能启动即崩。"""
    from streamable_http import flomo_bridge

    captured: dict = {}
    monkeypatch.setattr(flomo_bridge.uvicorn, "run", lambda app, **kwargs: captured.update(kwargs))
    monkeypatch.setattr(sys, "argv", ["bridge", "--port", "9998"])
    # 显式删掉环境变量（而不是假设它不存在）：本机开发环境常常已经导出该变量，
    # 不删的话这条用例会静默变成"有配置的路径"，等于没测到告警分支。
    monkeypatch.delenv("FLOMO_API_URL", raising=False)

    flomo_bridge.main()
    # 只断言 uvicorn.run 被调用（端口传对）：若实现改成"缺配置就 sys.exit"，
    # 这里根本走不到断言，用例会失败，从而守住"降级启动"的契约。
    assert captured["port"] == 9998


def test_bridge_normalizes_tuple_without_structured_part() -> None:
    """元组第二位为空时不应写入 structuredContent，否则客户端会读到 null 字段。"""
    os.environ.setdefault("FLOMO_API_URL", "https://mock.test")
    from streamable_http.flomo_bridge import _normalize_result

    normalized = _normalize_result(([], None))
    # 用 "not in" 而不是 "is None"：上游（MCP 客户端）对 null 字段的处理不一致，
    # 有的会把它当"结构化内容存在但为空"，从而跳过文本回退。少一个字段比多一个 null 安全。
    assert "structuredContent" not in normalized
    assert normalized["content"][0]["text"] == ""


def test_client_cli_entry_parses_url(monkeypatch: pytest.MonkeyPatch) -> None:
    """客户端的命令行入口必须把 --url 正确传给演示逻辑。

    这里替换掉 `_demo` 本身：本用例只验证参数解析与调度，
    真实端到端已由 `test_client_demo_runs_against_real_server` 覆盖。
    """
    from streamable_http import client as client_module

    called: dict = {}

    async def fake_demo(url: str) -> None:
        # 记录实参而非返回值：main() 不返回 URL，只能通过"被调用的入参"来验证
        called["url"] = url

    monkeypatch.setattr(client_module, "_demo", fake_demo)
    monkeypatch.setattr(sys, "argv", ["client", "--url", "http://127.0.0.1:1"])
    client_module.main()
    # 用端口 1 而不是默认 8765：万一替换失效真的跑了 _demo，会立刻连接失败而不是静默连到本机服务，
    # 让"这个用例其实没验证到参数解析"这种问题不可能被掩盖。
    assert called["url"] == "http://127.0.0.1:1"
