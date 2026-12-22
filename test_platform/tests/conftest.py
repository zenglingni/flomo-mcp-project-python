"""测试夹具：临时数据库 + TestClient。

隔离约定
--------
- 每个测试用例函数独立一个临时库，避免执行记录互相污染；
- 种子数据默认导入（与生产一致），空态场景显式传 seed=False；
- 不触碰仓库内 test_platform/data/。
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Iterator

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:  # noqa: E402 - 必须先把仓库根放进路径才能导入 src
    sys.path.insert(0, str(ROOT))

from test_platform import db  # noqa: E402
from test_platform.app import create_app  # noqa: E402


def pytest_configure(config):
    """注册 slow 标记：慢速用例要真起子进程，默认可用 -m "not slow" 排除。"""
    config.addinivalue_line("markers", "slow: 启动真实子进程的端到端用例")


@pytest.fixture(autouse=True)
def _offline_balance_check(monkeypatch):
    """单测默认不打外部余额接口：返回 unknown，既不阻断也不联网。"""
    from test_platform.services import balance

    monkeypatch.setattr(
        balance,
        "get_balance",
        lambda force=False: {
            "state": "unknown",
            "available": False,
            "total": "",
            "currency": "",
            "error": None,
        },
    )


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "app.db"


@pytest.fixture()
def client(db_path: Path) -> Iterator[TestClient]:
    # 执行器不启动消费线程：单测只验证 Web 层与状态机，
    # 真实子进程行为由 test_executor 的事件单测与慢速 E2E 覆盖
    app = create_app(db_path, start_executor=False)
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def empty_client(db_path: Path) -> Iterator[TestClient]:
    app = create_app(db_path, seed=False, start_executor=False)
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def conn(db_path: Path):
    create_app(db_path)  # 先建表与种子
    connection = db.connect(db_path)
    yield connection
    connection.close()
