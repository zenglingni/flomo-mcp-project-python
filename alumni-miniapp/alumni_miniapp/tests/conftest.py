"""测试夹具：临时库 + 应用客户端。

隔离约定
--------
- 每个用例独立临时库（``tmp_path``），禁止写默认 ``alumni_miniapp.db``；
- 时间一律注入，禁止 ``sleep``；
- ``client`` 用 ``with`` 进入，确保启动钩子（建表 + 种子）被执行。
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path
from typing import Iterator

import pytest

ROOT = Path(__file__).resolve().parents[2]  # alumni-miniapp/
if str(ROOT) not in sys.path:  # 仓库根运行 pytest 时靠它把产品根放进路径
    sys.path.insert(0, str(ROOT))

from alumni_miniapp import db  # noqa: E402
from alumni_miniapp.app import create_app  # noqa: E402
from alumni_miniapp.config import now  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    """用例专属数据库文件。"""
    return tmp_path / "case.db"


@pytest.fixture()
def conn(db_path: Path) -> Iterator[sqlite3.Connection]:
    """已建表并写入开发邀请码的连接。"""
    connection = db.connect(db_path)
    db.ensure_schema(connection)
    db.seed_invites(connection)
    try:
        yield connection
    finally:
        connection.close()


@pytest.fixture()
def private_dir(tmp_path: Path) -> Path:
    """用例专属证件目录，避免写到产品的 data/private。"""
    return tmp_path / "private"


@pytest.fixture()
def media_dir(tmp_path: Path) -> Path:
    """用例专属公开媒体目录（头像），避免写到产品的 data/media。"""
    return tmp_path / "media"


@pytest.fixture()
def client(db_path: Path, private_dir: Path, media_dir: Path) -> Iterator[TestClient]:
    """已启动（执行 lifespan）的测试客户端。"""
    with TestClient(create_app(db_path, private_dir, media_dir)) as test_client:
        yield test_client


@pytest.fixture()
def make_user(conn: sqlite3.Connection):
    """直接造用户（默认已认证），省去每次都走审核链路。"""

    def _make(
        openid: str = "u-2014",
        *,
        status: str = "verified",
        dept: str = "信息科学与工程学院",
        grad_year: int = 2014,
        nickname: str | None = None,
    ) -> int:
        cursor = conn.execute(
            "INSERT INTO users (openid, nickname, school, dept, grad_year, status, created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (openid, nickname or f"校友{openid}", "湖南大学", dept, grad_year, status, now()),
        )
        conn.commit()
        return int(cursor.lastrowid)

    return _make
