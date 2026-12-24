"""FastAPI 应用装配：健康检查、统一错误封装与路由挂载。

``create_app(db_path)`` 接受注入路径：测试用 ``tmp_path`` 建库，绝不碰默认库；
``__main__`` 才是唯一读环境变量/命令行的地方。
"""
from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from alumni_miniapp import __version__, db, tasks
from alumni_miniapp.account import router as account_router
from alumni_miniapp.admin import router as admin_router
from alumni_miniapp.auth import router as auth_router
from alumni_miniapp.config import MEDIA_DIR, PRIVATE_DIR, moderation_provider, resolve_db
from alumni_miniapp.favorites import router as favorites_router
from alumni_miniapp.feed import router as feed_router
from alumni_miniapp.referral import router as referral_router
from alumni_miniapp.report import router as report_router
from alumni_miniapp.schemas import ApiError

logger = logging.getLogger("alumni_miniapp")


def _probe_db(db_file: Path) -> str | None:
    """证明 SQLite 可打开可查询；返回 ``None`` 表示健康，否则返回失败原因。"""
    try:
        conn = db.connect(db_file)
        try:
            conn.execute("SELECT 1").fetchone()
        finally:
            conn.close()
    except (sqlite3.Error, OSError) as exc:  # 库坏或以文件占住路径，都算不可用
        return str(exc)
    return None


def create_app(
    db_path: str | Path | None = None,
    private_dir: str | Path | None = None,
    media_dir: str | Path | None = None,
) -> FastAPI:
    """构造应用。

    :param db_path: 数据库文件路径；``None`` 时按 ``ALUMNI_DB`` / 默认库解析
    :param private_dir: 证件原图目录；``None`` 时用产品内 ``data/private``（测试注入 tmp_path）
    :param media_dir: 公开媒体目录（头像）；``None`` 时用产品内 ``data/media``
    :return: 已装配路由的 FastAPI 实例
    """
    db_file = resolve_db(db_path)
    cert_dir = Path(private_dir) if private_dir else PRIVATE_DIR
    public_dir = Path(media_dir) if media_dir else MEDIA_DIR

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        db.init_db(db_file)
        # 启动即清理一次，避免上次进程异常退出留下过期证件；之后每小时一轮
        await asyncio.to_thread(tasks.run_purge, db_file, cert_dir)
        cleaner = asyncio.create_task(tasks.purge_forever(db_file, cert_dir))
        logger.info("启动完成：库=%s 内容安全=%s", db_file, moderation_provider())
        try:
            yield
        finally:
            cleaner.cancel()

    app = FastAPI(title="湖南大学同校职业圈", version=__version__, lifespan=lifespan)
    app.state.db_path = db_file
    app.state.private_dir = cert_dir
    app.state.media_dir = public_dir
    # 头像对外可读：只挂公开媒体目录，证件目录（data/private）绝不挂载
    public_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/media", StaticFiles(directory=str(public_dir)), name="media")
    app.include_router(account_router)
    app.include_router(auth_router)
    app.include_router(admin_router)
    app.include_router(feed_router)
    app.include_router(favorites_router)
    app.include_router(referral_router)
    app.include_router(report_router)

    @app.exception_handler(ApiError)
    def _handle_api_error(_: Request, exc: ApiError) -> JSONResponse:
        """业务异常统一出口：前端只认 code 与中文 message。"""
        return JSONResponse(
            status_code=exc.status,
            content={"ok": False, "code": exc.code, "message": exc.message},
        )

    @app.exception_handler(RequestValidationError)
    def _handle_validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        """入参校验失败统一 422，并把第一条字段错误翻成可读中文。"""
        first = exc.errors()[0] if exc.errors() else {}
        field = ".".join(str(part) for part in first.get("loc", ()) if part != "body")
        detail = first.get("msg", "参数不合法")
        message = f"参数「{field or '请求体'}」不合法：{detail}；请检查后重新提交"
        return JSONResponse(status_code=422, content={"ok": False, "code": "invalid_param", "message": message})

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        """探活：同时验证库可读写，避免"进程活着但库坏了"被当成健康。"""
        error = _probe_db(db_file)
        if error is not None:
            return JSONResponse(
                status_code=503,
                content={"ok": False, "code": "db_unavailable", "message": f"数据库不可用：{error}"},
            )
        return JSONResponse({"status": "ok", "db": str(db_file), "moderation": moderation_provider()})

    return app
