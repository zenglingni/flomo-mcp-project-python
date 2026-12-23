"""T7 验收：举报分级与 24h 处置时限、拉黑双向不可见、处置动作。"""
from __future__ import annotations

import sqlite3

import pytest
from alumni_miniapp import report
from alumni_miniapp.config import POST_RETENTION_DAYS, REPORT_DISPOSE_HOURS, ts_after
from alumni_miniapp.schemas import ApiError
from fastapi.testclient import TestClient

ALICE = {"X-Openid": "alice"}
BOB = {"X-Openid": "bob"}


def _publish(client: TestClient, headers: dict[str, str], body: str) -> int:
    """发满 4 条，拿到一条已发布的帖子（前 3 条进待审）。"""
    post_id = 0
    for index in range(4):
        resp = client.post("/api/posts", json={"body": f"{body} #{index}"}, headers=headers)
        assert resp.status_code == 200, resp.text
        post_id = resp.json()["data"]["id"]
    assert resp.json()["data"]["status"] == "published"
    return int(post_id)


def _report(client: TestClient, payload: dict, headers: dict[str, str] = BOB):
    return client.post("/api/reports", json=payload, headers=headers)


# --------------------------------------------------------------------------- 举报


def test_report_stores_level_and_due_at(client: TestClient, make_user, conn: sqlite3.Connection) -> None:
    """A7：举报落库含 level 与 dispose_due_at。"""
    make_user("alice")
    make_user("bob")
    post_id = _publish(client, ALICE, "行业观察")

    resp = _report(client, {"target_type": "post", "target_id": post_id, "level": "spam", "note": "疑似广告"})

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["level"] == "spam"
    assert data["status"] == "open"
    assert data["dispose_due_at"] == ts_after(data["created_at"], hours=REPORT_DISPOSE_HOURS)
    row = conn.execute("SELECT level, dispose_due_at FROM reports WHERE id = ?", (data["id"],)).fetchone()
    assert row["level"] == "spam"
    assert row["dispose_due_at"] == data["dispose_due_at"]


def test_report_duplicate_409(client: TestClient, make_user) -> None:
    make_user("alice")
    make_user("bob")
    post_id = _publish(client, ALICE, "行业观察")
    payload = {"target_type": "post", "target_id": post_id, "level": "abuse"}

    assert _report(client, payload).status_code == 200
    second = _report(client, payload)

    assert second.status_code == 409
    assert second.json()["code"] == "report_duplicate"


def test_report_missing_target_404(client: TestClient, make_user) -> None:
    make_user("bob")

    resp = _report(client, {"target_type": "post", "target_id": 99999, "level": "spam"})

    assert resp.status_code == 404
    assert resp.json()["code"] == "not_found"


def test_report_level_required(client: TestClient, make_user) -> None:
    make_user("alice")
    make_user("bob")
    post_id = _publish(client, ALICE, "行业观察")

    missing = _report(client, {"target_type": "post", "target_id": post_id})
    bad = _report(client, {"target_type": "post", "target_id": post_id, "level": "unknown"})

    assert missing.status_code == 422
    assert bad.status_code == 422
    assert bad.json()["code"] == "invalid_param"


def test_report_on_comment_and_user(client: TestClient, make_user, conn: sqlite3.Connection) -> None:
    alice_id = make_user("alice")
    make_user("bob")
    post_id = _publish(client, ALICE, "行业观察")
    comment_id = client.post(
        f"/api/posts/{post_id}/comments", json={"body": "说得不对"}, headers=BOB
    ).json()["data"]["id"]

    comment_report = _report(client, {"target_type": "comment", "target_id": comment_id, "level": "abuse"})
    user_report = _report(client, {"target_type": "user", "target_id": alice_id, "level": "privacy"})

    assert comment_report.status_code == 200
    assert user_report.status_code == 200
    assert conn.execute("SELECT COUNT(*) FROM reports").fetchone()[0] == 2


def test_report_requires_login(client: TestClient) -> None:
    resp = client.post("/api/reports", json={"target_type": "post", "target_id": 1, "level": "spam"})

    assert resp.status_code == 401


# --------------------------------------------------------------------------- 拉黑


def test_block_hides_both_directions(client: TestClient, make_user) -> None:
    """A7：拉黑后双方 GET /api/feed 互不出现。"""
    alice_id = make_user("alice")
    bob_id = make_user("bob")
    _publish(client, ALICE, "子非鱼")
    _publish(client, BOB, "世界很大")

    blocked = client.post("/api/blocks", json={"blocked_id": bob_id}, headers=ALICE)

    assert blocked.status_code == 200
    assert blocked.json()["data"] == {"blocked_id": bob_id, "blocked": True}

    alice_feed = client.get("/api/feed", headers=ALICE).json()["data"]["items"]
    bob_feed = client.get("/api/feed", headers=BOB).json()["data"]["items"]
    assert {item["author"]["id"] for item in alice_feed} == {alice_id}
    assert {item["author"]["id"] for item in bob_feed} == {bob_id}


def test_unblock_restores_visibility(client: TestClient, make_user) -> None:
    alice_id = make_user("alice")
    bob_id = make_user("bob")
    _publish(client, ALICE, "子非鱼")
    _publish(client, BOB, "世界很大")
    client.post("/api/blocks", json={"blocked_id": bob_id}, headers=ALICE)

    unblocked = client.post("/api/blocks", json={"blocked_id": bob_id}, headers=ALICE)

    assert unblocked.json()["data"]["blocked"] is False
    alice_feed = client.get("/api/feed", headers=ALICE).json()["data"]["items"]
    assert {item["author"]["id"] for item in alice_feed} == {alice_id, bob_id}


def test_block_self_422(client: TestClient, make_user) -> None:
    alice_id = make_user("alice")

    resp = client.post("/api/blocks", json={"blocked_id": alice_id}, headers=ALICE)

    assert resp.status_code == 422
    assert resp.json()["code"] == "bad_target"


def test_block_missing_user_404(client: TestClient, make_user) -> None:
    make_user("alice")

    resp = client.post("/api/blocks", json={"blocked_id": 99999}, headers=ALICE)

    assert resp.status_code == 404
    assert resp.json()["code"] == "not_found"


# --------------------------------------------------------------------------- 处置


def _open_report(client: TestClient, conn: sqlite3.Connection, target_type: str = "post") -> tuple[int, int]:
    """造一条待处置举报，返回 ``(report_id, target_id)``。"""
    alice_id = _ensure_verified_user(conn, "alice")
    _ensure_verified_user(conn, "bob")
    post_id = _publish(client, ALICE, "待处理内容")
    target_id = alice_id if target_type == "user" else post_id
    resp = _report(client, {"target_type": target_type, "target_id": target_id, "level": "abuse"})
    assert resp.status_code == 200, resp.text
    return int(resp.json()["data"]["id"]), target_id


def _ensure_verified_user(conn: sqlite3.Connection, openid: str) -> int:
    """直接建已认证用户（处置类用例不关心认证链路）。"""
    cursor = conn.execute(
        "INSERT INTO users (openid, nickname, school, dept, grad_year, status, created_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (openid, f"校友{openid}", "湖南大学", "信息科学与工程学院", 2014, "verified", "2026-12-23 10:00:00"),
    )
    conn.commit()
    return int(cursor.lastrowid)


def test_dispose_warn_keeps_content(client: TestClient, conn: sqlite3.Connection) -> None:
    report_id, post_id = _open_report(client, conn)

    result = report.dispose(conn, report_id, "warn")

    assert result["status"] == "disposed"
    assert result["action"] == "warn"
    status = conn.execute("SELECT status FROM posts WHERE id = ?", (post_id,)).fetchone()["status"]
    assert status == "published"


def test_dispose_remove_marks_post_deleted_with_retention(client: TestClient, conn: sqlite3.Connection) -> None:
    report_id, post_id = _open_report(client, conn)

    report.dispose(conn, report_id, "remove", ts="2026-12-24 12:00:00")

    row = conn.execute("SELECT status, deleted_at, purge_after FROM posts WHERE id = ?", (post_id,)).fetchone()
    assert row["status"] == "deleted"
    assert row["deleted_at"] == "2026-12-24 12:00:00"
    assert row["purge_after"] == ts_after("2026-12-24 12:00:00", days=POST_RETENTION_DAYS)


def test_dispose_remove_comment(client: TestClient, conn: sqlite3.Connection) -> None:
    _ensure_verified_user(conn, "alice")
    _ensure_verified_user(conn, "bob")
    post_id = _publish(client, ALICE, "正常内容")
    comment_id = client.post(
        f"/api/posts/{post_id}/comments", json={"body": "攻击性言论"}, headers=BOB
    ).json()["data"]["id"]
    # 评论首条进待审，改为已发布以便举报可见
    conn.execute("UPDATE comments SET status = 'published' WHERE id = ?", (comment_id,))
    conn.commit()
    report_id = _report(
        client, {"target_type": "comment", "target_id": comment_id, "level": "abuse"}, headers=ALICE
    ).json()["data"]["id"]

    report.dispose(conn, report_id, "remove")

    assert conn.execute("SELECT status FROM comments WHERE id = ?", (comment_id,)).fetchone()["status"] == "deleted"


def test_dispose_ban_marks_author_deleted(client: TestClient, conn: sqlite3.Connection) -> None:
    report_id, _ = _open_report(client, conn)

    report.dispose(conn, report_id, "ban", ts="2026-12-24 12:00:00")

    row = conn.execute("SELECT status, deleted_at FROM users WHERE openid = 'alice'").fetchone()
    assert row["status"] == "deleted"
    assert row["deleted_at"] == "2026-12-24 12:00:00"


def test_dispose_ban_on_user_target(client: TestClient, conn: sqlite3.Connection) -> None:
    report_id, alice_id = _open_report(client, conn, target_type="user")

    report.dispose(conn, report_id, "ban")

    assert conn.execute("SELECT status FROM users WHERE id = ?", (alice_id,)).fetchone()["status"] == "deleted"


def test_dispose_twice_409(client: TestClient, conn: sqlite3.Connection) -> None:
    report_id, _ = _open_report(client, conn)
    report.dispose(conn, report_id, "warn")

    with pytest.raises(ApiError) as excinfo:
        report.dispose(conn, report_id, "warn")

    assert excinfo.value.status == 409
    assert excinfo.value.code == "already_disposed"


def test_dispose_bad_action_422(client: TestClient, conn: sqlite3.Connection) -> None:
    report_id, _ = _open_report(client, conn)

    with pytest.raises(ApiError) as excinfo:
        report.dispose(conn, report_id, "explode")

    assert excinfo.value.status == 422
    assert excinfo.value.code == "bad_action"


def test_dispose_missing_404(conn: sqlite3.Connection) -> None:
    with pytest.raises(ApiError) as excinfo:
        report.dispose(conn, 99999, "warn")

    assert excinfo.value.status == 404


def test_list_open_reports_orders_by_due(client: TestClient, conn: sqlite3.Connection) -> None:
    report_id, _ = _open_report(client, conn)
    conn.execute("UPDATE reports SET dispose_due_at = '2026-12-23 09:00:00' WHERE id = ?", (report_id,))
    conn.commit()

    rows = report.list_open_reports(conn)

    assert [row["id"] for row in rows] == [report_id]
