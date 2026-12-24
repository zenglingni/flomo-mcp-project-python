"""收藏：对已发布内容做「收藏 / 取消收藏」，并提供「我的收藏」列表。

设计边界
--------
- 收藏与点赞是两套完全独立的数据（``favorites`` 表 / ``likes`` 表），互不读写；
- 收藏只对 ``status='published'`` 的内容生效：帖子被下架或删除后，收藏记录保留但列表不再展示；
- 收藏是个人数据：仅本人可见，不参与内容热度计算，注销账号时物理删除；
- 列表条目复用 ``feed._post_item`` 的组装逻辑，保证「收藏列表」与「信息流」字段形状完全一致，
  小程序端可用同一份渲染代码（kind/author/job 等字段不会因来源不同而漂移）。
"""
from __future__ import annotations

import logging
import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, Query, Request

from alumni_miniapp import db
from alumni_miniapp.auth import require_user
from alumni_miniapp.config import now
from alumni_miniapp.feed import _post_item
from alumni_miniapp.schemas import ApiError, ok

logger = logging.getLogger("alumni_miniapp.favorites")

router = APIRouter(prefix="/api", tags=["favorites"])

# 「我的收藏」单次最多返回条数：单校 MVP 个人收藏量级很小，不做游标分页
FAVORITE_LIMIT = 200

# 收藏列表查询说明
# -------------------
# - 以 ``favorites`` 为主表，按收藏时间倒序（f.created_at DESC）；
# - ``1 AS favorited_by_me`` 是常量：列表里的内容必然是「我收藏过的」，直接复用 feed 的行结构；
# - 拉黑双向不可见与信息流保持同一口径，避免「拉黑的人在收藏页还能看到」；
# - 占位符顺序：liked_by_me 的 viewer_id → f.user_id → 拉黑双向两个 viewer_id → limit。
_FAVORITE_SELECT = """
SELECT p.id, p.user_id, p.kind, p.body, p.status, p.created_at,
       u.nickname, u.avatar, u.dept, u.grad_year, u.school,
       j.company, j.title, j.city, j.years, j.status AS job_status,
       (SELECT COUNT(*) FROM likes l WHERE l.post_id = p.id) AS like_count,
       (SELECT COUNT(*) FROM likes l WHERE l.post_id = p.id AND l.user_id = ?) AS liked_by_me,
       (SELECT COUNT(*) FROM favorites f2 WHERE f2.post_id = p.id) AS favorite_count,
       1 AS favorited_by_me,
       (SELECT COUNT(*) FROM comments c WHERE c.post_id = p.id AND c.status = 'published') AS comment_count,
       f.created_at AS favorited_at
FROM favorites f
JOIN posts p ON p.id = f.post_id
JOIN users u ON u.id = p.user_id
LEFT JOIN jobs j ON j.post_id = p.id
WHERE f.user_id = ? AND p.status = 'published'
  AND NOT EXISTS (
    SELECT 1 FROM blocks b
    WHERE (b.user_id = ? AND b.blocked_id = p.user_id)
       OR (b.user_id = p.user_id AND b.blocked_id = ?)
  )
ORDER BY f.created_at DESC, f.post_id DESC
LIMIT ?
"""


def toggle_favorite(
    conn: sqlite3.Connection,
    user_id: int,
    post_id: int,
    *,
    ts: str | None = None,
) -> dict[str, Any]:
    """收藏 / 取消收藏：已收藏则删除，未收藏则写入，重复点击即反选。

    :param conn: 当前请求的数据库连接
    :param user_id: 操作者（收藏归属人）；收藏仅本人可见
    :param post_id: 目标内容 id（帖子、动态、岗位共用 ``posts`` 表，因此三类内容都可收藏）
    :param ts: 收藏时间，测试可注入；默认取当前时间
    :return: ``{"post_id": 内容 id, "favorited": 当前是否已收藏, "favorites": 该内容被收藏总数}``
    :raises ApiError: 404 ``not_found`` 内容不存在或未发布
    """
    # 只有已发布内容可收藏：待审 / 已下架 / 已删除的内容不应被用户收藏
    post = conn.execute(
        "SELECT id FROM posts WHERE id = ? AND status = 'published'", (post_id,)
    ).fetchone()
    if post is None:
        raise ApiError(404, "not_found", "该内容不存在或已下架，无法收藏")

    existing = conn.execute(
        "SELECT 1 FROM favorites WHERE post_id = ? AND user_id = ?", (post_id, user_id)
    ).fetchone()
    if existing:
        conn.execute("DELETE FROM favorites WHERE post_id = ? AND user_id = ?", (post_id, user_id))
        favorited = False
    else:
        conn.execute(
            "INSERT INTO favorites (post_id, user_id, created_at) VALUES (?,?,?)",
            (post_id, user_id, ts or now()),
        )
        favorited = True
    conn.commit()

    # 收藏总数不影响内容热度排序，只作为按钮旁的展示值
    total = conn.execute(
        "SELECT COUNT(*) FROM favorites WHERE post_id = ?", (post_id,)
    ).fetchone()[0]
    logger.info("收藏变更：post=%s user=%s favorited=%s", post_id, user_id, favorited)
    return {"post_id": post_id, "favorited": favorited, "favorites": int(total)}


def list_favorites(
    conn: sqlite3.Connection,
    viewer_id: int,
    *,
    limit: int = FAVORITE_LIMIT,
) -> dict[str, Any]:
    """我的收藏列表：仅本人收藏、仅已发布、按收藏时间倒序。

    :param conn: 当前请求的数据库连接
    :param viewer_id: 查看者 id，等价于收藏人 id
    :param limit: 单次返回上限，默认 200
    :return: ``{"items": [与信息流同形状的内容条目 + favorited_at], "total": 条数}``
    """
    rows = conn.execute(
        _FAVORITE_SELECT, (viewer_id, viewer_id, viewer_id, viewer_id, limit)
    ).fetchall()
    items: list[dict[str, Any]] = []
    for row in rows:
        item = _post_item(row, viewer_id)
        # 收藏时间用于列表展示「收藏于 X」，与内容发布时间区分开
        item["favorited_at"] = row["favorited_at"]
        items.append(item)
    return {"items": items, "total": len(items)}


# --------------------------------------------------------------------------- 路由


@router.post("/posts/{post_id}/favorite")
def favorite_route(
    request: Request,
    post_id: int,
    user: sqlite3.Row = Depends(require_user),
) -> dict:
    """收藏 / 取消收藏（仅已发布内容，重复调用即反选）。"""
    with db.session(request.app) as conn:
        data = toggle_favorite(conn, user["id"], post_id)
    return ok(data)


@router.get("/favorites")
def favorites_route(
    request: Request,
    limit: int = Query(default=FAVORITE_LIMIT, ge=1, le=FAVORITE_LIMIT),
    user: sqlite3.Row = Depends(require_user),
) -> dict:
    """我的收藏列表（仅本人可见，按收藏时间倒序）。"""
    with db.session(request.app) as conn:
        data = list_favorites(conn, user["id"], limit=limit)
    return ok(data)
