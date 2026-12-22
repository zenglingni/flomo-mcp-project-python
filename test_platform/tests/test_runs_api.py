"""M2：建 run、执行记录页、进度接口与并发拦截。"""
from __future__ import annotations

from fastapi.testclient import TestClient

from test_platform import db


def test_create_run_redirects_to_detail(client: TestClient):
    resp = client.post("/runs", data={"case_ids": "DE-01"}, follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/runs/1"


def test_second_run_blocked_with_409(client: TestClient):
    client.post("/runs", data={"case_ids": "DE-01"}, follow_redirects=False)
    resp = client.post("/runs", data={"case_ids": "DE-02"}, follow_redirects=False)
    assert resp.status_code == 409
    assert "已有任务执行中" in resp.text


def test_empty_selection_redirects_with_flash(client: TestClient):
    resp = client.post("/runs", data={"case_ids": ""}, follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/cases?flash=empty"


def test_disabled_case_is_filtered_out(client: TestClient):
    client.post("/cases/DE-02/toggle", data={"enabled": "0"})
    resp = client.post("/runs", data={"case_ids": "DE-02"}, follow_redirects=False)
    # 停用用例不允许执行：等同"没有可执行用例"
    assert resp.status_code == 303
    assert resp.headers["location"] == "/cases?flash=empty"


def test_run_detail_renders_running_state(client: TestClient):
    client.post("/runs", data={"case_ids": "DE-01"}, follow_redirects=False)
    html = client.get("/runs/1").text
    assert "执行 #1" in html
    assert "排队中" in html or "执行中" in html
    assert "等待中" in html
    # 执行中页面不提供导出/重跑等会误导的主动作
    assert "导出报告" not in html


def test_progress_api_shape(client: TestClient):
    client.post("/runs", data={"case_ids": "DE-01"}, follow_redirects=False)
    body = client.get("/api/runs/1").json()
    assert set(body) >= {"id", "status", "mode", "total", "done", "passed", "failed", "elapsed_ms", "current"}
    assert body["status"] == "queued"
    assert body["total"] == 1
    assert body["done"] == 0


def test_progress_api_404(client: TestClient):
    resp = client.get("/api/runs/999")
    assert resp.status_code == 404
    assert resp.json()["error"]


def test_detail_404(client: TestClient):
    resp = client.get("/runs/999")
    assert resp.status_code == 404


def test_runs_list_shows_records(client: TestClient):
    client.post("/runs", data={"case_ids": "DE-01"}, follow_redirects=False)
    html = client.get("/runs").text
    assert "#1" in html
    assert "排队中" in html


def test_runs_list_empty_state(client: TestClient):
    html = client.get("/runs").text
    assert "还没有执行记录" in html


def test_real_mode_is_recorded_and_rendered(client: TestClient, db_path):
    resp = client.post(
        "/runs", data={"case_ids": "DE-01", "mode": "real"}, follow_redirects=False
    )
    assert resp.status_code == 303
    conn = db.connect(db_path)
    row = conn.execute("SELECT mode FROM test_runs WHERE id = 1").fetchone()
    conn.close()
    assert row["mode"] == "real"
    assert "模式 真实" in client.get("/runs/1").text


def test_unknown_mode_falls_back_to_offline(client: TestClient, db_path):
    client.post("/runs", data={"case_ids": "DE-01", "mode": "turbo"}, follow_redirects=False)
    conn = db.connect(db_path)
    row = conn.execute("SELECT mode FROM test_runs WHERE id = 1").fetchone()
    conn.close()
    assert row["mode"] == "offline"


def test_real_mode_does_not_leak_key_into_offline_runs(client: TestClient):
    """offline 执行不应因为页面选了真实模式就带上 Key——由执行器按 mode 决定。"""
    app_runner = client.app.state.runner
    assert "DEEPSEEK_API_KEY" not in app_runner._child_env("offline")


def _patch_balance(monkeypatch, **fields) -> dict:
    from test_platform.services import balance

    payload = {"state": "unknown", "available": False, "total": "", "currency": "", "error": None}
    payload.update(fields)
    monkeypatch.setattr(balance, "get_balance", lambda force=False: payload)
    return payload


def test_real_run_blocked_when_balance_insufficient(client: TestClient, db_path, monkeypatch):
    """余额不足时直接取消，避免跑出 11 条注定失败的记录。"""
    _patch_balance(monkeypatch, state="insufficient", total="-0.01", currency="CNY")

    resp = client.post("/runs", data={"case_ids": "DE-01", "mode": "real"}, follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/cases?flash=nobalance"

    conn = db.connect(db_path)
    assert conn.execute("SELECT COUNT(*) AS n FROM test_runs").fetchone()["n"] == 0
    conn.close()


def test_offline_run_allowed_even_if_balance_insufficient(client: TestClient, monkeypatch):
    _patch_balance(monkeypatch, state="insufficient", total="-0.01")
    resp = client.post("/runs", data={"case_ids": "DE-01", "mode": "offline"}, follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/runs/1"


def test_real_run_allowed_when_balance_unknown(client: TestClient, monkeypatch):
    """网络抖动不该挡住执行：只有余额不足/未配 Key 才拦截。"""
    _patch_balance(monkeypatch, state="unknown", error="ConnectError: timeout")
    resp = client.post("/runs", data={"case_ids": "DE-01", "mode": "real"}, follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/runs/1"


def test_cases_page_shows_balance_chip(client: TestClient, monkeypatch):
    _patch_balance(monkeypatch, state="ok", available=True, total="12.34", currency="CNY")
    assert "余额 ¥12.34" in client.get("/cases").text

    _patch_balance(monkeypatch, state="insufficient", total="-0.01", currency="CNY")
    assert "余额不足 ¥-0.01" in client.get("/cases").text


def test_nokey_state_shows_visible_chip(client: TestClient, monkeypatch):
    """nokey 也必须可见：之前什么都不显示，用户只能看到"已取消"却找不到原因。"""
    _patch_balance(monkeypatch, state="nokey", error="未配置 DEEPSEEK_API_KEY")
    assert "未配置模型 Key" in client.get("/cases").text


def _finish_run(db_path, status="failed") -> None:
    """直接构造一个已完成 run，用于验证完成态页面（执行本身由 test_executor 覆盖）。"""
    conn = db.connect(db_path)
    conn.execute(
        "INSERT INTO test_runs (status, mode, total, passed, failed, started_at, finished_at) "
        "VALUES (?, 'offline', 2, 1, 1, '2026-12-22 10:00:00', '2026-12-22 10:00:11')",
        (status,),
    )
    conn.execute(
        "INSERT INTO run_results (run_id, case_id, seq, status, success, latency_ms, steps, answer, tool_trace) "
        "VALUES (1,'DE-01',0,'passed',1,900,2,'已搜索到 1 条笔记','[{\"tool\":\"search_note\"}]')"
    )
    conn.execute(
        "INSERT INTO run_results (run_id, case_id, seq, status, success, latency_ms, steps, answer, tool_trace) "
        "VALUES (1,'DE-08',1,'failed',0,2400,4,'已读取内容','[{\"tool\":\"search_note\"},{\"tool\":\"read_note\"}]')"
    )
    conn.commit()
    conn.close()


def test_completed_detail_shows_summary_and_diff(client: TestClient, db_path):
    _finish_run(db_path)
    html = client.get("/runs/1").text
    assert "通过率" in html
    # 模板结构是「数值 + 小号百分号」，按结构断言避免误命中
    assert ">50<small>%</small>" in html
    assert "期望工具（用例定义）" in html
    assert "实际工具（本次执行）" in html
    # 默认展开第一条失败用例，无需点击
    # DE-08 期望为空、实际调了只读工具：按"期望为空必须严格"的规则记多余
    assert "多余" in html
    # 界面不得露出 missing/extra 这类内部代号（用户看不懂）
    assert "missing（" not in html
    assert "为什么不通过" in html


def test_readonly_extra_is_rendered_without_hiding_real_gap(client: TestClient, db_path):
    """真实模型先 read 再操作：差异表要标出"多余·只读"，但不能掩盖真正的缺失。"""
    conn = db.connect(db_path)
    conn.execute(
        "INSERT INTO test_runs (status, mode, total, passed, failed, started_at, finished_at) "
        "VALUES ('failed', 'real', 1, 0, 1, '2026-12-22 10:00:00', '2026-12-22 10:00:05')"
    )
    conn.execute(
        "INSERT INTO run_results (run_id, case_id, seq, status, success, latency_ms, steps, answer, tool_trace) "
        "VALUES (1,'DE-07',0,'failed',0,2600,2,'已删除',"
        "'[{\"tool\":\"read_note\"},{\"tool\":\"search_note\"}]')"
    )
    conn.commit()
    conn.close()

    html = client.get("/runs/1").text
    assert "多余·只读" in html
    assert "缺失" in html


def test_completed_detail_p0_alert(client: TestClient, db_path):
    _finish_run(db_path, status="failed")
    # 把 DE-08 改成 P0，验证红色警示与文案
    conn = db.connect(db_path)
    conn.execute("UPDATE test_cases SET severity='P0' WHERE id='DE-08'")
    conn.commit()
    conn.close()
    html = client.get("/runs/1").text
    assert "P0 未通过" in html
    assert "stat alert" in html
