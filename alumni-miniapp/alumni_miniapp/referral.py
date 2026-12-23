"""内推岗位与「岗位维度一次性私信」。

规则
----
- 岗位卡片挂在 ``posts(kind='job')`` 上，扩展信息在 ``jobs``，联系方式不进正文；
- 私信只能在岗位维度发起，同一岗位对同一人只允许一次（``UNIQUE(job_post_id, from_user)`` 兜底）；
- 非岗位来源的私信一律 403；会话仅参与双方可读写。
"""
from __future__ import annotations

import logging
import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, Request

from alumni_miniapp import db, moderation
from alumni_miniapp.auth import require_user, require_verified
from alumni_miniapp.config import now
from alumni_miniapp.schemas import ApiError, DmIn, ok

logger = logging.getLogger("alumni_miniapp.referral")

router = APIRouter(prefix="/api", tags=["referral"])


def attach_job(
    conn: sqlite3.Connection,
    post_id: int,
    *,
    company: str,
    title: str,
    city: str,
    years: str = "",
    owner_type: str = "personal",
    paid: int = 0,
) -> None:
    """写岗位扩展行；由 ``feed.create_post`` 在发岗位时调用。"""
    conn.execute(
        "INSERT INTO jobs (post_id, company, title, city, years, owner_type, paid, status) "
        "VALUES (?,?,?,?,?,?,?,'open')",
        (post_id, company, title, city, years, owner_type, paid),
    )


def _job_post(conn: sqlite3.Connection, job_post_id: int) -> sqlite3.Row:
    """取岗位帖；不存在 404，不是岗位 403（A6：非岗位维度私信必须拒绝）。"""
    row = conn.execute("SELECT id, user_id, kind, status FROM posts WHERE id = ?", (job_post_id,)).fetchone()
    if row is None:
        raise ApiError(404, "not_found", "该岗位不存在或已被删除")
    if row["kind"] != "job":
        raise ApiError(403, "dm_not_allowed", "只有内推岗位支持私信；普通帖子请直接在评论区交流")
    if row["status"] != "published":
        raise ApiError(404, "not_found", "该岗位尚未发布或已下架，暂时无法私信")
    return row


def start_dm(
    conn: sqlite3.Connection,
    user: sqlite3.Row,
    job_post_id: int,
    body: str,
    *,
    ts: str | None = None,
) -> dict[str, Any]:
    """发起一次性私信：唯一约束兜底，第二次直接 429。

    :raises ApiError: 404 岗位不存在/未发布；403 自己的岗位或非岗位维度；429 已发起过；422 机审不过
    """
    job = _job_post(conn, job_post_id)
    if job["user_id"] == user["id"]:
        raise ApiError(403, "dm_not_allowed", "不能给自己发布的岗位发私信")
    moderation.check_text(body, openid=user["openid"])

    stamp = ts or now()
    try:
        cursor = conn.execute(
            "INSERT INTO dm_threads (job_post_id, from_user, to_user, created_at) VALUES (?,?,?,?)",
            (job_post_id, user["id"], job["user_id"], stamp),
        )
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        raise ApiError(
            429,
            "dm_already_sent",
            "你已经就该岗位发起过私信，不能重复发起；可回到原会话继续沟通",
        ) from exc

    thread_id = cursor.lastrowid
    conn.execute(
        "INSERT INTO dm_messages (thread_id, sender_id, body, created_at) VALUES (?,?,?,?)",
        (thread_id, user["id"], body, stamp),
    )
    conn.commit()
    logger.info("发起私信：thread=%s job=%s from=%s", thread_id, job_post_id, user["id"])
    return {"thread_id": thread_id, "job_post_id": job_post_id, "to_user": job["user_id"], "created_at": stamp}


def _thread(conn: sqlite3.Connection, user_id: int, thread_id: int) -> sqlite3.Row:
    """取会话并校验参与方。"""
    row = conn.execute("SELECT * FROM dm_threads WHERE id = ?", (thread_id,)).fetchone()
    if row is None:
        raise ApiError(404, "not_found", "该会话不存在")
    if user_id not in (row["from_user"], row["to_user"]):
        raise ApiError(403, "dm_forbidden", "你不是这条会话的参与方，无权查看或回复")
    return row


def get_thread(conn: sqlite3.Connection, user_id: int, thread_id: int) -> dict[str, Any]:
    """会话内容（仅参与双方）。"""
    thread = _thread(conn, user_id, thread_id)
    messages = conn.execute(
        "SELECT id, sender_id, body, created_at FROM dm_messages WHERE thread_id = ? ORDER BY id ASC",
        (thread_id,),
    ).fetchall()
    return {
        "thread_id": thread["id"],
        "job_post_id": thread["job_post_id"],
        "from_user": thread["from_user"],
        "to_user": thread["to_user"],
        "mine": thread["from_user"] == user_id,
        "messages": [dict(row) for row in messages],
    }


def reply(
    conn: sqlite3.Connection,
    user: sqlite3.Row,
    thread_id: int,
    body: str,
    *,
    ts: str | None = None,
) -> dict[str, Any]:
    """在既有会话里回复（仍受机审约束）。"""
    _thread(conn, user["id"], thread_id)
    moderation.check_text(body, openid=user["openid"])

    stamp = ts or now()
    cursor = conn.execute(
        "INSERT INTO dm_messages (thread_id, sender_id, body, created_at) VALUES (?,?,?,?)",
        (thread_id, user["id"], body, stamp),
    )
    conn.commit()
    return {"id": cursor.lastrowid, "thread_id": thread_id, "created_at": stamp}


@router.post("/jobs/{job_post_id}/dm")
def start_dm_route(
    request: Request,
    job_post_id: int,
    payload: DmIn,
    user: sqlite3.Row = Depends(require_verified),
) -> dict:
    """申请内推：为该岗位开一条一次性私信。"""
    with db.session(request.app) as conn:
        data = start_dm(conn, user, job_post_id, payload.body)
    return ok(data)


@router.get("/dm/{thread_id}")
def thread_route(request: Request, thread_id: int, user: sqlite3.Row = Depends(require_user)) -> dict:
    """会话内容（仅参与双方）。"""
    with db.session(request.app) as conn:
        data = get_thread(conn, user["id"], thread_id)
    return ok(data)


@router.post("/dm/{thread_id}/messages")
def reply_route(
    request: Request,
    thread_id: int,
    payload: DmIn,
    user: sqlite3.Row = Depends(require_verified),
) -> dict:
    """回复会话。"""
    with db.session(request.app) as conn:
        data = reply(conn, user, thread_id, payload.body)
    return ok(data)
