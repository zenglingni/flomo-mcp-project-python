"""T8 验收：注销后清空身份字段、个人数据删除、帖子对他人不可见。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from alumni_miniapp import account, storage
from alumni_miniapp.config import POST_RETENTION_DAYS, ts_after
from fastapi.testclient import TestClient

ALICE = {"X-Openid": "alice"}
BOB = {"X-Openid": "bob"}


def _publish(client: TestClient, headers: dict[str, str], body: str = "行业观察") -> int:
    """发满 4 条，返回已发布帖子 id（前 3 条进待审）。"""
    post_id = 0
    for index in range(4):
        resp = client.post("/api/posts", json={"body": f"{body} #{index}"}, headers=headers)
        assert resp.status_code == 200, resp.text
        post_id = resp.json()["data"]["id"]
    assert resp.json()["data"]["status"] == "published"
    return int(post_id)


def test_delete_clears_profile_and_content(client: TestClient, make_user, conn: sqlite3.Connection) -> None:
    alice_id = make_user("alice")
    make_user("bob")
    post_id = _publish(client, ALICE)
    comment_id = client.post(
        f"/api/posts/{post_id}/comments", json={"body": "补充一点"}, headers=BOB
    ).json()["data"]["id"]
    client.post(f"/api/posts/{post_id}/like", headers=ALICE)

    resp = client.post("/api/account/delete", headers=ALICE)

    assert resp.status_code == 200
    assert resp.json()["data"]["status"] == "deleted"
    user = conn.execute("SELECT status, nickname, dept, grad_year, deleted_at FROM users WHERE id = ?", (alice_id,)).fetchone()
    assert user["status"] == "deleted"
    assert user["nickname"] == ""
    assert user["dept"] is None
    assert user["grad_year"] is None
    assert user["deleted_at"] is not None
    post = conn.execute("SELECT status, deleted_at, purge_after FROM posts WHERE id = ?", (post_id,)).fetchone()
    assert post["status"] == "deleted"
    assert post["purge_after"] is not None
    assert conn.execute("SELECT COUNT(*) FROM likes WHERE user_id = ?", (alice_id,)).fetchone()[0] == 0
    # bob 的评论不受影响（只删注销者自己的数据）
    assert conn.execute("SELECT status FROM comments WHERE id = ?", (comment_id,)).fetchone()["status"] == "pending"


def test_delete_retention_window_is_six_months(client: TestClient, make_user, conn: sqlite3.Connection) -> None:
    make_user("alice")
    post_id = _publish(client, ALICE)
    user = conn.execute("SELECT * FROM users WHERE openid = 'alice'").fetchone()

    result = account.delete_account(conn, user, ts="2026-12-24 12:00:00")

    assert result["deleted_at"] == "2026-12-24 12:00:00"
    row = conn.execute("SELECT purge_after FROM posts WHERE id = ?", (post_id,)).fetchone()
    assert row["purge_after"] == ts_after("2026-12-24 12:00:00", days=POST_RETENTION_DAYS)


def test_delete_removes_dm_threads_and_messages(client: TestClient, make_user, conn: sqlite3.Connection) -> None:
    make_user("owner")
    alice_id = make_user("alice")
    for index in range(3):
        client.post("/api/posts", json={"body": f"铺垫 {index}"}, headers={"X-Openid": "owner"})
    job_id = client.post(
        "/api/posts",
        json={"body": "内推后端", "kind": "job", "company": "某科技", "title": "后端", "city": "深圳"},
        headers={"X-Openid": "owner"},
    ).json()["data"]["id"]
    thread_id = client.post(f"/api/jobs/{job_id}/dm", json={"body": "师兄好"}, headers=ALICE).json()["data"]["thread_id"]

    client.post("/api/account/delete", headers=ALICE)

    assert conn.execute("SELECT COUNT(*) FROM dm_threads WHERE id = ?", (thread_id,)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM dm_messages WHERE thread_id = ?", (thread_id,)).fetchone()[0] == 0
    assert alice_id


def test_delete_removes_blocks(client: TestClient, make_user, conn: sqlite3.Connection) -> None:
    alice_id = make_user("alice")
    bob_id = make_user("bob")
    client.post("/api/blocks", json={"blocked_id": bob_id}, headers=ALICE)
    client.post("/api/blocks", json={"blocked_id": alice_id}, headers=BOB)

    client.post("/api/account/delete", headers=ALICE)

    assert conn.execute("SELECT COUNT(*) FROM blocks").fetchone()[0] == 0


def test_delete_purges_cert_immediately_but_keeps_verification_row(
    client: TestClient, make_user, conn: sqlite3.Connection, private_dir: Path
) -> None:
    alice_id = make_user("alice")
    cert_name = storage.save_cert(
        b"fake-jpeg-bytes", "cert.jpg", owner=str(alice_id), stamp="2026-12-23 10:00:00", target_dir=private_dir
    )
    cursor = conn.execute(
        "INSERT INTO verifications (user_id, status, dept, grad_year, cert_path, submitted_at) "
        "VALUES (?,?,?,?,?,?)",
        (alice_id, "approved", "信息科学与工程学院", 2014, cert_name, "2026-12-23 10:00:00"),
    )
    conn.commit()
    verification_id = cursor.lastrowid
    assert (private_dir / cert_name).exists()

    client.post("/api/account/delete", headers=ALICE)

    assert not (private_dir / cert_name).exists()
    row = conn.execute(
        "SELECT cert_path, cert_deleted_at FROM verifications WHERE id = ?", (verification_id,)
    ).fetchone()
    assert row is not None
    assert row["cert_path"] is None
    assert row["cert_deleted_at"] is not None


def test_delete_keeps_consents(client: TestClient, make_user, conn: sqlite3.Connection) -> None:
    alice_id = make_user("alice")
    client.post("/api/consent", json={"doc_version": "v1"}, headers=ALICE)

    client.post("/api/account/delete", headers=ALICE)

    assert conn.execute("SELECT COUNT(*) FROM consents WHERE user_id = ?", (alice_id,)).fetchone()[0] == 1


def test_feed_401_after_delete(client: TestClient, make_user) -> None:
    """A8：注销后该用户 GET /api/feed 返回 401。"""
    make_user("alice")

    client.post("/api/account/delete", headers=ALICE)
    resp = client.get("/api/feed", headers=ALICE)

    assert resp.status_code == 401
    assert resp.json()["code"] == "unauthenticated"


def test_deleted_posts_invisible_to_others(client: TestClient, make_user) -> None:
    """A8：注销后其帖子对他人不可见。"""
    make_user("alice")
    make_user("bob")
    post_id = _publish(client, ALICE)

    client.post("/api/account/delete", headers=ALICE)

    detail = client.get(f"/api/posts/{post_id}", headers=BOB)
    feed = client.get("/api/feed", headers=BOB).json()["data"]["items"]
    assert detail.status_code == 404
    assert all(item["id"] != post_id for item in feed)


def test_delete_requires_login(client: TestClient) -> None:
    resp = client.post("/api/account/delete")

    assert resp.status_code == 401


def test_second_delete_401(client: TestClient, make_user) -> None:
    make_user("alice")
    client.post("/api/account/delete", headers=ALICE)

    resp = client.post("/api/account/delete", headers=ALICE)

    assert resp.status_code == 401
