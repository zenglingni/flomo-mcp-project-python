"""移动端 JSON 接口测试（契约见 PRD-test-platform.md §15）。

覆盖重点
--------
- 字段契约：客户端只依赖这些字段，缺一个就会渲染空白；
- 错误码：客户端按 ``code`` 分支，错误码变了等于破坏兼容；
- 与 HTML 路由的隔离：接口改动不得影响 Web 端。
"""
from __future__ import annotations

import json

import pytest

from test_platform import db
from test_platform.services import runs as run_service


def _finish(client, run_id: int, *, success: bool, answer: str = "已完成", trace=None) -> None:
    """把一次 run 手工推到终态，用于验证进度与结果接口（不启动执行器）。"""
    conn = db.connect(client.app.state.db_path)
    try:
        conn.execute(
            """UPDATE run_results
               SET status=?, success=?, latency_ms=?, steps=?, answer=?, tool_trace=?, stdout=?
               WHERE run_id=?""",
            (
                "passed" if success else "failed",
                1 if success else 0,
                1200,
                2,
                answer,
                json.dumps(trace if trace is not None else [{"tool": "search_note", "args": {"keyword": "MCP"}}]),
                "日志：ok",
                run_id,
            ),
        )
        conn.commit()
        total = conn.execute("SELECT COUNT(*) AS n FROM run_results WHERE run_id=?", (run_id,)).fetchone()["n"]
        run_service.finish_run(
            conn, run_id, passed=total if success else 0, failed=0 if success else total, error=None
        )
    finally:
        conn.close()


# ---------------------------------------------------------------- 用例列表 / 详情


def test_cases_list_contract(client):
    resp = client.get("/api/cases")
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"items", "total", "page", "pages"}
    assert body["total"] == 11

    item = body["items"][0]
    assert set(item) == {
        "id",
        "name",
        "category",
        "severity",
        "expected_tools",
        "input_preview",
        "updated_at",
        "enabled",
    }
    # 列表不回传完整输入：单条可达 2000 字，客户端也不需要
    assert "input" not in item
    assert len(item["input_preview"]) <= 80
    assert isinstance(item["expected_tools"], list)
    assert isinstance(item["enabled"], bool)


def test_cases_list_filters_and_paging(client):
    narrowed = client.get("/api/cases", params={"level": "P0"}).json()
    assert narrowed["total"] < 11
    assert all(item["severity"] == "P0" for item in narrowed["items"])

    searched = client.get("/api/cases", params={"q": "删除"}).json()
    assert all("删除" in (item["name"] + item["input_preview"]) for item in searched["items"])

    paged = client.get("/api/cases", params={"page_size": 5}).json()
    assert len(paged["items"]) == 5
    assert paged["pages"] == 3


def test_case_detail_contract(client):
    resp = client.get("/api/cases/DE-01")
    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == "DE-01"
    for field in ("input", "expected_output", "max_steps"):
        assert field in body
    assert "input_preview" not in body


def test_case_detail_not_found_shape(client):
    resp = client.get("/api/cases/DE-999")
    assert resp.status_code == 404
    body = resp.json()
    assert body["code"] == "case_not_found"
    # 三段式：发生了什么 + 下一步
    assert "不存在" in body["error"] and "请" in body["error"]


# ---------------------------------------------------------------- 创建执行


def test_create_run_offline(client):
    resp = client.post("/api/runs", json={"case_ids": ["DE-01", "DE-07"], "mode": "offline"})
    assert resp.status_code == 201
    body = resp.json()
    assert body["accepted"] == 2
    assert body["mode"] == "offline"

    conn = db.connect(client.app.state.db_path)
    try:
        run = conn.execute("SELECT * FROM test_runs WHERE id=?", (body["run_id"],)).fetchone()
        rows = conn.execute("SELECT status FROM run_results WHERE run_id=?", (body["run_id"],)).fetchall()
    finally:
        conn.close()
    assert run["mode"] == "offline"
    assert run["total"] == 2
    assert {row["status"] for row in rows} == {"waiting"}


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        ({"case_ids": [], "mode": "offline"}, "empty_selection"),
        ({"case_ids": ["DE-01"], "mode": "turbo"}, "invalid_mode"),
        ({"case_ids": "DE-01"}, "invalid_body"),
        ({"mode": "offline"}, "invalid_body"),
    ],
)
def test_create_run_validation_codes(client, payload, code):
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 400
    assert resp.json()["code"] == code


def test_create_run_invalid_json(client):
    resp = client.post("/api/runs", content="not-json", headers={"Content-Type": "application/json"})
    assert resp.status_code == 400
    assert resp.json()["code"] == "invalid_body"


def test_create_run_case_not_found(client):
    resp = client.post("/api/runs", json={"case_ids": ["DE-01", "DE-404"], "mode": "offline"})
    assert resp.status_code == 404
    body = resp.json()
    assert body["code"] == "case_not_found"
    assert "DE-404" in body["error"]


def test_create_run_conflict_reports_current_run(client):
    first = client.post("/api/runs", json={"case_ids": ["DE-01"], "mode": "offline"})
    assert first.status_code == 201

    second = client.post("/api/runs", json={"case_ids": ["DE-02"], "mode": "offline"})
    assert second.status_code == 409
    body = second.json()
    assert body["code"] == "run_in_progress"
    assert body["current_run_id"] == first.json()["run_id"]


@pytest.mark.parametrize(
    ("state", "total", "code"),
    [("insufficient", "-0.13", "insufficient_balance"), ("nokey", "", "model_key_missing")],
)
def test_create_run_real_mode_blocked(client, monkeypatch, state, total, code):
    from test_platform.services import balance

    monkeypatch.setattr(
        balance,
        "get_balance",
        lambda force=False: {"state": state, "available": False, "total": total, "currency": "CNY", "error": None},
    )
    resp = client.post("/api/runs", json={"case_ids": ["DE-01"], "mode": "real"})
    assert resp.status_code == 422
    assert resp.json()["code"] == code

    # 被拦截时不能留下空 run，否则前端会看到一个永远 waiting 的记录
    conn = db.connect(client.app.state.db_path)
    try:
        assert conn.execute("SELECT COUNT(*) AS n FROM test_runs").fetchone()["n"] == 0
    finally:
        conn.close()


# ---------------------------------------------------------------- 进度 / 结果


def test_progress_before_finish_has_null_pass_rate(client):
    run_id = client.post("/api/runs", json={"case_ids": ["DE-01"], "mode": "offline"}).json()["run_id"]
    body = client.get(f"/api/runs/{run_id}").json()
    assert body["finished"] is False
    # 未结束时必须是 null，否则客户端会把"进行中"显示成 0%
    assert body["pass_rate"] is None
    assert body["p0_failed"] == 0
    assert body["current_case"] is None


def test_progress_after_finish(client):
    run_id = client.post("/api/runs", json={"case_ids": ["DE-01"], "mode": "offline"}).json()["run_id"]
    _finish(client, run_id, success=True)
    body = client.get(f"/api/runs/{run_id}").json()
    assert body["finished"] is True
    assert body["pass_rate"] == 100
    assert body["done"] == 1


def test_results_contract(client):
    run_id = client.post("/api/runs", json={"case_ids": ["DE-01"], "mode": "offline"}).json()["run_id"]
    _finish(client, run_id, success=True)
    body = client.get(f"/api/runs/{run_id}/results").json()

    assert set(body) == {"summary", "results"}
    summary = body["summary"]
    assert summary["total"] == 1
    assert summary["passed"] == 1
    assert summary["pass_rate"] == 100
    assert summary["finished"] is True
    assert summary["p0_failed"] == len(summary["p0_failed_cases"])

    item = body["results"][0]
    for field in (
        "case_id",
        "name",
        "severity",
        "status",
        "success",
        "latency_ms",
        "steps",
        "answer",
        "trace",
        "expected_tools",
        "diffs",
        "kinds",
        "kind_labels",
        "suggestion",
        "stdout",
    ):
        assert field in item
    # kinds 只装"问题类型"：全部一致时为空数组，逐项对齐情况看 diffs
    assert item["kinds"] == []
    assert item["diffs"][0]["kind"] == "ok"
    assert item["trace"][0]["tool"] == "search_note"
    assert "日志" in item["stdout"]


def test_results_not_found_shape(client):
    resp = client.get("/api/runs/9999/results")
    assert resp.status_code == 404
    assert resp.json()["code"] == "run_not_found"


# ---------------------------------------------------------------- 执行记录列表


def test_runs_list_contract(client):
    """列表字段：客户端只依赖这些，缺一个就会渲染空白。"""
    created = client.post("/api/runs", json={"case_ids": ["DE-01", "DE-07"], "mode": "offline"})
    assert created.status_code == 201
    run_id = created.json()["run_id"]

    resp = client.get("/api/runs")
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"items", "total", "page", "pages"}
    assert body["total"] >= 1

    item = body["items"][0]
    assert set(item) == {
        "id",
        "status",
        "mode",
        "total",
        "passed",
        "failed",
        "pass_rate",
        "elapsed_ms",
        "started_at",
        "finished",
    }
    row = next(i for i in body["items"] if i["id"] == run_id)
    assert row["mode"] == "offline"
    assert row["total"] == 2
    # 未结束：pass_rate 必须是 null，否则客户端会显示 0%
    assert row["finished"] is False
    assert row["pass_rate"] is None


def test_runs_list_marks_finished_and_pass_rate(client):
    created = client.post("/api/runs", json={"case_ids": ["DE-01", "DE-07"], "mode": "offline"})
    run_id = created.json()["run_id"]
    _finish(client, run_id, success=True)

    body = client.get("/api/runs").json()
    row = next(i for i in body["items"] if i["id"] == run_id)
    assert row["finished"] is True
    assert row["pass_rate"] == 100
    assert row["elapsed_ms"] is not None


# ---------------------------------------------------------------- 余额


def test_balance_contract(client, monkeypatch):
    """余额字段契约：客户端按 state 分支，不按文案分支。"""
    from test_platform.services import balance as balance_service

    monkeypatch.setattr(
        balance_service,
        "get_balance",
        lambda force=False: {
            "state": "insufficient",
            "available": False,
            "total": "0.00",
            "currency": "CNY",
            "error": None,
        },
    )

    resp = client.get("/api/balance")
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"state", "available", "total", "currency", "error", "blocks_execution"}
    assert body["state"] == "insufficient"
    assert body["total"] == "0.00"
    # 余额不足要给出"是否阻断执行"，客户端设置页据此解释影响
    assert body["blocks_execution"] is True


# ---------------------------------------------------------------- 隔离性


def test_unknown_api_path_returns_json_with_code(client):
    resp = client.get("/api/does-not-exist")
    assert resp.status_code == 404
    body = resp.json()
    assert body["code"] == "not_found"
    # 契约要求中文三段式，不能把 Starlette 的英文 "Not Found" 直接透给用户
    assert "接口不存在" in body["error"]


def test_html_routes_unchanged(client):
    resp = client.get("/cases")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")

    missing = client.get("/cases/DE-999/edit")
    assert missing.status_code == 404
    # Web 端仍拿友好错误页，而不是 JSON
    assert missing.headers["content-type"].startswith("text/html")
