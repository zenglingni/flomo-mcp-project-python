"""T4 验收：人工审核、证件缩略图鉴权、24h 清理与帖子保留期清理。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from alumni_miniapp import tasks
from alumni_miniapp.config import now, ts_after
from fastapi.testclient import TestClient

TOKEN = "test-admin-token"
CERT_BYTES = b"\xff\xd8\xff\xe0" + b"fake-jpeg-body"
HEADERS = {"X-Openid": "u-2014"}


@pytest.fixture()
def admin(monkeypatch) -> str:
    """启用审核页并返回令牌。"""
    monkeypatch.setenv("ALUMNI_ADMIN_TOKEN", TOKEN)
    return TOKEN


def _submit(client: TestClient) -> int:
    """走完「同意 → 提交认证」，返回 verification id。"""
    client.post("/api/consent", json={"doc_version": "v1"}, headers=HEADERS)
    resp = client.post(
        "/api/verify",
        data={"dept": "信息科学与工程学院", "grad_year": "2014", "invite_code": "HNU-2014"},
        files={"cert": ("cert.jpg", CERT_BYTES, "image/jpeg")},
        headers=HEADERS,
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]["verification_id"]


# --------------------------------------------------------------------------- 访问控制


def test_admin_disabled_without_token_env(client: TestClient, monkeypatch) -> None:
    monkeypatch.delenv("ALUMNI_ADMIN_TOKEN", raising=False)

    resp = client.get("/admin/review", params={"token": "whatever"})

    assert resp.status_code == 403
    assert resp.json()["code"] == "admin_forbidden"


def test_admin_rejects_wrong_token(client: TestClient, admin: str) -> None:
    resp = client.get("/admin/review", params={"token": "wrong"})

    assert resp.status_code == 403
    assert resp.json()["code"] == "admin_forbidden"


def test_admin_accepts_bearer_header(client: TestClient, admin: str) -> None:
    resp = client.get("/admin/review", headers={"Authorization": f"Bearer {admin}"})

    assert resp.status_code == 200


# --------------------------------------------------------------------------- 列表与缩略图


def test_admin_page_lists_pending(client: TestClient, admin: str) -> None:
    verification_id = _submit(client)

    resp = client.get("/admin/review", params={"token": admin})

    assert resp.status_code == 200
    assert "信息科学与工程学院" in resp.text
    assert "2014 届" in resp.text
    assert f"/admin/review/{verification_id}/cert?token={admin}" in resp.text


def test_admin_page_empty_state(client: TestClient, admin: str) -> None:
    resp = client.get("/admin/review", params={"token": admin})

    assert resp.status_code == 200
    assert "当前没有待审的认证申请" in resp.text


def test_admin_cert_serves_image_bytes(client: TestClient, admin: str) -> None:
    verification_id = _submit(client)

    resp = client.get(f"/admin/review/{verification_id}/cert", params={"token": admin})

    assert resp.status_code == 200
    assert resp.content == CERT_BYTES


def test_admin_cert_requires_token(client: TestClient, admin: str) -> None:
    verification_id = _submit(client)

    resp = client.get(f"/admin/review/{verification_id}/cert")

    assert resp.status_code == 403


def test_admin_cert_404_after_purge(client: TestClient, admin: str, conn: sqlite3.Connection) -> None:
    verification_id = _submit(client)
    conn.execute(
        "UPDATE verifications SET submitted_at = ? WHERE id = ?",
        (ts_after(hours=-25), verification_id),
    )
    conn.commit()
    tasks.purge_certs(conn, ts=now(), private_dir=client.app.state.private_dir)

    resp = client.get(f"/admin/review/{verification_id}/cert", params={"token": admin})

    assert resp.status_code == 404
    assert resp.json()["code"] == "not_found"


# --------------------------------------------------------------------------- 审核动作


def test_approve_writes_identity(client: TestClient, admin: str, conn: sqlite3.Connection) -> None:
    verification_id = _submit(client)

    resp = client.post(
        f"/admin/review/{verification_id}",
        data={"decision": "approve"},
        params={"token": admin},
        follow_redirects=False,
    )

    assert resp.status_code == 303
    user = conn.execute("SELECT * FROM users WHERE openid = 'u-2014'").fetchone()
    assert user["status"] == "verified"
    assert user["dept"] == "信息科学与工程学院"
    assert user["grad_year"] == 2014
    assert user["school"] == "湖南大学"
    verification = conn.execute("SELECT * FROM verifications WHERE id = ?", (verification_id,)).fetchone()
    assert verification["status"] == "approved"
    assert verification["reviewed_at"] is not None
    assert verification["reviewer"] == "admin"
    assert client.get("/api/me", headers=HEADERS).json()["data"]["verified"] is True


def test_reject_requires_reason(client: TestClient, admin: str, conn: sqlite3.Connection) -> None:
    verification_id = _submit(client)

    resp = client.post(
        f"/admin/review/{verification_id}",
        data={"decision": "reject", "reason": "   "},
        params={"token": admin},
        follow_redirects=False,
    )

    assert resp.status_code == 422
    assert resp.json()["code"] == "reason_required"
    assert conn.execute("SELECT status FROM verifications WHERE id = ?", (verification_id,)).fetchone()[0] == "pending"


def test_reject_marks_user_rejected(client: TestClient, admin: str, conn: sqlite3.Connection) -> None:
    verification_id = _submit(client)

    resp = client.post(
        f"/admin/review/{verification_id}",
        data={"decision": "reject", "reason": "毕业证照片模糊，请重新拍摄"},
        params={"token": admin},
        follow_redirects=False,
    )

    assert resp.status_code == 303
    assert conn.execute("SELECT status FROM users WHERE openid = 'u-2014'").fetchone()[0] == "rejected"
    verification = conn.execute("SELECT * FROM verifications WHERE id = ?", (verification_id,)).fetchone()
    assert verification["status"] == "rejected"
    assert verification["reason"] == "毕业证照片模糊，请重新拍摄"


def test_review_twice_conflicts(client: TestClient, admin: str) -> None:
    verification_id = _submit(client)
    client.post(
        f"/admin/review/{verification_id}",
        data={"decision": "approve"},
        params={"token": admin},
        follow_redirects=False,
    )

    resp = client.post(
        f"/admin/review/{verification_id}",
        data={"decision": "approve"},
        params={"token": admin},
        follow_redirects=False,
    )

    assert resp.status_code == 409
    assert resp.json()["code"] == "already_reviewed"


def test_review_unknown_id_404(client: TestClient, admin: str) -> None:
    resp = client.post(
        "/admin/review/99999",
        data={"decision": "approve"},
        params={"token": admin},
        follow_redirects=False,
    )

    assert resp.status_code == 404
    assert resp.json()["code"] == "not_found"


def test_review_bad_decision(client: TestClient, admin: str) -> None:
    verification_id = _submit(client)

    resp = client.post(
        f"/admin/review/{verification_id}",
        data={"decision": "maybe"},
        params={"token": admin},
        follow_redirects=False,
    )

    assert resp.status_code == 422
    assert resp.json()["code"] == "bad_decision"


# --------------------------------------------------------------------------- 24h 清理


def test_purge_certs_after_24h_keeps_verification_row(
    client: TestClient, conn: sqlite3.Connection, private_dir: Path
) -> None:
    """A3：25 小时后原图不存在，认证结论行仍在。"""
    verification_id = _submit(client)
    cert_name = conn.execute("SELECT cert_path FROM verifications WHERE id = ?", (verification_id,)).fetchone()[0]
    assert (private_dir / cert_name).exists()
    conn.execute(
        "UPDATE verifications SET submitted_at = ? WHERE id = ?",
        (ts_after(hours=-25), verification_id),
    )
    conn.commit()

    result = tasks.purge_certs(conn, ts=now(), private_dir=private_dir)

    assert result["purged"] == 1
    assert not (private_dir / cert_name).exists()
    row = conn.execute("SELECT * FROM verifications WHERE id = ?", (verification_id,)).fetchone()
    assert row is not None
    assert row["cert_path"] is None
    assert row["cert_deleted_at"] is not None
    assert row["dept"] == "信息科学与工程学院"


def test_purge_certs_keeps_fresh_upload(
    client: TestClient, conn: sqlite3.Connection, private_dir: Path
) -> None:
    verification_id = _submit(client)
    cert_name = conn.execute("SELECT cert_path FROM verifications WHERE id = ?", (verification_id,)).fetchone()[0]

    result = tasks.purge_certs(conn, ts=now(), private_dir=private_dir)

    assert result["purged"] == 0
    assert (private_dir / cert_name).exists()


def test_purge_certs_tolerates_missing_file(
    client: TestClient, conn: sqlite3.Connection, private_dir: Path
) -> None:
    """文件被人工删掉也要把路径置空，避免数据库里长期挂着已失效路径。"""
    verification_id = _submit(client)
    cert_name = conn.execute("SELECT cert_path FROM verifications WHERE id = ?", (verification_id,)).fetchone()[0]
    (private_dir / cert_name).unlink()
    conn.execute(
        "UPDATE verifications SET submitted_at = ? WHERE id = ?",
        (ts_after(hours=-30), verification_id),
    )
    conn.commit()

    result = tasks.purge_certs(conn, ts=now(), private_dir=private_dir)

    assert result["purged"] == 1
    assert conn.execute("SELECT cert_path FROM verifications WHERE id = ?", (verification_id,)).fetchone()[0] is None


def test_purge_deleted_posts_respects_retention(conn: sqlite3.Connection) -> None:
    stamp = now()
    conn.execute(
        "INSERT INTO posts (user_id, kind, body, status, created_at, deleted_at, purge_after) "
        "VALUES (1,'post','过期帖','deleted',?,?,?)",
        (stamp, stamp, ts_after(days=-1)),
    )
    conn.execute(
        "INSERT INTO posts (user_id, kind, body, status, created_at, deleted_at, purge_after) "
        "VALUES (1,'post','保留中','deleted',?,?,?)",
        (stamp, stamp, ts_after(days=30)),
    )
    conn.commit()

    removed = tasks.purge_deleted_posts(conn, ts=stamp)

    assert removed == 1
    assert [row[0] for row in conn.execute("SELECT body FROM posts").fetchall()] == ["保留中"]


def test_run_purge_opens_own_connection(
    client: TestClient, db_path: Path, private_dir: Path, conn: sqlite3.Connection
) -> None:
    verification_id = _submit(client)
    conn.execute(
        "UPDATE verifications SET submitted_at = ? WHERE id = ?",
        (ts_after(hours=-25), verification_id),
    )
    conn.commit()

    result = tasks.run_purge(db_path, private_dir, ts=now())

    assert result == {"purged_certs": 1, "purged_posts": 0}
