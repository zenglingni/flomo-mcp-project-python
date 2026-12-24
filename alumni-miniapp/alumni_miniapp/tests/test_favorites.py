"""收藏功能验收：收藏/取消、内容收藏态、我的收藏列表、注销清理、与点赞互不影响。"""
from __future__ import annotations

import sqlite3

from alumni_miniapp.config import now
from fastapi.testclient import TestClient

ALICE = {"X-Openid": "alice"}
BOB = {"X-Openid": "bob"}


def _add_post(
    conn: sqlite3.Connection,
    user_id: int,
    *,
    body: str = "行业观察",
    kind: str = "post",
    status: str = "published",
    created_at: str | None = None,
) -> int:
    """直接造内容（跳过机审与「前 3 条先审后发」），让用例只关注收藏行为。"""
    cursor = conn.execute(
        "INSERT INTO posts (user_id, kind, body, status, created_at) VALUES (?,?,?,?,?)",
        (user_id, kind, body, status, created_at or now()),
    )
    conn.commit()
    return int(cursor.lastrowid)


def _add_job(conn: sqlite3.Connection, post_id: int) -> None:
    """给岗位类内容补 jobs 扩展行，验证收藏列表也能带出岗位字段。"""
    conn.execute(
        "INSERT INTO jobs (post_id, company, title, city, years) VALUES (?,?,?,?,?)",
        (post_id, "某电商中台", "后端开发", "杭州", "3-5 年"),
    )
    conn.commit()


def _favorite(client: TestClient, post_id: int, headers: dict[str, str] = BOB):
    """调用收藏接口（同一接口即收藏/取消）。"""
    return client.post(f"/api/posts/{post_id}/favorite", headers=headers)


def test_toggle_favorite_adds_then_removes(
    client: TestClient, make_user, conn: sqlite3.Connection
) -> None:
    """A1：重复点击同一接口在收藏/取消之间切换，库内记录同步增删。"""
    alice_id = make_user("alice")
    bob_id = make_user("bob")
    post_id = _add_post(conn, alice_id)

    first = _favorite(client, post_id)
    assert first.status_code == 200
    data = first.json()["data"]
    assert data == {"post_id": post_id, "favorited": True, "favorites": 1}
    row = conn.execute(
        "SELECT created_at FROM favorites WHERE post_id = ? AND user_id = ?", (post_id, bob_id)
    ).fetchone()
    assert row is not None and row["created_at"]

    second = _favorite(client, post_id)
    assert second.status_code == 200
    assert second.json()["data"] == {"post_id": post_id, "favorited": False, "favorites": 0}
    assert conn.execute("SELECT COUNT(*) FROM favorites").fetchone()[0] == 0


def test_favorite_unknown_or_unpublished_404(client: TestClient, make_user, conn: sqlite3.Connection) -> None:
    """A2：不存在 / 未发布的内容不可收藏。"""
    alice_id = make_user("alice")
    make_user("bob")
    pending_id = _add_post(conn, alice_id, status="pending")

    missing = _favorite(client, 99999)
    unpublished = _favorite(client, pending_id)

    assert missing.status_code == 404
    assert missing.json()["code"] == "not_found"
    assert unpublished.status_code == 404
    assert unpublished.json()["code"] == "not_found"


def test_favorite_requires_login(client: TestClient) -> None:
    """收藏属于登录态操作，未登录一律 401。"""
    resp = client.post("/api/posts/1/favorite")

    assert resp.status_code == 401
    assert resp.json()["code"] == "unauthenticated"


def test_feed_and_detail_expose_favorite_state(
    client: TestClient, make_user, conn: sqlite3.Connection
) -> None:
    """A3：信息流与详情都返回 favorites / favorited，且区分「谁收藏的」。"""
    alice_id = make_user("alice")
    make_user("bob")
    post_id = _add_post(conn, alice_id, body="分享一条行业信息")

    assert _favorite(client, post_id, BOB).status_code == 200

    feed_for_bob = client.get("/api/feed", headers=BOB).json()["data"]["items"]
    feed_for_alice = client.get("/api/feed", headers=ALICE).json()["data"]["items"]
    assert feed_for_bob[0]["favorites"] == 1
    assert feed_for_bob[0]["favorited"] is True
    assert feed_for_alice[0]["favorites"] == 1
    assert feed_for_alice[0]["favorited"] is False

    detail = client.get(f"/api/posts/{post_id}", headers=BOB).json()["data"]
    assert detail["favorites"] == 1
    assert detail["favorited"] is True


def test_favorites_list_only_mine_published_and_ordered(
    client: TestClient, make_user, conn: sqlite3.Connection
) -> None:
    """A4：仅本人收藏、仅已发布、按收藏时间倒序；他人收藏不出现。"""
    alice_id = make_user("alice")
    bob_id = make_user("bob")
    first_id = _add_post(conn, alice_id, body="第一条")
    second_id = _add_post(conn, alice_id, body="第二条")
    deleted_id = _add_post(conn, alice_id, body="已下架", status="deleted")
    # 直接用库内时间构造顺序，避免同一秒收藏导致排序不确定
    conn.executemany(
        "INSERT INTO favorites (post_id, user_id, created_at) VALUES (?,?,?)",
        [
            (first_id, bob_id, "2026-12-24 09:00:00"),
            (second_id, bob_id, "2026-12-24 10:00:00"),
            (deleted_id, bob_id, "2026-12-24 11:00:00"),
        ],
    )
    conn.commit()

    data = client.get("/api/favorites", headers=BOB).json()["data"]

    assert data["total"] == 2
    assert [item["id"] for item in data["items"]] == [second_id, first_id]
    assert all(item["favorited"] is True for item in data["items"])
    assert data["items"][0]["favorited_at"] == "2026-12-24 10:00:00"
    assert client.get("/api/favorites", headers=ALICE).json()["data"]["total"] == 0


def test_favorites_list_carries_job_fields(client: TestClient, make_user, conn: sqlite3.Connection) -> None:
    """收藏列表与信息流同形状：岗位类收藏能带出 job 字段，供前端跳岗位详情。"""
    alice_id = make_user("alice")
    make_user("bob")
    job_post_id = _add_post(conn, alice_id, kind="job")
    _add_job(conn, job_post_id)

    assert _favorite(client, job_post_id, BOB).status_code == 200

    item = client.get("/api/favorites", headers=BOB).json()["data"]["items"][0]
    assert item["kind"] == "job"
    assert item["job"] == {
        "company": "某电商中台",
        "title": "后端开发",
        "city": "杭州",
        "years": "3-5 年",
        "status": "open",
    }


def test_favorites_list_hides_blocked_author(
    client: TestClient, make_user, conn: sqlite3.Connection
) -> None:
    """拉黑后双向不可见：收藏页与信息流同一口径，不展示被拉黑作者的内容。"""
    alice_id = make_user("alice")
    make_user("bob")
    post_id = _add_post(conn, alice_id)
    assert _favorite(client, post_id, BOB).status_code == 200

    blocked = client.post("/api/blocks", json={"blocked_id": alice_id}, headers=BOB)
    assert blocked.status_code == 200

    assert client.get("/api/favorites", headers=BOB).json()["data"]["total"] == 0


def test_like_and_favorite_independent(client: TestClient, make_user, conn: sqlite3.Connection) -> None:
    """A5：点赞与收藏互不影响，各自计数独立。"""
    alice_id = make_user("alice")
    make_user("bob")
    post_id = _add_post(conn, alice_id)

    like = client.post(f"/api/posts/{post_id}/like", headers=BOB).json()["data"]
    favorite = _favorite(client, post_id).json()["data"]

    assert like == {"post_id": post_id, "liked": True, "likes": 1}
    assert favorite == {"post_id": post_id, "favorited": True, "favorites": 1}
    item = client.get(f"/api/posts/{post_id}", headers=BOB).json()["data"]
    assert (item["liked"], item["likes"], item["favorited"], item["favorites"]) == (True, 1, True, 1)


def test_favorites_removed_on_account_delete(
    client: TestClient, make_user, conn: sqlite3.Connection
) -> None:
    """A6：收藏属个人数据，注销即物理删除。"""
    alice_id = make_user("alice")
    bob_id = make_user("bob")
    post_id = _add_post(conn, alice_id)
    assert _favorite(client, post_id, BOB).status_code == 200

    deleted = client.post("/api/account/delete", headers=BOB)

    assert deleted.status_code == 200
    assert conn.execute("SELECT COUNT(*) FROM favorites WHERE user_id = ?", (bob_id,)).fetchone()[0] == 0
