"""T11 验收：内容审核后台（前 3 条先审后发缺的处置入口）。"""
from __future__ import annotations

import sqlite3

import pytest
from alumni_miniapp import admin
from alumni_miniapp.schemas import ApiError
from fastapi.testclient import TestClient

TOKEN = "test-admin-token"
AUTHOR = {"X-Openid": "author"}
READER = {"X-Openid": "reader"}


@pytest.fixture(autouse=True)
def admin_token(monkeypatch) -> None:
    """审核页只在显式配置令牌时启用。"""
    monkeypatch.setenv("ALUMNI_ADMIN_TOKEN", TOKEN)


def _pending_posts(client: TestClient, count: int = 3) -> list[int]:
    """新用户的前 3 条内容全部进待审队列。"""
    ids = []
    for index in range(count):
        resp = client.post("/api/posts", json={"body": f"待审内容 {index}"}, headers=AUTHOR)
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["status"] == "pending"
        ids.append(int(resp.json()["data"]["id"]))
    return ids


def test_posts_page_lists_pending_content(client: TestClient, make_user) -> None:
    make_user("author")
    _pending_posts(client)

    resp = client.get("/admin/posts", params={"token": TOKEN})

    assert resp.status_code == 200
    assert "待审内容 0" in resp.text and "待审内容 2" in resp.text
    assert "通过并发布" in resp.text


def test_posts_page_requires_token(client: TestClient) -> None:
    for params in ({}, {"token": "wrong"}):
        resp = client.get("/admin/posts", params=params)
        assert resp.status_code == 403
        assert resp.json()["code"] == "admin_forbidden"


def test_approve_publishes_post_into_feed(client: TestClient, make_user) -> None:
    make_user("author")
    make_user("reader")
    post_ids = _pending_posts(client)

    resp = client.post(
        f"/admin/posts/post/{post_ids[0]}",
        params={"token": TOKEN},
        data={"decision": "approve"},
        follow_redirects=False,
    )

    assert resp.status_code == 303
    feed = client.get("/api/feed", headers=READER).json()["data"]["items"]
    assert [item["id"] for item in feed] == [post_ids[0]]


def test_reject_keeps_post_out_of_feed(client: TestClient, make_user, conn: sqlite3.Connection) -> None:
    make_user("author")
    make_user("reader")
    post_ids = _pending_posts(client)

    resp = client.post(
        f"/admin/posts/post/{post_ids[0]}",
        params={"token": TOKEN},
        data={"decision": "reject", "reason": "与校友职业无关"},
        follow_redirects=False,
    )

    assert resp.status_code == 303
    assert conn.execute("SELECT status FROM posts WHERE id = ?", (post_ids[0],)).fetchone()["status"] == "rejected"
    assert client.get("/api/feed", headers=READER).json()["data"]["items"] == []


def test_approve_comment_makes_it_visible(client: TestClient, make_user) -> None:
    make_user("author")
    make_user("reader")
    post_id = _pending_posts(client)[0]
    client.post(f"/admin/posts/post/{post_id}", params={"token": TOKEN}, data={"decision": "approve"})
    comment = client.post(
        f"/api/posts/{post_id}/comments", json={"body": "补充一句"}, headers=READER
    ).json()["data"]
    assert comment["status"] == "pending"

    assert client.get(f"/api/posts/{post_id}", headers=AUTHOR).json()["data"]["comment_list"] == []
    resp = client.post(
        f"/admin/posts/comment/{comment['id']}",
        params={"token": TOKEN},
        data={"decision": "approve"},
        follow_redirects=False,
    )

    assert resp.status_code == 303
    detail = client.get(f"/api/posts/{post_id}", headers=AUTHOR).json()["data"]
    assert [one["body"] for one in detail["comment_list"]] == ["补充一句"]


def test_reject_comment(client: TestClient, make_user, conn: sqlite3.Connection) -> None:
    make_user("author")
    make_user("reader")
    post_id = _pending_posts(client)[0]
    client.post(f"/admin/posts/post/{post_id}", params={"token": TOKEN}, data={"decision": "approve"})
    comment = client.post(
        f"/api/posts/{post_id}/comments", json={"body": "灌水"}, headers=READER
    ).json()["data"]

    client.post(f"/admin/posts/comment/{comment['id']}", params={"token": TOKEN}, data={"decision": "reject"})

    assert conn.execute("SELECT status FROM comments WHERE id = ?", (comment["id"],)).fetchone()["status"] == "rejected"
    assert client.get(f"/api/posts/{post_id}", headers=AUTHOR).json()["data"]["comment_list"] == []


def test_double_review_409(client: TestClient, make_user) -> None:
    make_user("author")
    post_id = _pending_posts(client, 1)[0]
    url = f"/admin/posts/post/{post_id}"
    client.post(url, params={"token": TOKEN}, data={"decision": "approve"})

    resp = client.post(url, params={"token": TOKEN}, data={"decision": "approve"})

    assert resp.status_code == 409
    assert resp.json()["code"] == "already_reviewed"


def test_missing_content_404(client: TestClient) -> None:
    resp = client.post("/admin/posts/post/99999", params={"token": TOKEN}, data={"decision": "approve"})

    assert resp.status_code == 404


def test_bad_kind_and_decision(conn: sqlite3.Connection) -> None:
    with pytest.raises(ApiError) as bad_kind:
        admin.review_content(conn, "job", 1, "approve")
    assert bad_kind.value.status == 422 and bad_kind.value.code == "bad_kind"

    conn.execute(
        "INSERT INTO posts (user_id, kind, body, status, created_at) VALUES (1,'post','待审','pending','2026-12-23 10:00:00')"
    )
    conn.commit()
    content_id = conn.execute("SELECT id FROM posts").fetchone()["id"]
    with pytest.raises(ApiError) as bad_decision:
        admin.review_content(conn, "post", content_id, "explode")
    assert bad_decision.value.status == 422


def test_list_pending_content_orders_by_id(client: TestClient, make_user, conn: sqlite3.Connection) -> None:
    make_user("author")
    post_ids = _pending_posts(client)

    pending = admin.list_pending_content(conn)

    assert [item["id"] for item in pending["posts"]] == post_ids
    assert pending["comments"] == []
