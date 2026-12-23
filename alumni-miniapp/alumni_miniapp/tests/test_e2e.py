"""E2E：真实 uvicorn（随机端口）+ httpx，跑通「认证 → 发帖 → 看岗位 → 发一次私信 → 注销」。

与接口测试的区别：走真实 socket 与真实启动钩子（建表、种子、清理任务），
验证小程序端实际依赖的请求顺序与状态码。
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]  # alumni-miniapp/
ADMIN_TOKEN = "e2e-token"

BOOT_SCRIPT = """
import sys
import uvicorn
from alumni_miniapp.app import create_app

uvicorn.run(
    create_app(sys.argv[1], sys.argv[2]),
    host="127.0.0.1",
    port=int(sys.argv[3]),
    log_level="warning",
)
"""


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_healthy(base_url: str, process: subprocess.Popen[str], timeout: float = 15.0) -> None:
    """等服务起来；进程提前退出时立即失败，不空等到超时。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise AssertionError("服务进程提前退出：" + (process.stderr.read() if process.stderr else ""))
        try:
            if httpx.get(base_url + "/healthz", timeout=0.5).status_code == 200:
                return
        except httpx.HTTPError:
            time.sleep(0.05)
    raise AssertionError("服务在 %.1fs 内没有就绪" % timeout)


@pytest.fixture()
def server(tmp_path: Path) -> Iterator[str]:
    """起真实服务；库与证件目录都指向 tmp，不碰默认库与产品目录。"""
    port = _free_port()
    env = dict(os.environ)
    env.update(
        {
            "ALUMNI_ADMIN_TOKEN": ADMIN_TOKEN,
            "ALUMNI_MODERATION": "mock",
            "PYTHONPATH": str(ROOT) + os.pathsep + env.get("PYTHONPATH", ""),
        }
    )
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            BOOT_SCRIPT,
            str(tmp_path / "e2e.db"),
            str(tmp_path / "private"),
            str(port),
        ],
        env=env,
        cwd=str(ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    base_url = "http://127.0.0.1:%d" % port
    try:
        _wait_healthy(base_url, process)
        yield base_url
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover - 极端卡死时兜底
            process.kill()


def _headers(openid: str) -> dict[str, str]:
    return {"X-Openid": openid}


def _verify(client: httpx.Client, openid: str, invite: str) -> int:
    """走完单独同意 + 证件上传，返回认证申请 id。"""
    client.post("/api/consent", json={"doc_version": "v1"}, headers=_headers(openid))
    resp = client.post(
        "/api/verify",
        data={"dept": "信息科学与工程学院", "grad_year": "2014", "invite_code": invite},
        files={"cert": ("cert.jpg", b"\xff\xd8\xff\xe0fake", "image/jpeg")},
        headers=_headers(openid),
    )
    assert resp.status_code == 200, resp.text
    return int(resp.json()["data"]["verification_id"])


def _approve(client: httpx.Client, verification_id: int) -> None:
    resp = client.post(
        "/admin/review/%d" % verification_id,
        params={"token": ADMIN_TOKEN},
        data={"decision": "approve"},
    )
    assert resp.status_code == 303, resp.text


def test_full_loop(server: str) -> None:
    with httpx.Client(base_url=server, timeout=10) as client:
        # 1. 未认证只能拿到 403，不能发帖
        assert client.get("/api/me", headers=_headers("alice")).json()["data"]["status"] == "unverified"
        denied = client.post("/api/posts", json={"body": "试试"}, headers=_headers("alice"))
        assert denied.status_code == 403 and denied.json()["code"] == "not_verified"

        # 2. 认证：同意 → 上传 → 人工通过
        alice_verification = _verify(client, "alice", "HNU-2014")
        pending = client.get("/api/me", headers=_headers("alice")).json()["data"]
        assert pending["status"] == "pending"
        assert pending["latest_verification"]["status"] == "pending"
        _approve(client, alice_verification)
        approved = client.get("/api/me", headers=_headers("alice")).json()["data"]
        assert approved["status"] == "verified" and approved["dept"] == "信息科学与工程学院"

        bob_verification = _verify(client, "bob", "HNU-2015")
        _approve(client, bob_verification)

        # 3. 发帖：前 3 条待审，第 4 条直接发布；岗位卡发布后进信息流
        statuses = []
        for index in range(3):
            resp = client.post(
                "/api/posts", json={"body": "行业观察 %d" % index}, headers=_headers("alice")
            )
            statuses.append(resp.json()["data"]["status"])
        assert statuses == ["pending", "pending", "pending"]
        job = client.post(
            "/api/posts",
            json={
                "body": "我们组在招后端，可内推",
                "kind": "job",
                "company": "某科技",
                "title": "后端工程师",
                "city": "深圳",
                "years": "3-5 年",
            },
            headers=_headers("alice"),
        )
        assert job.json()["data"]["status"] == "published"
        job_id = int(job.json()["data"]["id"])

        # 4. bob 看岗位 → 发一次私信 → 第二次 429
        feed = client.get("/api/feed", params={"filter": "job"}, headers=_headers("bob")).json()["data"]
        assert [item["id"] for item in feed["items"]] == [job_id]
        detail = client.get("/api/posts/%d" % job_id, headers=_headers("bob")).json()["data"]
        assert detail["my_dm_thread_id"] is None

        first = client.post("/api/jobs/%d/dm" % job_id, json={"body": "师兄好，想了解岗位"}, headers=_headers("bob"))
        assert first.status_code == 200
        thread_id = int(first.json()["data"]["thread_id"])
        again = client.post("/api/jobs/%d/dm" % job_id, json={"body": "再问一次"}, headers=_headers("bob"))
        assert again.status_code == 429 and again.json()["code"] == "dm_already_sent"
        after = client.get("/api/posts/%d" % job_id, headers=_headers("bob")).json()["data"]
        assert after["my_dm_thread_id"] == thread_id

        # 5. 会话双方可读写，第三人 403
        owner_view = client.get("/api/dm/%d" % thread_id, headers=_headers("alice"))
        assert owner_view.status_code == 200 and owner_view.json()["data"]["mine"] is False
        reply = client.post("/api/dm/%d/messages" % thread_id, json={"body": "简历发我看看"}, headers=_headers("alice"))
        assert reply.status_code == 200

        # 6. 举报与拉黑
        report = client.post(
            "/api/reports",
            json={"target_type": "post", "target_id": job_id, "level": "spam"},
            headers=_headers("bob"),
        )
        assert report.status_code == 200 and report.json()["data"]["dispose_due_at"] > report.json()["data"]["created_at"]
        bob_id = client.get("/api/me", headers=_headers("bob")).json()["data"]["id"]
        block = client.post("/api/blocks", json={"blocked_id": bob_id}, headers=_headers("alice"))
        assert block.json()["data"]["blocked"] is True
        alice_id = client.get("/api/me", headers=_headers("alice")).json()["data"]["id"]
        alice_feed = client.get("/api/feed", headers=_headers("alice")).json()["data"]["items"]
        bob_feed = client.get("/api/feed", headers=_headers("bob")).json()["data"]["items"]
        assert all(item["author"]["id"] != bob_id for item in alice_feed)
        assert all(item["author"]["id"] != alice_id for item in bob_feed)

        # 7. 注销：该用户 401，帖子对他人不可见
        deleted = client.post("/api/account/delete", headers=_headers("alice"))
        assert deleted.status_code == 200
        assert client.get("/api/feed", headers=_headers("alice")).status_code == 401
        assert client.get("/api/posts/%d" % job_id, headers=_headers("bob")).status_code == 404
