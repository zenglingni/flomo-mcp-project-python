"""举报、拉黑与处置。

规则
----
- 举报分级 ``spam|abuse|privacy`` 必填，落库即写入 ``dispose_due_at = created_at + 24h``；
- 同一人对同一目标只能举报一次（``UNIQUE(target_type, target_id, reporter_id)`` 兜底 409）；
- 拉黑双向不可见，由信息流 SQL 统一过滤；``POST /api/blocks`` 一次调用即拉黑或解除；
- 处置动作 ``warn|remove|ban``：警告不改内容、下架改帖子/评论状态、封禁按注销处理。
"""
from __future__ import annotations

import logging
import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, Request

from alumni_miniapp import db
from alumni_miniapp.auth import require_user
from alumni_miniapp.config import POST_RETENTION_DAYS, REPORT_DISPOSE_HOURS, now, ts_after
from alumni_miniapp.schemas import ApiError, BlockIn, ReportIn, ok

logger = logging.getLogger("alumni_miniapp.report")

router = APIRouter(prefix="/api", tags=["report"])

# 被举报目标对应的表与"下架"写法：评论没有保留期字段，帖子要写 purge_after 供 6 个月后物理清理
_TARGETS = {
    "post": "posts",
    "comment": "comments",
    "user": "users",
}


def _assert_target(conn: sqlite3.Connection, target_type: str, target_id: int) -> None:
    """确认被举报对象存在。

    :raises ApiError: 404 ``not_found``
    """
    table = _TARGETS.get(target_type)
    row = conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (target_id,)).fetchone() if table else None
    if row is None:
        raise ApiError(404, "not_found", "被举报的内容不存在或已被删除，无需再举报")


def create_report(
    conn: sqlite3.Connection,
    reporter: sqlite3.Row,
    *,
    target_type: str,
    target_id: int,
    level: str,
    note: str = "",
    ts: str | None = None,
) -> dict[str, Any]:
    """落一条举报，并写入 24 小时处置时限。

    :raises ApiError: 404 目标不存在；409 ``report_duplicate`` 重复举报
    """
    _assert_target(conn, target_type, target_id)
    stamp = ts or now()
    due_at = ts_after(stamp, hours=REPORT_DISPOSE_HOURS)
    try:
        cursor = conn.execute(
            "INSERT INTO reports (target_type, target_id, reporter_id, level, note, status, dispose_due_at, created_at) "
            "VALUES (?,?,?,?,?,'open',?,?)",
            (target_type, target_id, reporter["id"], level, note, due_at, stamp),
        )
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        raise ApiError(409, "report_duplicate", "你已经举报过这条内容，我们会在 24 小时内处理，无需重复提交") from exc
    conn.commit()
    logger.info("举报：report=%s target=%s/%s level=%s due=%s", cursor.lastrowid, target_type, target_id, level, due_at)
    return {
        "id": cursor.lastrowid,
        "target_type": target_type,
        "target_id": target_id,
        "level": level,
        "status": "open",
        "dispose_due_at": due_at,
        "created_at": stamp,
    }


def toggle_block(conn: sqlite3.Connection, user_id: int, blocked_id: int, *, ts: str | None = None) -> dict[str, Any]:
    """拉黑 / 解除拉黑：重复调用即反选，双向不可见由信息流统一生效。

    :raises ApiError: 404 被拉黑用户不存在；422 ``bad_target`` 拉黑自己
    """
    if user_id == blocked_id:
        raise ApiError(422, "bad_target", "不能拉黑自己，请选择其他用户")
    exists = conn.execute("SELECT 1 FROM users WHERE id = ? AND status != 'deleted'", (blocked_id,)).fetchone()
    if exists is None:
        raise ApiError(404, "not_found", "该用户不存在或已注销，无法拉黑")

    if conn.execute("SELECT 1 FROM blocks WHERE user_id = ? AND blocked_id = ?", (user_id, blocked_id)).fetchone():
        conn.execute("DELETE FROM blocks WHERE user_id = ? AND blocked_id = ?", (user_id, blocked_id))
        blocked = False
    else:
        conn.execute(
            "INSERT INTO blocks (user_id, blocked_id, created_at) VALUES (?,?,?)",
            (user_id, blocked_id, ts or now()),
        )
        blocked = True
    conn.commit()
    logger.info("拉黑变更：user=%s blocked=%s now_blocked=%s", user_id, blocked_id, blocked)
    return {"blocked_id": blocked_id, "blocked": blocked}


def list_open_reports(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """待处置举报，最早到期的排最前（供管理端/运维查询）。"""
    rows = conn.execute(
        "SELECT id, target_type, target_id, reporter_id, level, note, dispose_due_at, created_at "
        "FROM reports WHERE status = 'open' ORDER BY dispose_due_at ASC, id ASC"
    ).fetchall()
    return [dict(row) for row in rows]


def _remove_target(conn: sqlite3.Connection, report: sqlite3.Row, stamp: str) -> None:
    """下架被举报内容：帖子写 6 个月保留期，评论直接转 deleted。"""
    if report["target_type"] == "post":
        conn.execute(
            "UPDATE posts SET status = 'deleted', deleted_at = ?, purge_after = ? WHERE id = ?",
            (stamp, ts_after(stamp, days=POST_RETENTION_DAYS), report["target_id"]),
        )
    elif report["target_type"] == "comment":
        conn.execute("UPDATE comments SET status = 'deleted' WHERE id = ?", (report["target_id"],))
    else:  # 用户维度下架等同封禁，交给 ban 分支的同一写法
        conn.execute(
            "UPDATE users SET status = 'deleted', deleted_at = ? WHERE id = ?",
            (stamp, report["target_id"]),
        )


def dispose(
    conn: sqlite3.Connection,
    report_id: int,
    action: str,
    *,
    reviewer: str = "admin",
    ts: str | None = None,
) -> dict[str, Any]:
    """处置举报：``warn`` 仅记录、``remove`` 下架内容、``ban`` 封禁作者。

    :raises ApiError: 404 举报不存在；409 已处置；422 动作非法
    """
    report = conn.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
    if report is None:
        raise ApiError(404, "not_found", "该举报不存在，请刷新列表")
    if report["status"] != "open":
        raise ApiError(409, "already_disposed", "该举报已处置过，无需重复操作")

    stamp = ts or now()
    if action == "warn":
        pass
    elif action == "remove":
        _remove_target(conn, report, stamp)
    elif action == "ban":
        if report["target_type"] == "user":
            target_id = report["target_id"]
        else:
            target_id = _author_of(conn, report["target_type"], report["target_id"])
        conn.execute(
            "UPDATE users SET status = 'deleted', deleted_at = ? WHERE id = ?", (stamp, target_id)
        )
    else:
        raise ApiError(422, "bad_action", "action 只接受 warn / remove / ban，请检查提交内容")

    conn.execute(
        "UPDATE reports SET status = 'disposed', action = ?, disposed_at = ? WHERE id = ?",
        (action, stamp, report_id),
    )
    conn.commit()
    logger.info("举报处置：report=%s action=%s reviewer=%s at=%s", report_id, action, reviewer, stamp)
    return {"id": report_id, "status": "disposed", "action": action, "disposed_at": stamp}


def _author_of(conn: sqlite3.Connection, target_type: str, target_id: int) -> int:
    """取内容作者；目标已被物理删除时按 0 处理（不会命中任何用户）。"""
    table = _TARGETS[target_type]
    row = conn.execute(f"SELECT user_id FROM {table} WHERE id = ?", (target_id,)).fetchone()
    return int(row["user_id"]) if row else 0


# --------------------------------------------------------------------------- 路由


@router.post("/reports")
def report_route(payload: ReportIn, request: Request, user: sqlite3.Row = Depends(require_user)) -> dict:
    """举报内容或用户（分级必填）。"""
    with db.session(request.app) as conn:
        data = create_report(
            conn,
            user,
            target_type=payload.target_type,
            target_id=payload.target_id,
            level=payload.level,
            note=payload.note,
        )
    return ok(data)


@router.post("/blocks")
def block_route(payload: BlockIn, request: Request, user: sqlite3.Row = Depends(require_user)) -> dict:
    """拉黑 / 解除拉黑（重复调用即反选）。"""
    with db.session(request.app) as conn:
        data = toggle_block(conn, user["id"], payload.blocked_id)
    return ok(data)
