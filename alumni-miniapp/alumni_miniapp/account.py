"""账号注销与数据删除。

处置口径
--------
- 帖子/评论转逻辑删除（保留 6 个月供举报追溯，之后由 ``tasks.purge_deleted_posts`` 物理清理）；
- 点赞、拉黑、私信（会话 + 消息）属于个人数据，注销即物理删除；
- 证件原图立即删文件并置空路径，``verifications`` 认证结论行保留（与 24h 清理口径一致）；
- ``consents`` 单独同意留痕**不删**，作为合规证据；
- 用户行保留 ``openid`` 且 ``status='deleted'``，用于阻止同一账号复活（再次访问统一 401）。
"""
from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Request

from alumni_miniapp import db, storage
from alumni_miniapp.auth import require_user
from alumni_miniapp.config import POST_RETENTION_DAYS, now, ts_after
from alumni_miniapp.schemas import ok

logger = logging.getLogger("alumni_miniapp.account")

router = APIRouter(prefix="/api", tags=["account"])


def delete_account(
    conn: sqlite3.Connection,
    user: sqlite3.Row,
    *,
    private_dir: str | Path | None = None,
    media_dir: str | Path | None = None,
    ts: str | None = None,
) -> dict[str, Any]:
    """注销账号：清空身份字段、删除个人数据、帖子转逻辑删除。

    :return: ``{"status": "deleted", "deleted_at": 时间, "posts": 下架帖数}``
    """
    stamp = ts or now()
    user_id = user["id"]
    purge_after = ts_after(stamp, days=POST_RETENTION_DAYS)

    posts = conn.execute(
        "UPDATE posts SET status = 'deleted', deleted_at = ?, purge_after = ? "
        "WHERE user_id = ? AND status != 'deleted'",
        (stamp, purge_after, user_id),
    ).rowcount
    conn.execute(
        "UPDATE comments SET status = 'deleted' WHERE user_id = ? AND status != 'deleted'", (user_id,)
    )
    conn.execute("DELETE FROM likes WHERE user_id = ?", (user_id,))
    # 收藏与点赞同属个人数据：注销即物理删除，不留个人行为痕迹
    conn.execute("DELETE FROM favorites WHERE user_id = ?", (user_id,))
    conn.execute("DELETE FROM blocks WHERE user_id = ? OR blocked_id = ?", (user_id, user_id))
    # 私信属个人数据：先删该用户参与会话里的全部消息，再删会话本身
    conn.execute(
        "DELETE FROM dm_messages WHERE thread_id IN "
        "(SELECT id FROM dm_threads WHERE from_user = ? OR to_user = ?)",
        (user_id, user_id),
    )
    conn.execute("DELETE FROM dm_threads WHERE from_user = ? OR to_user = ?", (user_id, user_id))

    certs = conn.execute(
        "SELECT id, cert_path FROM verifications WHERE user_id = ? AND cert_path IS NOT NULL", (user_id,)
    ).fetchall()
    for row in certs:
        try:
            storage.delete_cert(row["cert_path"], private_dir)
        except storage.CertRejected as exc:  # 路径异常也要把库里的路径清掉，不能让注销留半截
            logger.warning("注销删证件失败：verification=%s reason=%s", row["id"], exc)
    if certs:
        conn.execute(
            "UPDATE verifications SET cert_path = NULL, cert_deleted_at = ? "
            "WHERE user_id = ? AND cert_path IS NOT NULL",
            (stamp, user_id),
        )

    # 头像也是个人数据：删文件并把库字段置空（证件走 private 目录，头像走公开 media 目录）
    avatar = user["avatar"]
    if avatar:
        try:
            storage.delete_cert(avatar, media_dir)
        except storage.CertRejected as exc:
            logger.warning("注销删头像失败：user=%s reason=%s", user_id, exc)

    conn.execute(
        "UPDATE users SET status = 'deleted', deleted_at = ?, nickname = '', dept = NULL, grad_year = NULL, "
        "avatar = NULL WHERE id = ?",
        (stamp, user_id),
    )
    conn.commit()
    logger.info("账号注销：user=%s at=%s posts=%s certs=%s", user_id, stamp, posts, len(certs))
    return {"status": "deleted", "deleted_at": stamp, "posts": int(posts)}


@router.post("/account/delete")
def delete_route(request: Request, user: sqlite3.Row = Depends(require_user)) -> dict:
    """注销当前账号并删除个人数据（幂等失败：再次调用返回 401）。"""
    with db.session(request.app) as conn:
        data = delete_account(
            conn,
            user,
            private_dir=request.app.state.private_dir,
            media_dir=request.app.state.media_dir,
        )
    return ok(data)
