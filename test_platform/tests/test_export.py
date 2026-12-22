"""M3：导出 JSON / Markdown 与帮助页。"""
from __future__ import annotations

from fastapi.testclient import TestClient

from test_platform import db


def prepare_finished_run(db_path) -> None:
    conn = db.connect(db_path)
    conn.execute(
        "INSERT INTO test_runs (status, mode, total, passed, failed, started_at, finished_at) "
        "VALUES ('failed','offline',2,1,1,'2026-12-22 10:00:00','2026-12-22 10:00:11')"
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


def test_export_json_matches_contract(client: TestClient, db_path):
    prepare_finished_run(db_path)
    resp = client.get("/runs/1/export", params={"fmt": "json"})
    assert resp.status_code == 200
    assert "attachment" in resp.headers["content-disposition"]
    body = resp.json()
    assert set(body) == {"meta", "summary", "results"}
    assert body["summary"]["pass_rate"] == 50
    first = body["results"][0]
    # 与既有 deepeval 报告字段对齐，便于沿用对比习惯
    for key in ("case_id", "success", "latency_ms", "steps", "tools_called", "expected_tools"):
        assert key in first
    assert body["results"][1]["tools_called"] == ["search_note", "read_note"]


def test_export_markdown_contains_summary(client: TestClient, db_path):
    prepare_finished_run(db_path)
    resp = client.get("/runs/1/export", params={"fmt": "md"})
    assert resp.status_code == 200
    text = resp.text
    assert "# 执行 #1 报告" in text
    assert "通过率：1/2（50%）" in text
    assert "## 失败详情" in text
    assert "DE-08" in text
    assert "建议" in text


def test_export_unknown_format_rejected(client: TestClient, db_path):
    prepare_finished_run(db_path)
    resp = client.get("/runs/1/export", params={"fmt": "pdf"})
    assert resp.status_code == 400


def test_export_missing_run_404(client: TestClient):
    assert client.get("/runs/99/export").status_code == 404


def test_help_page_lists_limits(client: TestClient):
    html = client.get("/help").text
    assert "三步上手" in html
    # 已知限制必须出现在用户可见页面，而不是只写在开发计划里
    assert "离线模式下，新写法的指令可能被判未通过" in html
    assert "执行是串行的" in html
    assert "判定只看工具轨迹" in html
