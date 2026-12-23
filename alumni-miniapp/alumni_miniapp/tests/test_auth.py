"""T3 验收：邀请码、单独同意、证件上传、身份查询与发言闸。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from alumni_miniapp import auth, storage
from alumni_miniapp.schemas import ApiError
from fastapi.testclient import TestClient

CERT_BYTES = b"\xff\xd8\xff\xe0" + b"fake-jpeg-body"


def _headers(openid: str = "u-2014") -> dict[str, str]:
    return {"X-Openid": openid}


def _submit(client: TestClient, *, openid: str = "u-2014", **data: str):
    payload = {
        "dept": "信息科学与工程学院",
        "grad_year": "2014",
        "invite_code": "HNU-2014",
    }
    payload.update(data)
    return client.post(
        "/api/verify",
        data=payload,
        files={"cert": ("cert.jpg", CERT_BYTES, "image/jpeg")},
        headers=_headers(openid),
    )


def _consent(client: TestClient, openid: str = "u-2014"):
    return client.post("/api/consent", json={"doc_version": "v1"}, headers=_headers(openid))


# --------------------------------------------------------------------------- 身份


def test_missing_openid_is_401(client: TestClient) -> None:
    resp = client.get("/api/me")

    assert resp.status_code == 401
    assert resp.json()["code"] == "unauthenticated"


def test_first_login_registers_unverified_user(client: TestClient) -> None:
    body = client.get("/api/me", headers=_headers("u-2014")).json()

    assert body["ok"] is True
    data = body["data"]
    assert data["status"] == "unverified"
    assert data["verified"] is False
    assert data["school"] == "湖南大学"
    assert data["nickname"].startswith("校友")
    assert "openid" not in data


def test_deleted_user_cannot_come_back(client: TestClient, conn: sqlite3.Connection) -> None:
    client.get("/api/me", headers=_headers("u-2014"))
    conn.execute("UPDATE users SET status = 'deleted' WHERE openid = 'u-2014'")
    conn.commit()

    resp = client.get("/api/me", headers=_headers("u-2014"))

    assert resp.status_code == 401
    assert resp.json()["code"] == "unauthenticated"


# --------------------------------------------------------------------------- 邀请码


def test_invite_check_reports_remaining(client: TestClient) -> None:
    body = client.post("/api/invites/check", json={"code": "HNU-2013"}, headers=_headers()).json()

    assert body["ok"] is True
    assert body["data"]["remaining"] == 3


def test_invite_check_rejects_unknown_code(client: TestClient) -> None:
    resp = client.post("/api/invites/check", json={"code": "NOT-EXIST"}, headers=_headers())

    assert resp.status_code == 403
    assert resp.json()["code"] == "invite_invalid"


def test_invite_check_rejects_exhausted_code(client: TestClient, conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE invites SET used = max_uses WHERE code = 'HNU-2013'")
    conn.commit()

    resp = client.post("/api/invites/check", json={"code": "HNU-2013"}, headers=_headers())

    assert resp.status_code == 403
    assert resp.json()["code"] == "invite_exhausted"


def test_invite_expired_is_invalid(conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE invites SET expires_at = '2020-01-01 00:00:00' WHERE code = 'HNU-2013'")
    conn.commit()

    with pytest.raises(ApiError) as excinfo:
        auth.validate_invite(conn, "HNU-2013")

    assert excinfo.value.code == "invite_invalid"


def test_consume_invite_increments_once(conn: sqlite3.Connection) -> None:
    auth.consume_invite(conn, "HNU-2013")
    assert conn.execute("SELECT used FROM invites WHERE code = 'HNU-2013'").fetchone()["used"] == 1


# --------------------------------------------------------------------------- 单独同意


def test_consent_is_recorded_once(client: TestClient) -> None:
    first = _consent(client).json()["data"]
    second = _consent(client).json()["data"]

    assert first == second
    assert first["doc_version"] == "v1"


def test_verify_requires_consent(client: TestClient) -> None:
    resp = _submit(client)

    assert resp.status_code == 422
    assert resp.json()["code"] == "consent_required"


# --------------------------------------------------------------------------- 认证提交


def test_verify_rejects_bad_year(client: TestClient) -> None:
    _consent(client)

    resp = _submit(client, grad_year="2012")

    assert resp.status_code == 422
    assert resp.json()["code"] == "bad_year"


def test_verify_rejects_non_image(client: TestClient) -> None:
    _consent(client)

    resp = client.post(
        "/api/verify",
        data={"dept": "信息科学与工程学院", "grad_year": "2014", "invite_code": "HNU-2014"},
        files={"cert": ("cert.pdf", b"%PDF-1.4", "application/pdf")},
        headers=_headers(),
    )

    assert resp.status_code == 422
    assert resp.json()["code"] == "bad_cert"


def test_verify_success_marks_pending_and_stores_cert(
    client: TestClient, conn: sqlite3.Connection, private_dir: Path
) -> None:
    _consent(client)

    body = _submit(client).json()

    assert body["ok"] is True
    assert body["data"]["status"] == "pending"

    verification = conn.execute("SELECT * FROM verifications").fetchone()
    assert verification["status"] == "pending"
    assert verification["grad_year"] == 2014
    assert verification["cert_path"] and verification["cert_deleted_at"] is None
    # 原图落在注入的 private 目录，且不在别处
    assert (private_dir / verification["cert_path"]).read_bytes() == CERT_BYTES
    # 认证结论只在校验通过时写入，提交阶段不得提前写 identity
    user = conn.execute("SELECT * FROM users WHERE openid = 'u-2014'").fetchone()
    assert user["status"] == "pending"
    assert user["dept"] is None and user["grad_year"] is None
    assert conn.execute("SELECT used FROM invites WHERE code = 'HNU-2014'").fetchone()["used"] == 1

    assert client.get("/api/me", headers=_headers()).json()["data"]["status"] == "pending"


def test_verify_twice_returns_409(client: TestClient) -> None:
    _consent(client)
    assert _submit(client).status_code == 200

    resp = _submit(client)

    assert resp.status_code == 409
    assert resp.json()["code"] == "verify_pending"


def test_verify_rejects_exhausted_invite(client: TestClient, conn: sqlite3.Connection) -> None:
    _consent(client)
    conn.execute("UPDATE invites SET used = max_uses WHERE code = 'HNU-2014'")
    conn.commit()

    resp = _submit(client)

    assert resp.status_code == 403
    assert resp.json()["code"] == "invite_exhausted"
    # 名额不够时不得落任何认证行
    assert conn.execute("SELECT COUNT(*) FROM verifications").fetchone()[0] == 0


def test_verify_allowed_again_after_rejection(client: TestClient, conn: sqlite3.Connection) -> None:
    """驳回后重新提交：状态回到 pending，且再消耗一次邀请码名额。"""
    _consent(client)
    assert _submit(client).status_code == 200
    conn.execute("UPDATE users SET status = 'rejected' WHERE openid = 'u-2014'")
    conn.execute("UPDATE verifications SET status = 'rejected', reason = '照片模糊'")
    conn.commit()

    resp = _submit(client)

    assert resp.status_code == 200
    assert conn.execute("SELECT COUNT(*) FROM verifications").fetchone()[0] == 2
    assert conn.execute("SELECT used FROM invites WHERE code = 'HNU-2014'").fetchone()["used"] == 2


# --------------------------------------------------------------------------- 认证状态（P3 用）


def test_me_has_no_verification_before_submit(client: TestClient) -> None:
    data = client.get("/api/me", headers=_headers()).json()["data"]

    assert data["latest_verification"] is None


def test_me_exposes_pending_verification(client: TestClient) -> None:
    _consent(client)
    _submit(client)

    data = client.get("/api/me", headers=_headers()).json()["data"]

    assert data["status"] == "pending"
    assert data["latest_verification"]["status"] == "pending"
    assert data["latest_verification"]["submitted_at"]
    assert data["latest_verification"]["reason"] is None


def test_me_exposes_reject_reason(client: TestClient, conn: sqlite3.Connection) -> None:
    """P3 驳回态必须能展示具体原因，不能只说「审核未通过」。"""
    _consent(client)
    _submit(client)
    conn.execute("UPDATE users SET status = 'rejected' WHERE openid = 'u-2014'")
    conn.execute(
        "UPDATE verifications SET status = 'rejected', reason = '证件照片不清晰', reviewed_at = '2026-12-23 18:40:00'"
    )
    conn.commit()

    data = client.get("/api/me", headers=_headers()).json()["data"]

    assert data["status"] == "rejected"
    assert data["latest_verification"]["reason"] == "证件照片不清晰"
    assert data["latest_verification"]["reviewed_at"] == "2026-12-23 18:40:00"


# --------------------------------------------------------------------------- 发言闸


def test_require_verified_blocks_unverified() -> None:
    user = {"status": "unverified"}

    with pytest.raises(ApiError) as excinfo:
        auth.require_verified(user)

    assert excinfo.value.status == 403
    assert excinfo.value.code == "not_verified"


def test_require_verified_passes_verified() -> None:
    user = {"status": "verified"}
    assert auth.require_verified(user) is user


# --------------------------------------------------------------------------- storage


def test_save_cert_returns_relative_name(private_dir: Path) -> None:
    name = storage.save_cert(CERT_BYTES, "证件.JPG", owner="7", stamp="2026-12-23 10:00:00", target_dir=private_dir)

    assert "/" not in name and "\\" not in name
    assert name.endswith(".jpg")
    assert (private_dir / name).read_bytes() == CERT_BYTES


def test_save_cert_rejects_oversize(private_dir: Path) -> None:
    oversize = b"0" * (5 * 1024 * 1024 + 1)

    with pytest.raises(storage.CertRejected):
        storage.save_cert(oversize, "cert.jpg", owner="7", stamp="20261223", target_dir=private_dir)


def test_save_cert_rejects_unsupported_suffix(private_dir: Path) -> None:
    with pytest.raises(storage.CertRejected):
        storage.save_cert(CERT_BYTES, "cert.gif", owner="7", stamp="20261223", target_dir=private_dir)


def test_save_cert_rejects_empty(private_dir: Path) -> None:
    with pytest.raises(storage.CertRejected):
        storage.save_cert(b"", "cert.jpg", owner="7", stamp="20261223", target_dir=private_dir)


def test_cert_path_blocks_traversal(private_dir: Path) -> None:
    with pytest.raises(storage.CertRejected):
        storage.cert_path("../escape.jpg", private_dir)


def test_delete_cert(private_dir: Path) -> None:
    name = storage.save_cert(CERT_BYTES, "cert.jpg", owner="7", stamp="20261223", target_dir=private_dir)

    assert storage.delete_cert(name, private_dir) is True
    assert storage.delete_cert(name, private_dir) is False
