"""T1 验收：健康检查、配置解析、启动安全校验。"""
from __future__ import annotations

from pathlib import Path

from alumni_miniapp import __main__ as entry
from alumni_miniapp.app import create_app
from alumni_miniapp.config import DEFAULT_DB, resolve_db
from fastapi.testclient import TestClient


def test_healthz_ok(tmp_path: Path) -> None:
    """探活返回 ok，并回显实际库路径与内容安全 provider。"""
    db_file = tmp_path / "case.db"
    client = TestClient(create_app(db_file))

    resp = client.get("/healthz")

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["db"] == str(db_file)
    assert body["moderation"] == "mock"


def test_healthz_follows_moderation_env(tmp_path: Path, monkeypatch) -> None:
    """provider 由环境变量决定，上线切 wechat 不改代码。"""
    monkeypatch.setenv("ALUMNI_MODERATION", "wechat")
    body = TestClient(create_app(tmp_path / "case.db")).get("/healthz").json()
    assert body["moderation"] == "wechat"

    monkeypatch.setenv("ALUMNI_MODERATION", "  ")
    body = TestClient(create_app(tmp_path / "case.db")).get("/healthz").json()
    assert body["moderation"] == "mock"


def test_healthz_unavailable_db_returns_503(tmp_path: Path) -> None:
    """库打不开时必须报 503，而不是假装健康。"""
    blocker = tmp_path / "blocker"
    blocker.write_text("not a dir", encoding="utf-8")
    client = TestClient(create_app(blocker / "case.db"))

    resp = client.get("/healthz")

    assert resp.status_code == 503
    body = resp.json()
    assert body["ok"] is False
    assert body["code"] == "db_unavailable"


def test_parse_args_defaults() -> None:
    """默认只绑回环、端口 8090、库在产品根（spec A4 依赖该路径）。"""
    args = entry.parse_args([])
    assert args.host == "127.0.0.1"
    assert args.port == 8090
    assert args.db == str(DEFAULT_DB)
    assert args.allow_public is False


def test_main_rejects_public_bind_without_flag(capsys) -> None:
    """非回环地址未显式确认时拒绝启动，返回码 2。"""
    assert entry.main(["--host", "0.0.0.0", "--port", "8090"]) == 2
    assert "SECURITY_ALERT" in capsys.readouterr().err


def test_main_allows_public_bind_with_flag(monkeypatch, tmp_path: Path) -> None:
    """显式 --allow-public 后放行（替换 uvicorn.run，不真的监听端口）。"""
    captured: dict[str, object] = {}
    monkeypatch.setattr(entry.uvicorn, "run", lambda app, **kwargs: captured.update(kwargs))

    code = entry.main(["--host", "0.0.0.0", "--allow-public", "--db", str(tmp_path / "case.db")])

    assert code == 0
    assert captured["host"] == "0.0.0.0"
    assert captured["port"] == 8090


def test_resolve_db_prefers_argument_then_env(monkeypatch, tmp_path: Path) -> None:
    """库路径优先级：显式入参 > ALUMNI_DB > 默认库。"""
    assert resolve_db() == DEFAULT_DB

    monkeypatch.setenv("ALUMNI_DB", str(tmp_path / "env.db"))
    assert resolve_db() == tmp_path / "env.db"
    assert resolve_db(tmp_path / "arg.db") == tmp_path / "arg.db"
