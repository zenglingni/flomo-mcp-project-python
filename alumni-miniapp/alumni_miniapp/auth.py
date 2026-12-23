"""认证链路：邀请码、单独同意、证件上传、身份查询。

鉴权约定
--------
- 开发期用 ``X-Openid`` 头模拟微信登录；上线换成 ``code2session`` 后写入 session，其余逻辑不变；
- 首次登录即注册（``users.status='unverified'``），注销后不再复活（401）。
"""
from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from pydantic import ValidationError

from alumni_miniapp import db, moderation, storage
from alumni_miniapp.config import CONSENT_DOC_VERSION, SCHOOL, now
from alumni_miniapp.schemas import ApiError, ConsentIn, InviteCheckIn, ProfileIn, ProfileUpdateIn, ok

logger = logging.getLogger("alumni_miniapp.auth")

router = APIRouter(prefix="/api", tags=["auth"])


# --------------------------------------------------------------------------- 用户


def user_by_openid(conn: sqlite3.Connection, openid: str) -> sqlite3.Row | None:
    """按 openid 查用户，不做任何隐藏状态的过滤。"""
    return conn.execute("SELECT * FROM users WHERE openid = ?", (openid,)).fetchone()


def ensure_user(conn: sqlite3.Connection, openid: str) -> sqlite3.Row:
    """登录即注册：首次访问建号，注销过的账号拒绝复活。

    :raises ApiError: 401 ``unauthenticated``（账号已注销）
    """
    row = user_by_openid(conn, openid)
    if row is None:
        suffix = openid[-4:] if len(openid) >= 4 else openid
        conn.execute(
            "INSERT INTO users (openid, nickname, school, status, created_at) VALUES (?,?,?,?,?)",
            (openid, f"校友{suffix}", SCHOOL, "unverified", now()),
        )
        conn.commit()
        row = user_by_openid(conn, openid)
    elif row["status"] == "deleted":
        raise ApiError(401, "unauthenticated", "账号已注销，无法继续使用；如需重新加入请用新的微信号申请")
    return row


def public_profile(row: sqlite3.Row) -> dict[str, Any]:
    """对外身份：只回显认证结论，不回显证件与 openid。"""
    return {
        "id": row["id"],
        "nickname": row["nickname"],
        "avatar": f"/media/{quote(row['avatar'])}" if row["avatar"] else None,
        "school": row["school"],
        "dept": row["dept"],
        "grad_year": row["grad_year"],
        "status": row["status"],
        "verified": row["status"] == "verified",
        "created_at": row["created_at"],
    }


def latest_verification(conn: sqlite3.Connection, user_id: int) -> dict[str, Any] | None:
    """最近一次认证申请；P3 驳回态要展示具体原因，因此必须单独回传。"""
    row = conn.execute(
        "SELECT status, reason, submitted_at, reviewed_at FROM verifications "
        "WHERE user_id = ? ORDER BY id DESC LIMIT 1",
        (user_id,),
    ).fetchone()
    return dict(row) if row else None


# --------------------------------------------------------------------------- 头像与昵称


def update_nickname(conn: sqlite3.Connection, user: sqlite3.Row, nickname: str) -> dict[str, Any]:
    """修改昵称：过机审 + 全局唯一（排除已注销账号）。

    :raises ApiError: 422 ``content_rejected`` 命中违规词；409 ``nickname_taken`` 重名
    """
    clean = nickname.strip()
    moderation.check_text(clean, openid=user["openid"])
    taken = conn.execute(
        "SELECT 1 FROM users WHERE nickname = ? AND id != ? AND status != 'deleted'",
        (clean, user["id"]),
    ).fetchone()
    if taken is not None:
        raise ApiError(409, "nickname_taken", "这个昵称已经有人用了，请换一个")
    conn.execute("UPDATE users SET nickname = ? WHERE id = ?", (clean, user["id"]))
    conn.commit()
    logger.info("昵称修改：user=%s nickname=%s", user["id"], clean)
    return {"nickname": clean}


def update_avatar(
    conn: sqlite3.Connection,
    user: sqlite3.Row,
    *,
    content: bytes,
    filename: str,
    media_dir: str | Path | None = None,
    ts: str | None = None,
) -> dict[str, Any]:
    """上传头像：复用证件存储的校验（后缀白名单 + 5MB 上限），落公开 media 目录并删掉旧图。

    :raises ApiError: 422 ``bad_avatar`` 文件不合法
    """
    stamp = ts or now()
    try:
        name = storage.save_cert(
            content, filename, owner=str(user["id"]), stamp=stamp, target_dir=media_dir
        )
    except storage.CertRejected as exc:
        raise ApiError(422, "bad_avatar", f"{exc}；请重新选择 jpg/png 图片") from exc

    old = user["avatar"]
    conn.execute("UPDATE users SET avatar = ? WHERE id = ?", (name, user["id"]))
    conn.commit()
    if old and old != name:
        try:
            storage.delete_cert(old, media_dir)
        except storage.CertRejected as exc:
            logger.warning("旧头像删除失败：user=%s reason=%s", user["id"], exc)
    logger.info("头像更新：user=%s file=%s", user["id"], name)
    return {"avatar": f"/media/{quote(name)}"}


def require_openid(request: Request) -> str:
    """从请求头取登录态；缺失即 401。"""
    openid = (request.headers.get("X-Openid") or "").strip()
    if not openid:
        raise ApiError(401, "unauthenticated", "未登录：请先在小程序内完成微信登录后再操作")
    return openid


def require_user(request: Request) -> sqlite3.Row:
    """当前登录用户（不存在则建号）。供其他路由 ``Depends`` 复用。"""
    openid = require_openid(request)
    with db.session(request.app) as conn:
        return ensure_user(conn, openid)


def require_verified(user: sqlite3.Row = Depends(require_user)) -> sqlite3.Row:
    """发言类接口的入口闸：未通过审核一律 403。"""
    if user["status"] != "verified":
        raise ApiError(
            403,
            "not_verified",
            "你的校友身份还没通过审核，暂时不能发言；请等待审核结果，或在「我的」页查看认证进度",
        )
    return user


# --------------------------------------------------------------------------- 邀请码


def validate_invite(conn: sqlite3.Connection, code: str, ts: str | None = None) -> sqlite3.Row:
    """校验邀请码可用；只读，不消耗次数。

    :raises ApiError: 403 ``invite_invalid`` / ``invite_exhausted``
    """
    row = conn.execute("SELECT * FROM invites WHERE code = ?", (code,)).fetchone()
    if row is None:
        raise ApiError(403, "invite_invalid", "邀请码不存在或已失效，请向邀请人重新获取")
    stamp = ts or now()
    if row["expires_at"] and row["expires_at"] <= stamp:
        raise ApiError(403, "invite_invalid", "邀请码已过期，请向邀请人重新获取")
    if row["used"] >= row["max_uses"]:
        raise ApiError(403, "invite_exhausted", "该邀请码名额已用完，请向邀请人索要新的邀请码")
    return row


def consume_invite(conn: sqlite3.Connection, code: str, ts: str | None = None) -> sqlite3.Row:
    """占用一次名额；用带条件的 UPDATE 兜底并发，不靠先查后写。"""
    validate_invite(conn, code, ts)
    cursor = conn.execute(
        "UPDATE invites SET used = used + 1 WHERE code = ? AND used < max_uses", (code,)
    )
    if cursor.rowcount == 0:
        conn.rollback()
        raise ApiError(403, "invite_exhausted", "该邀请码名额已用完，请向邀请人索要新的邀请码")
    return validate_invite(conn, code, ts)


# --------------------------------------------------------------------------- 单独同意


def has_consent(conn: sqlite3.Connection, user_id: int, doc_version: str | None = None) -> bool:
    """是否已对指定（或任意）版本做过单独同意。"""
    if doc_version:
        row = conn.execute(
            "SELECT 1 FROM consents WHERE user_id = ? AND doc_version = ? LIMIT 1",
            (user_id, doc_version),
        ).fetchone()
    else:
        row = conn.execute("SELECT 1 FROM consents WHERE user_id = ? LIMIT 1", (user_id,)).fetchone()
    return row is not None


def record_consent(conn: sqlite3.Connection, user_id: int, doc_version: str, ts: str | None = None) -> dict:
    """记录单独同意；同版本重复点击是幂等的（不重复留痕）。"""
    if has_consent(conn, user_id, doc_version):
        row = conn.execute(
            "SELECT doc_version, agreed_at FROM consents WHERE user_id = ? AND doc_version = ? "
            "ORDER BY id DESC LIMIT 1",
            (user_id, doc_version),
        ).fetchone()
        return {"doc_version": row["doc_version"], "agreed_at": row["agreed_at"]}

    stamp = ts or now()
    conn.execute(
        "INSERT INTO consents (user_id, doc_version, agreed_at) VALUES (?,?,?)",
        (user_id, doc_version, stamp),
    )
    conn.commit()
    logger.info("同意留痕：user=%s doc=%s at=%s", user_id, doc_version, stamp)
    return {"doc_version": doc_version, "agreed_at": stamp}


# --------------------------------------------------------------------------- 认证提交


def submit_verification(
    conn: sqlite3.Connection,
    user: sqlite3.Row,
    *,
    dept: str,
    grad_year: int,
    invite_code: str,
    cert_bytes: bytes,
    cert_name: str,
    private_dir: str | Path | None = None,
    ts: str | None = None,
) -> dict:
    """提交认证申请：校验顺序 = 状态 → 同意 → 邀请码 → 文件 → 落库。

    :raises ApiError: 409 已有在审/已认证；422 未同意/文件不合法；403 邀请码不可用
    """
    if user["status"] == "pending":
        raise ApiError(409, "verify_pending", "你已有一份认证申请在审核中，请等待审核结果")
    if user["status"] == "verified":
        raise ApiError(409, "already_verified", "你已通过校友认证，无需重复提交")

    if not has_consent(conn, user["id"], CONSENT_DOC_VERSION):
        raise ApiError(
            422,
            "consent_required",
            "请先阅读并单独同意《认证信息处理说明》，同意后才能上传证件",
        )

    stamp = ts or now()
    consume_invite(conn, invite_code, stamp)
    try:
        rel_path = storage.save_cert(
            cert_bytes,
            cert_name,
            owner=str(user["id"]),
            stamp=stamp,
            target_dir=private_dir,
        )
    except storage.CertRejected as exc:
        conn.rollback()
        raise ApiError(422, "bad_cert", f"{exc}；请重新拍照或压缩后上传") from exc

    cursor = conn.execute(
        "INSERT INTO verifications (user_id, status, dept, grad_year, cert_path, submitted_at) "
        "VALUES (?,?,?,?,?,?)",
        (user["id"], "pending", dept, grad_year, rel_path, stamp),
    )
    conn.execute(
        "UPDATE users SET status = 'pending', dept = NULL, grad_year = NULL WHERE id = ?",
        (user["id"],),
    )
    conn.commit()
    logger.info("认证提交：user=%s verification=%s at=%s", user["id"], cursor.lastrowid, stamp)
    return {
        "verification_id": cursor.lastrowid,
        "status": "pending",
        "submitted_at": stamp,
        "dept": dept,
        "grad_year": grad_year,
    }


# --------------------------------------------------------------------------- 路由


@router.post("/invites/check")
def invites_check(payload: InviteCheckIn, request: Request, user: sqlite3.Row = Depends(require_user)) -> dict:
    """校验邀请码可用（只读，不消耗名额）。"""
    with db.session(request.app) as conn:
        row = validate_invite(conn, payload.code)
    return ok({"code": payload.code, "remaining": row["max_uses"] - row["used"]})


@router.post("/consent")
def consent(payload: ConsentIn, request: Request, user: sqlite3.Row = Depends(require_user)) -> dict:
    """记录《认证信息处理说明》的单独同意。"""
    with db.session(request.app) as conn:
        record = record_consent(conn, user["id"], payload.doc_version)
    return ok(record)


@router.post("/verify")
async def verify(
    request: Request,
    dept: str = Form(...),
    grad_year: str = Form(...),
    invite_code: str = Form(...),
    cert: UploadFile = File(...),
    user: sqlite3.Row = Depends(require_user),
) -> dict:
    """上传证件并提交认证申请。"""
    try:
        profile = ProfileIn(dept=dept, grad_year=int(grad_year))
    except (ValidationError, ValueError):
        raise ApiError(
            422,
            "bad_year",
            "院系或毕业年份不合法：院系须 1–30 字，毕业年份只接受 2013/2014/2015 届；请核对后重新提交",
        ) from None

    content = await cert.read()
    with db.session(request.app) as conn:
        result = submit_verification(
            conn,
            user,
            dept=profile.dept,
            grad_year=profile.grad_year,
            invite_code=invite_code,
            cert_bytes=content,
            cert_name=cert.filename or "",
            private_dir=request.app.state.private_dir,
        )
    return ok(result)


@router.get("/me")
def me(request: Request, user: sqlite3.Row = Depends(require_user)) -> dict:
    """当前身份与认证状态（含最近一次认证申请，供 P3 驳回态展示原因）。"""
    with db.session(request.app) as conn:
        fresh = user_by_openid(conn, user["openid"])
        profile = public_profile(fresh)
        profile["latest_verification"] = latest_verification(conn, fresh["id"])
    return ok(profile)


@router.post("/me/profile")
def update_profile(payload: ProfileUpdateIn, request: Request, user: sqlite3.Row = Depends(require_user)) -> dict:
    """修改昵称（唯一性在 service 层判，与「模型只做字段级校验」的约定一致）。"""
    with db.session(request.app) as conn:
        data = update_nickname(conn, user, payload.nickname)
    return ok(data)


@router.post("/me/avatar")
async def upload_avatar(
    request: Request,
    avatar: UploadFile = File(...),
    user: sqlite3.Row = Depends(require_user),
) -> dict:
    """上传头像：小程序端先压缩再上传，服务端只存不处理。"""
    content = await avatar.read()
    with db.session(request.app) as conn:
        data = update_avatar(
            conn,
            user,
            content=content,
            filename=avatar.filename or "",
            media_dir=request.app.state.media_dir,
        )
    return ok(data)
