"""T5 验收：机审封装、发帖/评论/点赞、前 3 条先审后发、拉黑过滤。"""
from __future__ import annotations

import sqlite3

import pytest
from alumni_miniapp import moderation
from alumni_miniapp.schemas import ApiError
from fastapi.testclient import TestClient

AUTHOR = {"X-Openid": "author"}
READER = {"X-Openid": "reader"}


def _post(client: TestClient, body: str, headers: dict[str, str] = AUTHOR, **extra) -> dict:
    payload = {"body": body, **extra}
    return client.post("/api/posts", json=payload, headers=headers)


def _published_post(client: TestClient, body: str = "分享一条行业信息", headers: dict[str, str] = AUTHOR) -> int:
    """发满 3 条后再发一条，确保拿到 published 状态。"""
    response = None
    for _ in range(4):
        response = _post(client, body, headers)
    assert response is not None and response.status_code == 200, response.text
    return response.json()["data"]["id"]


# --------------------------------------------------------------------------- 机审


def test_mock_blocks_listed_words() -> None:
    with pytest.raises(ApiError) as excinfo:
        moderation.check_text("招人，先刷单返利")

    assert excinfo.value.status == 422
    assert excinfo.value.code == "content_rejected"


def test_mock_blocks_whitespace_evasion() -> None:
    with pytest.raises(ApiError):
        moderation.check_text("来玩 六 合 彩")


def test_mock_passes_normal_text() -> None:
    moderation.check_text("我们组在招后端，感兴趣可以聊")


def test_hit_categories_dedup() -> None:
    assert moderation.hit_categories("刷单 + 办证") == ["广告与违规代办"]
    assert moderation.hit_categories("正常内容") == []


def test_wechat_provider_fails_closed() -> None:
    """资质没接通时宁可拒绝发布，也不放行未审内容。"""
    with pytest.raises(ApiError) as excinfo:
        moderation.check_text("正常内容", provider="wechat")

    assert excinfo.value.status == 503
    assert excinfo.value.code == "moderation_unavailable"


def test_check_text_default_provider_is_mock(monkeypatch) -> None:
    monkeypatch.delenv("ALUMNI_MODERATION", raising=False)
    moderation.check_text("正常内容")


# --------------------------------------------------------------------------- 发言闸


def test_feed_requires_login(client: TestClient) -> None:
    resp = client.get("/api/feed")

    assert resp.status_code == 401
    assert resp.json()["code"] == "unauthenticated"


def test_unverified_cannot_post(client: TestClient, make_user) -> None:
    """A2：未审核用户发帖一律 403。"""
    make_user("pending-user", status="pending")

    resp = _post(client, "我想发言", {"X-Openid": "pending-user"})

    assert resp.status_code == 403
    assert resp.json()["code"] == "not_verified"


def test_unverified_cannot_comment(client: TestClient, make_user) -> None:
    make_user("author")
    make_user("pending-user", status="pending")
    post_id = _published_post(client)

    resp = client.post(
        f"/api/posts/{post_id}/comments", json={"body": "顶一下"}, headers={"X-Openid": "pending-user"}
    )

    assert resp.status_code == 403
    assert resp.json()["code"] == "not_verified"


# --------------------------------------------------------------------------- 前 3 条先审后发


def test_first_three_pending_then_published(client: TestClient, make_user, conn: sqlite3.Connection) -> None:
    """A5：第 1–3 条 pending，第 4 条 published。"""
    make_user("author")

    statuses = [_post(client, f"第 {index} 条职业分享").json()["data"]["status"] for index in range(1, 5)]

    assert statuses == ["pending", "pending", "pending", "published"]
    assert conn.execute("SELECT status FROM posts ORDER BY id").fetchall()[0][0] == "pending"


def test_comment_counts_as_content_for_review(client: TestClient, make_user) -> None:
    """评论同样计入「前 3 条」，第 4 条内容起直接发布。"""
    make_user("author")
    post_id = _published_post(client)

    first = client.post(f"/api/posts/{post_id}/comments", json={"body": "评论一"}, headers=AUTHOR).json()
    second = client.post(f"/api/posts/{post_id}/comments", json={"body": "评论二"}, headers=AUTHOR).json()

    # 作者已用 4 条帖子，评论已经是第 5、6 条内容，直接发布
    assert first["data"]["status"] == "published"
    assert second["data"]["status"] == "published"


# --------------------------------------------------------------------------- 内容安全落库


def test_rejected_content_not_stored(client: TestClient, make_user, conn: sqlite3.Connection) -> None:
    """A4：命中违规词返回 422，posts 计数不变。"""
    make_user("author")
    before = conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0]

    resp = _post(client, "代办证件，加微信领福利")

    assert resp.status_code == 422
    assert resp.json()["code"] == "content_rejected"
    assert conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0] == before


def test_rejected_comment_not_stored(client: TestClient, make_user, conn: sqlite3.Connection) -> None:
    make_user("author")
    post_id = _published_post(client)
    before = conn.execute("SELECT COUNT(*) FROM comments").fetchone()[0]

    resp = client.post(f"/api/posts/{post_id}/comments", json={"body": "博彩推广"}, headers=AUTHOR)

    assert resp.status_code == 422
    assert conn.execute("SELECT COUNT(*) FROM comments").fetchone()[0] == before


# --------------------------------------------------------------------------- 信息流


def test_feed_only_published_newest_first(client: TestClient, make_user) -> None:
    make_user("author")
    post_id = _published_post(client, "第 4 条已发布")

    items = client.get("/api/feed", headers=READER).json()["data"]["items"]

    assert [item["id"] for item in items] == [post_id]
    assert items[0]["author"]["nickname"] == "校友author"
    assert items[0]["likes"] == 0
    assert items[0]["liked"] is False
    assert items[0]["comments"] == 0


def test_feed_cursor_pagination(client: TestClient, make_user) -> None:
    make_user("author")
    for index in range(25):
        _post(client, f"内容 {index}")

    page1 = client.get("/api/feed", headers=READER).json()["data"]
    page2 = client.get("/api/feed", params={"cursor": page1["next_cursor"]}, headers=READER).json()["data"]

    assert len(page1["items"]) == 20
    assert page1["next_cursor"] == page1["items"][-1]["id"]
    # 25 条里前 3 条待审不可见，剩下 22 条分两页取完
    assert len(page2["items"]) == 2
    assert page2["next_cursor"] is None
    ids = [item["id"] for item in page1["items"] + page2["items"]]
    assert ids == sorted(ids, reverse=True)
    assert len(set(ids)) == 22


def test_feed_hides_blocked_users_both_ways(
    client: TestClient, make_user, conn: sqlite3.Connection
) -> None:
    author_id = make_user("author")
    reader_id = make_user("reader")
    _published_post(client, "作者的历史帖")
    conn.execute(
        "INSERT INTO blocks (user_id, blocked_id, created_at) VALUES (?,?,'2026-12-23 10:00:00')",
        (reader_id, author_id),
    )
    conn.commit()

    assert client.get("/api/feed", headers=READER).json()["data"]["items"] == []

    # 反向：作者拉黑读者，读者同样看不到
    conn.execute("DELETE FROM blocks")
    conn.execute(
        "INSERT INTO blocks (user_id, blocked_id, created_at) VALUES (?,?,'2026-12-23 10:00:00')",
        (author_id, reader_id),
    )
    conn.commit()

    assert client.get("/api/feed", headers=READER).json()["data"]["items"] == []


def test_feed_filter_job_returns_empty_when_no_jobs(client: TestClient, make_user) -> None:
    make_user("author")
    _published_post(client, "纯文字帖")

    data = client.get("/api/feed", params={"filter": "job"}, headers=READER).json()["data"]

    assert data["items"] == []


def test_feed_rejects_unknown_filter(client: TestClient, make_user) -> None:
    make_user("reader")

    resp = client.get("/api/feed", params={"filter": "hot"}, headers=READER)

    assert resp.status_code == 422
    assert resp.json()["code"] == "invalid_param"


# --------------------------------------------------------------------------- 详情 / 评论 / 点赞


def test_post_detail_lists_published_comments(client: TestClient, make_user) -> None:
    make_user("author")
    make_user("reader")
    post_id = _published_post(client)
    client.post(f"/api/posts/{post_id}/comments", json={"body": "这条信息有用"}, headers=AUTHOR)

    data = client.get(f"/api/posts/{post_id}", headers=READER).json()["data"]

    assert data["id"] == post_id
    assert data["comment_list"][0]["body"] == "这条信息有用"
    assert data["comment_list"][0]["nickname"] == "校友author"


def test_post_detail_pending_visible_only_to_owner(client: TestClient, make_user) -> None:
    make_user("author")
    post_id = _post(client, "还在审核的帖").json()["data"]["id"]

    assert client.get(f"/api/posts/{post_id}", headers=READER).status_code == 404
    assert client.get(f"/api/posts/{post_id}", headers=AUTHOR).json()["data"]["status"] == "pending"


def test_post_detail_missing_is_404(client: TestClient, make_user) -> None:
    make_user("reader")

    resp = client.get("/api/posts/99999", headers=READER)

    assert resp.status_code == 404
    assert resp.json()["code"] == "not_found"


def test_comment_on_pending_post_is_404(client: TestClient, make_user) -> None:
    make_user("author")
    pending_id = _post(client, "待审帖").json()["data"]["id"]

    resp = client.post(f"/api/posts/{pending_id}/comments", json={"body": "顶"}, headers=AUTHOR)

    assert resp.status_code == 404


def test_like_toggle(client: TestClient, make_user) -> None:
    make_user("author")
    make_user("reader")
    post_id = _published_post(client)

    first = client.post(f"/api/posts/{post_id}/like", headers=READER).json()["data"]
    second = client.post(f"/api/posts/{post_id}/like", headers=READER).json()["data"]

    assert first == {"post_id": post_id, "liked": True, "likes": 1}
    assert second == {"post_id": post_id, "liked": False, "likes": 0}
    assert client.get("/api/feed", headers=READER).json()["data"]["items"][0]["likes"] == 0


def test_like_missing_post_is_404(client: TestClient, make_user) -> None:
    make_user("reader")

    resp = client.post("/api/posts/99999/like", headers=READER)

    assert resp.status_code == 404
    assert resp.json()["code"] == "not_found"
