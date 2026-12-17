"""DeepEval 传输层测试的 pytest 门禁 + 覆盖率补测。

职责划分
--------
1. 门禁用例：确保 19 条场景全部通过、指标判别力自检全部通过；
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
    assert_registry_consistent()
    assert len(scenario_ids()) == len(EXECUTORS) == 23


@pytest.mark.asyncio
async def test_all_scenarios_pass() -> None:
    """23 条场景必须全部通过：这是本套件的核心门禁。"""
    observations = await run_all()
    failures = [f"{item.scenario_id}: {item.detail}" for item in observations if not item.passed]
    assert not failures, "存在失败场景：\n" + "\n".join(failures)
    assert len(observations) == 23


def test_metrics_have_discriminative_power() -> None:
    """指标必须能识别坏结果，否则"全部通过"毫无意义。"""
    checks = self_check()
    failed = [item for item in checks if not item["ok"]]
    assert not failed, f"以下自检未通过：{failed}"
    assert len(build_metrics()) == 6


# ============================================================================
# 覆盖补测（纯内存/纯函数，不启服务端）
# ============================================================================
def test_session_store_evicts_oldest_when_full() -> None:
    """会话数达到上限时淘汰最久未活动者，防止内存无上限增长。"""
    original_max, original_ttl = STORE.max_sessions, STORE.ttl_seconds
    STORE.max_sessions, STORE.ttl_seconds = 1, 300.0
    try:
        first = STORE.create()
        # 刷新 first 的活跃时间，确保"最久未活动"判定有确定的比较基础
        assert STORE.get(first.session_id) is first
        second = STORE.create()
        assert STORE.get(first.session_id) is None, "超限时应淘汰旧会话"
        assert STORE.get(second.session_id) is second
    finally:
        STORE.max_sessions, STORE.ttl_seconds = original_max, original_ttl
        STORE.delete(first.session_id)
        STORE.delete(second.session_id)


def test_session_store_ttl_expiry() -> None:
    """超过 TTL 未活动的会话必须被回收，否则会话表会无限膨胀。"""
    store = SessionStore(ttl_seconds=0.05, max_sessions=10)
    session = store.create()
    time.sleep(0.12)
    assert store.get(session.session_id) is None


def test_server_cli_passes_options_to_uvicorn(monkeypatch: pytest.MonkeyPatch) -> None:
    """CLI 参数必须真正传到 uvicorn，否则"改了端口没生效"这类问题很难发现。"""
    import streamable_http.server as server_module

    captured: dict = {}
    monkeypatch.setattr(server_module.uvicorn, "run", lambda app, **kwargs: captured.update(kwargs))
    monkeypatch.setattr(sys, "argv", ["server", "--port", "9999", "--ttl", "11", "--max-sessions", "3"])
    original_ttl, original_max = STORE.ttl_seconds, STORE.max_sessions
    try:
        server_module.main()
        assert captured["port"] == 9999
        assert STORE.ttl_seconds == 11
        assert STORE.max_sessions == 3
    finally:
        STORE.ttl_seconds, STORE.max_sessions = original_ttl, original_max


def test_http_error_code_mapping() -> None:
    """HTTP 状态码到 JSON-RPC 错误码的映射必须保持"客户端错误 vs 服务端错误"的区分。"""
    assert StreamableHTTPClient._http_error_code(400) == INVALID_REQUEST
    assert StreamableHTTPClient._http_error_code(406) == INVALID_REQUEST
    assert StreamableHTTPClient._http_error_code(422) == INVALID_PARAMS
    assert StreamableHTTPClient._http_error_code(404) != INVALID_REQUEST
    assert StreamableHTTPClient._http_error_code(503) != INVALID_REQUEST


def test_protocol_helpers_edge_cases() -> None:
    """协议辅助函数在"没有参数/没有 id"时的形态，避免产生 null 字段被对端拒绝。"""
    request = jsonrpc_request(1, "ping")
    assert "params" not in request
    assert message_id({"id": 7}) == 7
    assert message_id({"method": "x"}) is None

    error = jsonrpc_error(None, -32601, "unknown", {"detail": "x"})
    assert error["id"] is None
    assert error["error"]["data"]["detail"] == "x"

    # 字符串载荷与多行载荷都要能正确分帧（多行会被拆成多个 data 行）
    frame = sse_event("line1\nline2", event_id=3)
    assert frame.startswith("id: 3")
    assert frame.count("data: ") == 2
    assert frame.endswith("\n\n")


def test_bridge_normalizes_dict_and_tuple_results() -> None:
    """FastMCP 的三种返回形态都要归一化成 MCP 规定的 content 结构。"""
    os.environ.setdefault("FLOMO_API_URL", "https://mock.test")
    from streamable_http.flomo_bridge import _normalize_result

    # 形态 1：结构化 dict
    normalized = _normalize_result({"total": 2, "data": []})
    assert normalized["structuredContent"]["total"] == 2
    assert normalized["content"][0]["type"] == "text"

    # 形态 2：(unstructured, structured) 元组
    tuple_normalized = _normalize_result(([], {"ok": True}))
    assert tuple_normalized["content"][0]["text"] == ""
    assert tuple_normalized["structuredContent"] == {"ok": True}

    # 形态 3：空列表也必须给出一个文本块，否则客户端可能判定为空响应
    assert _normalize_result([])["content"][0]["text"] == ""


def test_client_demo_runs_against_real_server(capsys: pytest.CaptureFixture) -> None:
    """客户端自带的演示脚本必须能直接跑通，否则"独立可运行"就是空话。

    覆盖 `_demo` 的完整路径：握手 → tools/list → 普通调用 → 流式调用 →
    打印统计。这条用例同时是对"文档里写的运行方式确实可用"的回归保护。
    """
    from streamable_http.client import _demo
    from tests.deepeval_transport.runner import running_server

    with running_server() as base:
        asyncio.run(_demo(base))

    output = capsys.readouterr().out
    assert "握手完成" in output
    assert "tools/list" in output
    assert "流式调用完成" in output


@pytest.mark.asyncio
async def test_listen_loop_degrades_on_server_error() -> None:
    """推送流出错时必须降级为 DEGRADED 并持续重连，而不是静默退出或拖垮业务调用。"""
    import contextlib

    from streamable_http.client import ClientState

    client = StreamableHTTPClient("http://127.0.0.1:1", backoff_base=0.01, backoff_max=0.02, listen=False)
    client.state = ClientState.CONNECTED
    client.session_id = "mock-session"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="listen failed")

    client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    task = asyncio.create_task(client._listen_loop())
    try:
        await asyncio.sleep(0.15)
        assert client.state is ClientState.DEGRADED
        assert client.stats.last_error and "listen" in client.stats.last_error
    finally:
        client.state = ClientState.CLOSED
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        await client._client.aclose()


def test_bridge_cli_warns_without_api_url(monkeypatch: pytest.MonkeyPatch) -> None:
    """未配置 FLOMO_API_URL 时应告警但继续启动（工具调用再报错），不能启动即崩。"""
    from streamable_http import flomo_bridge

    captured: dict = {}
    monkeypatch.setattr(flomo_bridge.uvicorn, "run", lambda app, **kwargs: captured.update(kwargs))
    monkeypatch.setattr(sys, "argv", ["bridge", "--port", "9998"])
    monkeypatch.delenv("FLOMO_API_URL", raising=False)

    flomo_bridge.main()
    assert captured["port"] == 9998


def test_bridge_normalizes_tuple_without_structured_part() -> None:
    """元组第二位为空时不应写入 structuredContent，否则客户端会读到 null 字段。"""
    os.environ.setdefault("FLOMO_API_URL", "https://mock.test")
    from streamable_http.flomo_bridge import _normalize_result

    normalized = _normalize_result(([], None))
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
        called["url"] = url

    monkeypatch.setattr(client_module, "_demo", fake_demo)
    monkeypatch.setattr(sys, "argv", ["client", "--url", "http://127.0.0.1:1"])
    client_module.main()
    assert called["url"] == "http://127.0.0.1:1"
