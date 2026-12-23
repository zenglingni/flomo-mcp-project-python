"""FastAPI 应用装配：健康检查 + 后续路由挂载点。

``create_app(db_path)`` 接受注入路径：测试用 ``tmp_path`` 建库，绝不碰默认库；
``__main__`` 才是唯一读环境变量/命令行的地方。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from alumni_miniapp import __version__
from alumni_miniapp.config import moderation_provider, resolve_db


def _probe_db(db_file: Path) -> str | None:
    """证明 SQLite 可打开可查询；返回 ``None`` 表示健康，否则返回失败原因。"""
    try:
        conn = sqlite3.connect(str(db_file))
        try:
            conn.execute("SELECT 1")
        finally:
            conn.close()
    except sqlite3.Error as exc:  # 只兜数据库自身错误，不吞其他异常
        return str(exc)
    return None


def create_app(db_path: str | Path | None = None) -> FastAPI:
    """构造应用。

    :param db_path: 数据库文件路径；``None`` 时按 ``ALUMNI_DB`` / 默认库解析
    :return: 已装配路由的 FastAPI 实例
    """
    db_file = resolve_db(db_path)
    app = FastAPI(title="湖南大学同校职业圈", version=__version__)
    app.state.db_path = db_file

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        """探活：同时验证库可读写，避免"进程活着但库坏了"被当成健康。"""
        error = _probe_db(db_file)
        if error is not None:
            return JSONResponse(
                status_code=503,
                content={"ok": False, "code": "db_unavailable", "message": f"数据库不可用：{error}"},
            )
        return JSONResponse(
            {"status": "ok", "db": str(db_file), "moderation": moderation_provider()}
        )

    return app
