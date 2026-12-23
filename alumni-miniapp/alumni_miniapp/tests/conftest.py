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
def client(db_path: Path, private_dir: Path) -> Iterator[TestClient]:
    """已启动（执行 lifespan）的测试客户端。"""
    with TestClient(create_app(db_path, private_dir)) as test_client:
        yield test_client
