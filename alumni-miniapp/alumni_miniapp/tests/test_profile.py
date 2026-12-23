"""T12 验收：头像上传、昵称修改，以及老库补列迁移。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from alumni_miniapp import db
from fastapi.testclient import TestClient

ALICE = {"X-Openid": "alice"}
BOB = {"X-Openid": "bob"}
JPEG = b"\xff\xd8\xff\xe0fake-avatar"


# --------------------------------------------------------------------------- 昵称


def test_update_nickname(client: TestClient, make_user, conn: sqlite3.Connection) -> None:
    alice_id = make_user("alice")

    resp = client.post("/api/me/profile", json={"nickname": "夜航船"}, headers=ALICE)

    assert resp.status_code == 200
    assert resp.json()["data"]["nickname"] == "夜航船"
    assert conn.execute("SELECT nickname FROM users WHERE id = ?", (alice_id,)).fetchone()["nickname"] == "夜航船"
    assert client.get("/api/me", headers=ALICE).json()["data"]["nickname"] == "夜航船"


def test_nickname_shows_in_feed(client: TestClient, make_user) -> None:
    make_user("alice")
    for index in range(4):
        client.post("/api/posts", json={"body": f"内容 {index}"}, headers=ALICE)
    client.post("/api/me/profile", json={"nickname": "夜航船"}, headers=ALICE)

    items = client.get("/api/feed", headers=ALICE).json()["data"]["items"]

    assert items[0]["author"]["nickname"] == "夜航船"


def test_nickname_duplicate_409(client: TestClient, make_user) -> None:
    make_user("alice", nickname="夜航船")
    make_user("bob")

    resp = client.post("/api/me/profile", json={"nickname": "夜航船"}, headers=BOB)

    assert resp.status_code == 409
    assert resp.json()["code"] == "nickname_taken"


def test_nickname_same_as_self_allowed(client: TestClient, make_user) -> None:
    make_user("alice", nickname="夜航船")

    resp = client.post("/api/me/profile", json={"nickname": "夜航船"}, headers=ALICE)

    assert resp.status_code == 200


def test_nickname_rejected_words(client: TestClient, make_user) -> None:
    make_user("alice")

    resp = client.post("/api/me/profile", json={"nickname": "刷单王"}, headers=ALICE)

    assert resp.status_code == 422
    assert resp.json()["code"] == "content_rejected"


def test_nickname_length_limits(client: TestClient, make_user) -> None:
    make_user("alice")

    empty = client.post("/api/me/profile", json={"nickname": "   "}, headers=ALICE)
    too_long = client.post("/api/me/profile", json={"nickname": "字" * 21}, headers=ALICE)

    assert empty.status_code == 422
    assert too_long.status_code == 422
    assert too_long.json()["code"] == "invalid_param"


def test_nickname_requires_login(client: TestClient) -> None:
    resp = client.post("/api/me/profile", json={"nickname": "夜航船"})

    assert resp.status_code == 401


# --------------------------------------------------------------------------- 头像


def test_upload_avatar_and_serve_it(client: TestClient, make_user, conn: sqlite3.Connection) -> None:
    alice_id = make_user("alice")

    resp = client.post(
        "/api/me/avatar",
        files={"avatar": ("me.jpg", JPEG, "image/jpeg")},
        headers=ALICE,
    )

    assert resp.status_code == 200
    url = resp.json()["data"]["avatar"]
    assert url.startswith("/media/") and url.endswith(".jpg")
    name = url[len("/media/"):]
    assert conn.execute("SELECT avatar FROM users WHERE id = ?", (alice_id,)).fetchone()["avatar"] == name
    served = client.get(url)
    assert served.status_code == 200 and served.content == JPEG
    assert client.get("/api/me", headers=ALICE).json()["data"]["avatar"] == url


def test_upload_avatar_replaces_old_file(
    client: TestClient, make_user, conn: sqlite3.Connection, media_dir: Path
) -> None:
    make_user("alice")
    first = client.post("/api/me/avatar", files={"avatar": ("a.jpg", JPEG, "image/jpeg")}, headers=ALICE).json()["data"]
    first_name = first["avatar"][len("/media/"):]
    assert (media_dir / first_name).exists()

    second = client.post("/api/me/avatar", files={"avatar": ("b.png", JPEG + b"2", "image/png")}, headers=ALICE).json()["data"]
    second_name = second["avatar"][len("/media/"):]

    assert second_name != first_name
    assert not (media_dir / first_name).exists()
    assert (media_dir / second_name).exists()
    assert conn.execute("SELECT avatar FROM users").fetchone()["avatar"] == second_name


def test_avatar_rejects_bad_suffix(client: TestClient, make_user) -> None:
    make_user("alice")

    resp = client.post("/api/me/avatar", files={"avatar": ("me.gif", JPEG, "image/gif")}, headers=ALICE)

    assert resp.status_code == 422
    assert resp.json()["code"] == "bad_avatar"


def test_avatar_rejects_oversize(client: TestClient, make_user) -> None:
    make_user("alice")

    resp = client.post(
        "/api/me/avatar",
        files={"avatar": ("big.jpg", b"0" * (5 * 1024 * 1024 + 1), "image/jpeg")},
        headers=ALICE,
    )

    assert resp.status_code == 422
    assert resp.json()["code"] == "bad_avatar"


def test_avatar_requires_login(client: TestClient) -> None:
    resp = client.post("/api/me/avatar", files={"avatar": ("me.jpg", JPEG, "image/jpeg")})

    assert resp.status_code == 401


def test_feed_carries_author_avatar(client: TestClient, make_user) -> None:
    make_user("alice")
    for index in range(4):
        client.post("/api/posts", json={"body": f"内容 {index}"}, headers=ALICE)
    url = client.post("/api/me/avatar", files={"avatar": ("a.jpg", JPEG, "image/jpeg")}, headers=ALICE).json()["data"]["avatar"]

    items = client.get("/api/feed", headers=ALICE).json()["data"]["items"]

    assert items[0]["author"]["avatar"] == url


def test_delete_account_removes_avatar(
    client: TestClient, make_user, conn: sqlite3.Connection, media_dir: Path
) -> None:
    """头像属个人数据，注销后文件与字段都要清掉。"""
    make_user("alice")
    url = client.post("/api/me/avatar", files={"avatar": ("a.jpg", JPEG, "image/jpeg")}, headers=ALICE).json()["data"]["avatar"]
    name = url[len("/media/"):]
    assert (media_dir / name).exists()

    client.post("/api/account/delete", headers=ALICE)

    assert not (media_dir / name).exists()
    row = conn.execute("SELECT avatar, status FROM users WHERE openid = 'alice'").fetchone()
    assert row["avatar"] is None
    assert row["status"] == "deleted"


# --------------------------------------------------------------------------- 老库迁移


def test_migrate_adds_avatar_column(tmp_path: Path) -> None:
    """已有库（没有 avatar 列）升级后自动补列，不要求删库重建。"""
    conn = db.connect(tmp_path / "old.db")
    conn.execute(
        "CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, openid TEXT NOT NULL UNIQUE, "
        "nickname TEXT NOT NULL, school TEXT NOT NULL, dept TEXT, grad_year INTEGER, "
        "status TEXT NOT NULL, created_at TEXT NOT NULL, deleted_at TEXT)"
    )
    conn.commit()

    db.ensure_schema(conn)

    columns = {row[1] for row in conn.execute("PRAGMA table_info(users)")}
    assert "avatar" in columns
    conn.close()
