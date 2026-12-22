"""M0：健康检查、重定向、友好 404、种子幂等。"""
from __future__ import annotations

from fastapi.testclient import TestClient

from test_platform import db
from test_platform.app import create_app


def test_healthz_returns_case_count(client: TestClient):
    resp = client.get("/healthz")
    assert resp.status_code == 200
    body = resp.json()
    assert body == {"status": "ok", "db": "ok", "cases": 11}


def test_root_redirects_to_cases(client: TestClient):
    resp = client.get("/", follow_redirects=False)
    assert resp.status_code == 302
    assert resp.headers["location"] == "/cases"


def test_unknown_path_renders_friendly_404(client: TestClient):
    resp = client.get("/nope")
    assert resp.status_code == 404
    assert "页面不存在" in resp.text
    # 必须给出下一步动作，而不是空白页
    assert "回到用例管理" in resp.text


def test_api_404_keeps_json(client: TestClient):
    resp = client.get("/api/nope")
    assert resp.status_code == 404
    assert resp.json()["error"]


def test_seed_is_idempotent(db_path):
    for _ in range(2):
        app = create_app(db_path)
        with TestClient(app) as c:
            assert c.get("/healthz").json()["cases"] == 11


def test_seed_can_be_disabled(db_path):
    app = create_app(db_path, seed=False)
    with TestClient(app) as c:
        assert c.get("/healthz").json()["cases"] == 0


def test_mark_interrupted_marks_stale_runs(db_path):
    create_app(db_path)
    conn = db.connect(db_path)
    conn.execute(
        "INSERT INTO test_runs (status, mode, total) VALUES ('running','offline',1)"
    )
    conn.commit()
    marked = db.mark_interrupted(conn)
    assert marked == 1
    row = conn.execute("SELECT status, error FROM test_runs").fetchone()
    assert row["status"] == "error"
    assert "中断" in row["error"]
    conn.close()


def test_server_timing_header(client: TestClient):
    resp = client.get("/healthz")
    assert "Server-Timing" in resp.headers
