"""人工审核：待审列表页、证件缩略图、通过/驳回。

单人审核，不做权限体系：一个 Bearer/Query token 即可，未设置 token 时审核页整体关闭。
"""
from __future__ import annotations

import hmac
import logging
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Header, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from alumni_miniapp import db, storage
from alumni_miniapp.config import SCHOOL, TEMPLATES_DIR, admin_token, now
from alumni_miniapp.schemas import ApiError

logger = logging.getLogger("alumni_miniapp.admin")

router = APIRouter(prefix="/admin", tags=["admin"])
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


def require_admin(
    token: str | None = Query(default=None),
    authorization: str | None = Header(default=None),
) -> str:
    """校验审核令牌：支持 ``?token=`` 与 ``Authorization: Bearer``。

    :raises ApiError: 403 ``admin_forbidden``（未启用或令牌不符）
    """
    expected = admin_token()
    if not expected:
        raise ApiError(403, "admin_forbidden", "审核页未启用：请先设置 ALUMNI_ADMIN_TOKEN 环境变量后重启")
    provided = (token or "").strip()
    if not provided and authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip()
    if not hmac.compare_digest(provided, expected):
        raise ApiError(403, "admin_forbidden", "审核令牌不正确，请检查 token 后重试")
    return provided


def list_pending(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """待审列表，最早提交的排最前（先来先审）。"""
    rows = conn.execute(
        "SELECT v.id, v.user_id, v.dept, v.grad_year, v.submitted_at, u.nickname "
        "FROM verifications v JOIN users u ON u.id = v.user_id "
        "WHERE v.status = 'pending' ORDER BY v.submitted_at ASC, v.id ASC"
    ).fetchall()
    return [dict(row) for row in rows]


def review(
    conn: sqlite3.Connection,
    verification_id: int,
    decision: str,
    reason: str = "",
    *,
    reviewer: str = "admin",
    ts: str | None = None,
) -> dict[str, Any]:
    """通过或驳回一份认证申请。

    通过：写入「学校 / 院系 / 毕业届 / 核验时间」结论，用户获得发言权；
    驳回：``reason`` 必填，用户据此重新提交。

    :raises ApiError: 404 不存在；409 已处理；422 决策值非法或驳回缺原因
    """
    row = conn.execute("SELECT * FROM verifications WHERE id = ?", (verification_id,)).fetchone()
    if row is None:
        raise ApiError(404, "not_found", "该认证申请不存在，请刷新待审列表")
    if row["status"] != "pending":
        raise ApiError(409, "already_reviewed", "该认证申请已处理过，请刷新待审列表")

    stamp = ts or now()
    if decision == "approve":
        conn.execute(
            "UPDATE verifications SET status = 'approved', reason = NULL, reviewed_at = ?, reviewer = ? "
            "WHERE id = ?",
            (stamp, reviewer, verification_id),
        )
        conn.execute(
            "UPDATE users SET status = 'verified', school = ?, dept = ?, grad_year = ? WHERE id = ?",
            (SCHOOL, row["dept"], row["grad_year"], row["user_id"]),
        )
        result = {"id": verification_id, "status": "approved", "reviewed_at": stamp}
        logger.info("认证通过：verification=%s user=%s at=%s", verification_id, row["user_id"], stamp)
    elif decision == "reject":
        clean_reason = (reason or "").strip()
        if not clean_reason:
            raise ApiError(422, "reason_required", "驳回必须填写原因，用户要据此重新提交材料")
        conn.execute(
            "UPDATE verifications SET status = 'rejected', reason = ?, reviewed_at = ?, reviewer = ? "
            "WHERE id = ?",
            (clean_reason, stamp, reviewer, verification_id),
        )
        conn.execute("UPDATE users SET status = 'rejected' WHERE id = ?", (row["user_id"],))
        result = {"id": verification_id, "status": "rejected", "reason": clean_reason, "reviewed_at": stamp}
        logger.info("认证驳回：verification=%s user=%s at=%s", verification_id, row["user_id"], stamp)
    else:
        raise ApiError(422, "bad_decision", "decision 只接受 approve / reject，请检查提交内容")

    conn.commit()
    return result


@router.get("/review", response_class=HTMLResponse)
def review_page(request: Request, token: str = Depends(require_admin)) -> HTMLResponse:
    """待审列表页：只展示院系/届/时间与受控缩略图，不暴露证件直链。"""
    with db.session(request.app) as conn:
        items = list_pending(conn)
    for item in items:
        item["cert_url"] = f"/admin/review/{item['id']}/cert?token={quote(token)}"
    return templates.TemplateResponse(request, "review.html", {"items": items, "token": token})


@router.get("/review/{verification_id}/cert")
def review_cert(
    request: Request,
    verification_id: int,
    token: str = Depends(require_admin),
) -> FileResponse:
    """带 token 读取证件原图；24h 清理后自然 404。"""
    with db.session(request.app) as conn:
        row = conn.execute(
            "SELECT cert_path FROM verifications WHERE id = ?", (verification_id,)
        ).fetchone()
    if row is None or not row["cert_path"]:
        raise ApiError(404, "not_found", "证件已按 24 小时规则删除，或该申请不存在")
    try:
        path: Path = storage.cert_path(row["cert_path"], request.app.state.private_dir)
    except storage.CertRejected as exc:
        raise ApiError(404, "not_found", "证件路径异常，已拒绝访问") from exc
    if not path.exists():
        raise ApiError(404, "not_found", "证件文件已不存在（可能已被清理），请驳回并要求重新上传")
    return FileResponse(path)


@router.post("/review/{verification_id}")
def submit_review(
    request: Request,
    verification_id: int,
    decision: str = Form(...),
    reason: str = Form(""),
    token: str = Depends(require_admin),
) -> RedirectResponse:
    """审核动作：处理后 303 回列表页，便于单人反复操作。"""
    with db.session(request.app) as conn:
        review(conn, verification_id, decision, reason)
    return RedirectResponse(url=f"/admin/review?token={quote(token)}", status_code=303)
