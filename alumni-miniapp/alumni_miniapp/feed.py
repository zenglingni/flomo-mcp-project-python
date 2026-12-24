"""同校信息流：发帖、评论、点赞、时间序列表（含拉黑双向过滤）。

规则
----
- 发言一律要求 ``status='verified'``；
- 发帖/评论先过机审，命中即 422 且不写库；
- 新用户前 3 条内容先审后发（pending），第 4 条起直接 published；
- 列表一次性过滤 ``status != 'published'`` 与 ``blocks`` 双向关系。
"""
from __future__ import annotations

import logging
import sqlite3
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request

from alumni_miniapp import db, moderation
from alumni_miniapp.auth import require_user, require_verified
from alumni_miniapp.config import FIRST_POSTS_NEED_REVIEW, now
from alumni_miniapp.schemas import ApiError, CommentIn, PostIn, ok

logger = logging.getLogger("alumni_miniapp.feed")

router = APIRouter(prefix="/api", tags=["feed"])

FEED_LIMIT = 20
CURSOR_MAX = 2**62  # 首屏游标：大于任何自增 id

_FEED_SELECT = """
SELECT p.id, p.user_id, p.kind, p.body, p.status, p.created_at,
       u.nickname, u.avatar, u.dept, u.grad_year, u.school,
       j.company, j.title, j.city, j.years, j.status AS job_status,
       (SELECT COUNT(*) FROM likes l WHERE l.post_id = p.id) AS like_count,
       (SELECT COUNT(*) FROM likes l WHERE l.post_id = p.id AND l.user_id = ?) AS liked_by_me,
       (SELECT COUNT(*) FROM favorites f WHERE f.post_id = p.id) AS favorite_count,
       (SELECT COUNT(*) FROM favorites f WHERE f.post_id = p.id AND f.user_id = ?) AS favorited_by_me,
       (SELECT COUNT(*) FROM comments c WHERE c.post_id = p.id AND c.status = 'published') AS comment_count
FROM posts p
JOIN users u ON u.id = p.user_id
LEFT JOIN jobs j ON j.post_id = p.id
WHERE
"""

# 拉黑双向不可见：我给对方拉黑、或对方把我拉黑，都不出现在流里
_BLOCK_FILTER = """
NOT EXISTS (
  SELECT 1 FROM blocks b
  WHERE (b.user_id = ? AND b.blocked_id = p.user_id)
     OR (b.user_id = p.user_id AND b.blocked_id = ?)
)
"""


def _query(
    conn: sqlite3.Connection,
    viewer_id: int,
    condition: str,
    params: tuple[Any, ...],
    limit: int,
) -> list[sqlite3.Row]:
    """执行信息流查询。

    ``_FEED_SELECT`` 里有两个占位符（``liked_by_me`` / ``favorited_by_me``）都要传查看者 id，
    因此这里固定在前两位各传一次 viewer_id，调用方无需感知占位符顺序。
    """
    sql = f"{_FEED_SELECT} {condition} ORDER BY p.id DESC LIMIT ?"
    return conn.execute(sql, (viewer_id, viewer_id, *params, limit)).fetchall()


def content_count(conn: sqlite3.Connection, user_id: int) -> int:
    """该用户已产生的有效内容条数（帖子 + 评论，逻辑删除不计）。"""
    posts = conn.execute(
        "SELECT COUNT(*) FROM posts WHERE user_id = ? AND status != 'deleted'", (user_id,)
    ).fetchone()[0]
    comments = conn.execute(
        "SELECT COUNT(*) FROM comments WHERE user_id = ? AND status != 'deleted'", (user_id,)
    ).fetchone()[0]
    return int(posts) + int(comments)


def decide_status(conn: sqlite3.Connection, user_id: int) -> str:
    """新用户前 3 条进人工待审，之后直接发布。"""
    return "pending" if content_count(conn, user_id) < FIRST_POSTS_NEED_REVIEW else "published"


def _post_item(row: sqlite3.Row, viewer_id: int) -> dict[str, Any]:
    """把查询行转成前端用的帖子结构（作者只暴露昵称与认证结论）。"""
    item: dict[str, Any] = {
        "id": row["id"],
        "kind": row["kind"],
        "body": row["body"],
        "status": row["status"],
        "created_at": row["created_at"],
        "author": {
            "id": row["user_id"],
            "nickname": row["nickname"],
            "avatar": f"/media/{quote(row['avatar'])}" if row["avatar"] else None,
            "school": row["school"],
            "dept": row["dept"],
            "grad_year": row["grad_year"],
        },
        "likes": row["like_count"],
        "liked": bool(row["liked_by_me"]),
        # 收藏与点赞相互独立：favorites 是收藏总数，favorited 是「我是否已收藏」
        "favorites": row["favorite_count"],
        "favorited": bool(row["favorited_by_me"]),
        "comments": row["comment_count"],
        "mine": row["user_id"] == viewer_id,
        "job": None,
        # 岗位详情用：查看者是否已就该岗位发起过私信（决定「申请内推」按钮是否禁用）
        "my_dm_thread_id": None,
    }
    if row["kind"] == "job":
        item["job"] = {
            "company": row["company"],
            "title": row["title"],
            "city": row["city"],
            "years": row["years"],
            "status": row["job_status"],
        }
    return item


def create_post(
    conn: sqlite3.Connection,
    user: sqlite3.Row,
    *,
    body: str,
    kind: str = "post",
    job: dict[str, Any] | None = None,
    ts: str | None = None,
) -> dict[str, Any]:
    """发帖 / 发岗位：机审 → 判状态 → 落库（岗位额外写 jobs 行）。

    :raises ApiError: 422 ``content_rejected`` 机审不过
    """
    moderation.check_text(body, openid=user["openid"])
    stamp = ts or now()
    status = decide_status(conn, user["id"])
    cursor = conn.execute(
        "INSERT INTO posts (user_id, kind, body, status, created_at) VALUES (?,?,?,?,?)",
        (user["id"], kind, body, status, stamp),
    )
    post_id = cursor.lastrowid
    if job is not None:
        # 岗位扩展信息归 referral 管：只在发岗位时委托写入，避免两张表各写一半
        from alumni_miniapp.referral import attach_job

        attach_job(conn, post_id, **job)
    conn.commit()
    logger.info("发帖：post=%s user=%s kind=%s status=%s", post_id, user["id"], kind, status)
    return {"id": post_id, "kind": kind, "status": status, "created_at": stamp}


def add_comment(
    conn: sqlite3.Connection,
    user: sqlite3.Row,
    post_id: int,
    body: str,
    *,
    ts: str | None = None,
) -> dict[str, Any]:
    """评论：同样过机审与「前 3 条先审后发」。"""
    post = conn.execute("SELECT id, status FROM posts WHERE id = ?", (post_id,)).fetchone()
    if post is None or post["status"] != "published":
        raise ApiError(404, "not_found", "该帖子不存在或已下架，无法评论")

    moderation.check_text(body, openid=user["openid"])
    stamp = ts or now()
    status = decide_status(conn, user["id"])
    cursor = conn.execute(
        "INSERT INTO comments (post_id, user_id, body, status, created_at) VALUES (?,?,?,?,?)",
        (post_id, user["id"], body, status, stamp),
    )
    conn.commit()
    logger.info("评论：comment=%s post=%s user=%s status=%s", cursor.lastrowid, post_id, user["id"], status)
    return {"id": cursor.lastrowid, "post_id": post_id, "status": status, "created_at": stamp}


def toggle_like(conn: sqlite3.Connection, user_id: int, post_id: int) -> dict[str, Any]:
    """点赞 / 取消点赞；重复点击即反选。"""
    post = conn.execute("SELECT id FROM posts WHERE id = ? AND status = 'published'", (post_id,)).fetchone()
    if post is None:
        raise ApiError(404, "not_found", "该帖子不存在或已下架")

    existing = conn.execute(
        "SELECT 1 FROM likes WHERE post_id = ? AND user_id = ?", (post_id, user_id)
    ).fetchone()
    if existing:
        conn.execute("DELETE FROM likes WHERE post_id = ? AND user_id = ?", (post_id, user_id))
        liked = False
    else:
        conn.execute("INSERT INTO likes (post_id, user_id) VALUES (?,?)", (post_id, user_id))
        liked = True
    conn.commit()
    total = conn.execute("SELECT COUNT(*) FROM likes WHERE post_id = ?", (post_id,)).fetchone()[0]
    return {"post_id": post_id, "liked": liked, "likes": total}


def list_feed(
    conn: sqlite3.Connection,
    viewer_id: int,
    *,
    kind: str | None = None,
    cursor: int | None = None,
    limit: int = FEED_LIMIT,
) -> dict[str, Any]:
    """时间序信息流（id 倒序即时间倒序，游标用最后一条 id）。"""
    condition = f"p.status = 'published' AND p.id < ? AND {_BLOCK_FILTER}"
    params: list[Any] = [cursor if cursor is not None else CURSOR_MAX, viewer_id, viewer_id]
    if kind:
        condition += " AND p.kind = ?"
        params.append(kind)

    rows = _query(conn, viewer_id, condition, tuple(params), limit + 1)
    items = [_post_item(row, viewer_id) for row in rows[:limit]]
    next_cursor = items[-1]["id"] if len(rows) > limit else None
    return {"items": items, "next_cursor": next_cursor}


def get_post(conn: sqlite3.Connection, viewer_id: int, post_id: int) -> dict[str, Any]:
    """帖子详情：已发布对所有人可见，作者本人可看自己待审/被拒的帖子。"""
    condition = f"p.id = ? AND {_BLOCK_FILTER}"
    rows = _query(conn, viewer_id, condition, (post_id, viewer_id, viewer_id), 1)
    if not rows:
        raise ApiError(404, "not_found", "该帖子不存在或已下架")
    row = rows[0]
    if row["status"] != "published" and row["user_id"] != viewer_id:
        raise ApiError(404, "not_found", "该帖子不存在或已下架")

    item = _post_item(row, viewer_id)
    if item["kind"] == "job":
        sent = conn.execute(
            "SELECT id FROM dm_threads WHERE job_post_id = ? AND from_user = ?",
            (post_id, viewer_id),
        ).fetchone()
        item["my_dm_thread_id"] = sent["id"] if sent else None
    comments = conn.execute(
        "SELECT c.id, c.body, c.created_at, u.nickname FROM comments c JOIN users u ON u.id = c.user_id "
        "WHERE c.post_id = ? AND c.status = 'published' ORDER BY c.id ASC LIMIT 100",
        (post_id,),
    ).fetchall()
    item["comment_list"] = [
        {"id": c["id"], "body": c["body"], "created_at": c["created_at"], "nickname": c["nickname"]}
        for c in comments
    ]
    return item


# --------------------------------------------------------------------------- 路由


@router.get("/feed")
def feed(
    request: Request,
    filter: str = Query(default="all", pattern="^(all|job)$"),
    cursor: int | None = Query(default=None, ge=1),
    user: sqlite3.Row = Depends(require_user),
) -> dict:
    """信息流；未登录 401，拉黑双向过滤在 SQL 里完成。"""
    with db.session(request.app) as conn:
        data = list_feed(conn, user["id"], kind=None if filter == "all" else "job", cursor=cursor)
    return ok(data)


@router.post("/posts")
def create_post_route(
    payload: PostIn,
    request: Request,
    user: sqlite3.Row = Depends(require_verified),
) -> dict:
    """发帖 / 发岗位（kind=job 时公司、岗位、城市必填）。"""
    job = None
    if payload.kind == "job":
        job = {
            "company": payload.company,
            "title": payload.title,
            "city": payload.city,
            "years": payload.years,
        }
    with db.session(request.app) as conn:
        data = create_post(conn, user, body=payload.body, kind=payload.kind, job=job)
    return ok(data)


@router.get("/posts/{post_id}")
def post_detail(request: Request, post_id: int, user: sqlite3.Row = Depends(require_user)) -> dict:
    """帖子详情（岗位返回 job 字段与评论列表）。"""
    with db.session(request.app) as conn:
        data = get_post(conn, user["id"], post_id)
    return ok(data)


@router.post("/posts/{post_id}/comments")
def comment_route(
    payload: CommentIn,
    request: Request,
    post_id: int,
    user: sqlite3.Row = Depends(require_verified),
) -> dict:
    """评论（同样过机审与前 3 条先审后发）。"""
    with db.session(request.app) as conn:
        data = add_comment(conn, user, post_id, payload.body)
    return ok(data)


@router.post("/posts/{post_id}/like")
def like_route(request: Request, post_id: int, user: sqlite3.Row = Depends(require_user)) -> dict:
    """点赞 / 取消点赞（仅已发布帖子）。"""
    with db.session(request.app) as conn:
        data = toggle_like(conn, user["id"], post_id)
    return ok(data)
