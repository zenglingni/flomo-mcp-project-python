"""M2：子进程执行逻辑（不拉起进程，直接测 execute / load_cases）。

为什么需要这一层
----------------
真实链路已由 test_e2e_smoke 覆盖，但覆盖率统计看不到子进程内部。
这里用假 Agent 替换 ``agent_client.run_agent``，在父进程内验证：
轨迹透传、异常兜底、判定口径、用例顺序。
"""
from __future__ import annotations

import pytest

from test_platform import db, worker
from test_platform.app import create_app
from test_platform.services import runs as run_service


@pytest.fixture()
def run_ctx(db_path):
    create_app(db_path, start_executor=False)
    conn = db.connect(db_path)
    run_id = run_service.create_run(conn, ["DE-08", "DE-01"])  # 故意倒序，验证顺序保持
    cases = worker.load_cases(conn, run_id)
    conn.close()
    return run_id, cases


def test_load_cases_preserves_selection_order(run_ctx):
    _, cases = run_ctx
    assert [case["id"] for case in cases] == ["DE-08", "DE-01"]


def test_execute_passes_trace_through_judging(run_ctx, monkeypatch):
    _, cases = run_ctx
    case = next(item for item in cases if item["id"] == "DE-01")

    async def fake_run_agent(query, max_steps=5, trace=None, **kwargs):
        assert query == case["input"]
        assert max_steps == case["max_steps"]
        trace.append({"step": 1, "tool": "search_note", "arguments": "{}", "ok": True})
        return "已搜索到 1 条 MCP 笔记"

    monkeypatch.setattr(worker.agent_client, "run_agent", fake_run_agent)
    result = worker.execute(case)
    assert result["ok"] is True
    assert result["kinds"] == []
    assert result["steps"] == 1
    assert result["trace"][0]["tool"] == "search_note"
    assert result["error"] is None


def test_execute_marks_mismatch_as_failed(monkeypatch):
    # 不依赖种子数据的具体定义：显式声明期望两步，实际只走一步
    case = {
        "id": "UT-01",
        "name": "多步用例",
        "input": "先搜索「MCP」再写入一条笔记",
        "max_steps": 5,
        "expected_tools": '["search_note", "write_note"]',
    }

    async def fake_run_agent(query, max_steps=5, trace=None, **kwargs):
        trace.append({"step": 1, "tool": "search_note"})
        return "只搜索了，没有写入"

    monkeypatch.setattr(worker.agent_client, "run_agent", fake_run_agent)
    result = worker.execute(case)
    assert result["ok"] is False
    assert "missing" in result["kinds"]


def test_execute_never_raises_on_agent_error(run_ctx, monkeypatch):
    _, cases = run_ctx
    case = cases[0]

    async def boom(*args, **kwargs):
        raise RuntimeError("MCP 服务启动超时")

    monkeypatch.setattr(worker.agent_client, "run_agent", boom)
    result = worker.execute(case)
    assert result["ok"] is False
    assert "MCP 服务启动超时" in result["stdout"]
    assert result["answer"] is None


def test_emit_writes_single_json_line(monkeypatch, capsys):
    monkeypatch.setattr(worker, "REAL_STDOUT", __import__("sys").stdout)
    worker.emit({"t": "start", "total": 1})
    out = capsys.readouterr().out.strip()
    assert out.startswith("{") and out.endswith("}")


def test_all_cases_env_failure_emits_fatal(monkeypatch, tmp_path):
    """11 条全因 402 失败时，整批要报异常而不是 0% 未通过。"""
    import io as _io

    buffer = _io.StringIO()
    monkeypatch.setattr(worker, "REAL_STDOUT", buffer)
    monkeypatch.setattr(worker, "load_cases", lambda conn, run_id: [{"id": "DE-01"}, {"id": "DE-02"}])
    monkeypatch.setattr(
        worker,
        "execute",
        lambda case, mode: {
            "ok": False,
            "latency_ms": 900,
            "steps": 0,
            "answer": None,
            "trace": [],
            "stdout": "402",
            "kinds": ["no_answer"],
            "error": "模型账户余额不足（402 Insufficient Balance）",
        },
    )
    monkeypatch.setattr(worker.FlomoClient, "_mock_database", [], raising=False)

    code = worker.main(["--run-id", "1", "--db", str(tmp_path / "w.db"), "--mode", "real"])
    out = buffer.getvalue()
    assert code == 1
    assert '"t": "fatal"' in out
    assert "全部 2 条用例因环境问题未真正执行" in out


def test_real_mode_without_key_fails_fast(db_path, monkeypatch):
    """缺 Key 时必须在跑用例前退出，否则会产出一堆 401 的假失败。"""
    import io as _io

    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    buffer = _io.StringIO()
    monkeypatch.setattr(worker, "REAL_STDOUT", buffer)

    code = worker.main(["--run-id", "1", "--db", str(db_path), "--mode", "real"])
    assert code == 2
    assert "DEEPSEEK_API_KEY" in buffer.getvalue()


def test_execute_real_mode_rebuilds_client_per_case(monkeypatch):
    """每条用例都要换新 client：复用旧连接池会在第 2 条抛 Event loop is closed。"""
    rebuilt: list[int] = []
    monkeypatch.setattr(worker, "_fresh_real_client", lambda: rebuilt.append(1))

    async def fake_run(query, max_steps=5, trace=None):
        return "ok"

    monkeypatch.setattr(worker.agent_client, "run_agent", fake_run)
    case = {"input": "x", "max_steps": 5, "expected_tools": "[]"}

    worker.execute(case, "real")
    worker.execute(case, "real")
    worker.execute(case, "offline")
    assert len(rebuilt) == 2  # offline 不该重建真实客户端


def test_execute_keeps_agent_logs_when_model_returns_nothing(monkeypatch):
    """agent_client 会吞掉 API 异常返回 None——日志与错误必须落进结果，否则无法排障。"""

    async def fake_run(query, max_steps=5, trace=None):
        print("❌ API 请求失败: Event loop is closed")
        return None

    monkeypatch.setattr(worker.agent_client, "run_agent", fake_run)
    result = worker.execute({"input": "x", "max_steps": 5, "expected_tools": "[]"}, "real")

    assert result["ok"] is False
    assert "未返回任何结果" in result["stdout"]
    assert "Event loop is closed" in result["stdout"]


def test_execute_maps_insufficient_balance_to_actionable_error(monkeypatch):
    """402 是最常见的真实模式失败原因，不能只留一行看不出所以然的"未通过"。"""

    async def fake_run(query, max_steps=5, trace=None):
        print("❌ API 请求失败: Error code: 402 - Insufficient Balance")
        return None

    monkeypatch.setattr(worker.agent_client, "run_agent", fake_run)
    result = worker.execute({"input": "x", "max_steps": 5, "expected_tools": "[]"}, "real")
    assert "余额不足" in result["stdout"]
