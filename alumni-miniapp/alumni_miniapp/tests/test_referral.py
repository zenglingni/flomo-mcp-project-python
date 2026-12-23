"""T6 验收：岗位卡片、一次性私信、会话参与方校验。"""
from __future__ import annotations

import sqlite3

from fastapi.testclient import TestClient

OWNER = {"X-Openid": "owner"}
APPLICANT = {"X-Openid": "applicant"}
OTHER = {"X-Openid": "other"}


def _post(client: TestClient, body: str, headers: dict[str, str] = OWNER, **extra) -> dict:
    return client.post("/api/posts", json={"body": body, **extra}, headers=headers)


def _job(client: TestClient, headers: dict[str, str] = OWNER) -> int:
    """发一条已发布的岗位：先垫 3 条内容，第 4 条起直接发布。"""
    for index in range(3):
        _post(client, f"铺垫内容 {index}", headers)
    resp = _post(
        client,
        "我们组在招后端，可内推",
        headers,
        kind="job",
        company="某科技",
        title="后端工程师",
        city="深圳",
        years="3-5 年",
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["status"] == "published"
    return resp.json()["data"]["id"]


def test_job_post_returns_job_fields(client: TestClient, make_user, conn: sqlite3.Connection) -> None:
    make_user("owner")
    job_id = _job(client)

    data = client.get(f"/api/posts/{job_id}", headers=APPLICANT).json()["data"]

    assert data["kind"] == "job"
    assert data["job"] == {
        "company": "某科技",
        "title": "后端工程师",
        "city": "深圳",
        "years": "3-5 年",
        "status": "open",
    }
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1


def test_job_requires_company_title_city(client: TestClient, make_user) -> None:
    make_user("owner")

    resp = _post(client, "招人", kind="job", company="某科技")

    assert resp.status_code == 422
    assert resp.json()["code"] == "invalid_param"


def test_feed_job_filter_returns_only_jobs(client: TestClient, make_user) -> None:
    make_user("owner")
    _post(client, "普通帖")
    job_id = _job(client)

    data = client.get("/api/feed", params={"filter": "job"}, headers=APPLICANT).json()["data"]

    assert [item["id"] for item in data["items"]] == [job_id]
    assert data["items"][0]["job"]["company"] == "某科技"


# --------------------------------------------------------------------------- 一次性私信


def test_start_dm_once_then_429(client: TestClient, make_user) -> None:
    """A6：同一岗位第二次发起私信返回 429。"""
    make_user("owner")
    make_user("applicant")
    job_id = _job(client)

    first = client.post(f"/api/jobs/{job_id}/dm", json={"body": "师兄好，想了解这个岗位"}, headers=APPLICANT)

    assert first.status_code == 200
    assert first.json()["data"]["job_post_id"] == job_id

    second = client.post(f"/api/jobs/{job_id}/dm", json={"body": "再问一次"}, headers=APPLICANT)

    assert second.status_code == 429
    assert second.json()["code"] == "dm_already_sent"


def test_dm_on_normal_post_forbidden(client: TestClient, make_user) -> None:
    """A6：非岗位维度私信返回 403。"""
    make_user("owner")
    make_user("applicant")
    _job(client)
    normal_id = _post(client, "随便聊聊").json()["data"]["id"]

    resp = client.post(f"/api/jobs/{normal_id}/dm", json={"body": "私信你"}, headers=APPLICANT)

    assert resp.status_code == 403
    assert resp.json()["code"] == "dm_not_allowed"


def test_dm_on_missing_post_404(client: TestClient, make_user) -> None:
    make_user("applicant")

    resp = client.post("/api/jobs/99999/dm", json={"body": "在吗"}, headers=APPLICANT)

    assert resp.status_code == 404
    assert resp.json()["code"] == "not_found"


def test_dm_own_job_forbidden(client: TestClient, make_user) -> None:
    make_user("owner")
    job_id = _job(client)

    resp = client.post(f"/api/jobs/{job_id}/dm", json={"body": "自己给自己"}, headers=OWNER)

    assert resp.status_code == 403
    assert resp.json()["code"] == "dm_not_allowed"


def test_dm_requires_verified(client: TestClient, make_user) -> None:
    make_user("owner")
    make_user("pending-user", status="pending")
    job_id = _job(client)

    resp = client.post(
        f"/api/jobs/{job_id}/dm", json={"body": "想申请"}, headers={"X-Openid": "pending-user"}
    )

    assert resp.status_code == 403
    assert resp.json()["code"] == "not_verified"


def test_dm_rejected_content_not_stored(client: TestClient, make_user, conn: sqlite3.Connection) -> None:
    make_user("owner")
    make_user("applicant")
    job_id = _job(client)

    resp = client.post(f"/api/jobs/{job_id}/dm", json={"body": "刷单了解一下"}, headers=APPLICANT)

    assert resp.status_code == 422
    assert resp.json()["code"] == "content_rejected"
    assert conn.execute("SELECT COUNT(*) FROM dm_threads").fetchone()[0] == 0


def test_dm_body_length_limit(client: TestClient, make_user) -> None:
    make_user("owner")
    make_user("applicant")
    job_id = _job(client)

    resp = client.post(f"/api/jobs/{job_id}/dm", json={"body": "字" * 201}, headers=APPLICANT)

    assert resp.status_code == 422


# --------------------------------------------------------------------------- 会话读写


def test_thread_readable_by_both_sides(client: TestClient, make_user) -> None:
    make_user("owner")
    make_user("applicant")
    make_user("other")
    job_id = _job(client)
    thread_id = client.post(
        f"/api/jobs/{job_id}/dm", json={"body": "师兄好"}, headers=APPLICANT
    ).json()["data"]["thread_id"]

    applicant_view = client.get(f"/api/dm/{thread_id}", headers=APPLICANT)
    owner_view = client.get(f"/api/dm/{thread_id}", headers=OWNER)
    other_view = client.get(f"/api/dm/{thread_id}", headers=OTHER)

    assert applicant_view.status_code == 200
    assert applicant_view.json()["data"]["messages"][0]["body"] == "师兄好"
    assert applicant_view.json()["data"]["mine"] is True
    assert owner_view.json()["data"]["mine"] is False
    assert other_view.status_code == 403
    assert other_view.json()["code"] == "dm_forbidden"


def test_reply_appends_for_participants_only(client: TestClient, make_user) -> None:
    make_user("owner")
    make_user("applicant")
    make_user("other")
    job_id = _job(client)
    thread_id = client.post(f"/api/jobs/{job_id}/dm", json={"body": "师兄好"}, headers=APPLICANT).json()["data"][
        "thread_id"
    ]

    ok_reply = client.post(f"/api/dm/{thread_id}/messages", json={"body": "简历发我看看"}, headers=OWNER)
    forbidden = client.post(f"/api/dm/{thread_id}/messages", json={"body": "插话"}, headers=OTHER)

    assert ok_reply.status_code == 200
    assert forbidden.status_code == 403
    assert forbidden.json()["code"] == "dm_forbidden"
    messages = client.get(f"/api/dm/{thread_id}", headers=APPLICANT).json()["data"]["messages"]
    assert [message["body"] for message in messages] == ["师兄好", "简历发我看看"]


def test_reply_rejected_content(client: TestClient, make_user) -> None:
    make_user("owner")
    make_user("applicant")
    job_id = _job(client)
    thread_id = client.post(f"/api/jobs/{job_id}/dm", json={"body": "师兄好"}, headers=APPLICANT).json()["data"][
        "thread_id"
    ]

    resp = client.post(f"/api/dm/{thread_id}/messages", json={"body": "六合彩内部资料"}, headers=OWNER)

    assert resp.status_code == 422
    assert resp.json()["code"] == "content_rejected"


def test_thread_missing_404(client: TestClient, make_user) -> None:
    make_user("owner")

    resp = client.get("/api/dm/99999", headers=OWNER)

    assert resp.status_code == 404
    assert resp.json()["code"] == "not_found"


def test_post_detail_exposes_my_dm_thread_for_button_state(client: TestClient, make_user) -> None:
    """P6 的「申请内推」按钮要在点之前就知道是否已发起过，不能靠 429 告知。"""
    make_user("owner")
    make_user("applicant")
    job_id = _job(client)

    before = client.get(f"/api/posts/{job_id}", headers=APPLICANT).json()["data"]
    thread_id = client.post(f"/api/jobs/{job_id}/dm", json={"body": "师兄好"}, headers=APPLICANT).json()["data"][
        "thread_id"
    ]
    after = client.get(f"/api/posts/{job_id}", headers=APPLICANT).json()["data"]
    owner_view = client.get(f"/api/posts/{job_id}", headers=OWNER).json()["data"]

    assert before["my_dm_thread_id"] is None
    assert after["my_dm_thread_id"] == thread_id
    assert owner_view["my_dm_thread_id"] is None
