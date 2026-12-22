"""M0：健康检查、重定向、友好 404、种子幂等。"""
from __future__ import annotations

from fastapi.testclient import TestClient

from test_platform import config, db
from test_platform.app import create_app


def test_create_app_loads_project_env(tmp_path, monkeypatch):
    """回归：服务进程必须自己加载 .env，否则余额预检会把真实模式误拦为 nokey。"""
    calls: list[object] = []
    monkeypatch.setattr("test_platform.app.load_project_env", lambda: calls.append(1))

    create_app(tmp_path / "app.db", start_executor=False)
    assert calls, "create_app 没有调用 load_project_env，父进程将读不到模型 Key"


def test_load_project_env_reads_file_without_overriding(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("TP_TEST_INJECTED=from-dotenv\nTP_TEST_EXISTING=from-dotenv\n", encoding="utf-8")
    monkeypatch.delenv("TP_TEST_INJECTED", raising=False)
    monkeypatch.setenv("TP_TEST_EXISTING", "from-shell")

    config.load_project_env(env_file)

    import os

    assert os.environ["TP_TEST_INJECTED"] == "from-dotenv"
    # 已存在的环境变量优先，与 src 的 load_env_safely 口径一致
    assert os.environ["TP_TEST_EXISTING"] == "from-shell"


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
