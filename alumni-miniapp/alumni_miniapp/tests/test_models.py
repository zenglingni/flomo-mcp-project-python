"""T2 验收：建表幂等、连接参数、种子幂等、入参边界。"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from alumni_miniapp import db
from alumni_miniapp.config import DEFAULT_DB
from alumni_miniapp.schemas import DmIn, PostIn, ProfileIn, ReportIn, ok
from pydantic import ValidationError

EXPECTED_TABLES = {
    "invites",
    "users",
    "consents",
    "verifications",
    "posts",
    "jobs",
    "comments",
    "likes",
    "dm_threads",
    "dm_messages",
    "reports",
    "blocks",
}


def _table_names(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {row["name"] for row in rows} - {"sqlite_sequence"}


def test_ensure_schema_creates_every_table(conn: sqlite3.Connection) -> None:
    assert EXPECTED_TABLES <= _table_names(conn)


def test_ensure_schema_is_idempotent(db_path: Path) -> None:
    """重复建表不改结构、不报错（启动钩子每次都会跑）。"""
    conn = db.connect(db_path)
    try:
        db.ensure_schema(conn)
        first = conn.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
        db.ensure_schema(conn)
        second = conn.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
    finally:
        conn.close()

    assert [tuple(row) for row in first] == [tuple(row) for row in second]


def test_connect_sets_wal_and_busy_timeout(db_path: Path) -> None:
    conn = db.connect(db_path)
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        assert conn.row_factory is sqlite3.Row
    finally:
        conn.close()


def test_connect_creates_missing_parent_dir(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "deeper" / "case.db"
    conn = db.connect(target)
    conn.close()
    assert target.exists()


def test_seed_invites_is_idempotent(db_path: Path) -> None:
    """第二次启动不会重复插入，也不会把已用次数重置为 0。"""
    conn = db.connect(db_path)
    try:
        db.ensure_schema(conn)
        assert db.seed_invites(conn) == len(db.DEV_INVITE_CODES)
        conn.execute("UPDATE invites SET used = 2 WHERE code = ?", (db.DEV_INVITE_CODES[0],))
        conn.commit()

        assert db.seed_invites(conn) == 0

        rows = conn.execute("SELECT code, used FROM invites ORDER BY code").fetchall()
        assert len(rows) == len(db.DEV_INVITE_CODES)
        assert rows[0]["used"] == 2
    finally:
        conn.close()


def test_init_db_bootstraps_schema_and_invites(db_path: Path) -> None:
    db.init_db(db_path)

    conn = db.connect(db_path)
    try:
        assert EXPECTED_TABLES <= _table_names(conn)
        assert conn.execute("SELECT COUNT(*) FROM invites").fetchone()[0] == len(db.DEV_INVITE_CODES)
    finally:
        conn.close()


def test_session_opens_and_closes_connection(tmp_path: Path) -> None:
    """路由用的连接上下文：进入给连接，退出后连接不可再用。"""
    app = SimpleNamespace(state=SimpleNamespace(db_path=tmp_path / "case.db"))
    with db.session(app) as connection:
        assert connection.execute("SELECT 1").fetchone()[0] == 1
    with pytest.raises(sqlite3.ProgrammingError):
        connection.execute("SELECT 1")


def test_default_db_points_into_product_dir() -> None:
    assert DEFAULT_DB.name == "alumni_miniapp.db"
    assert DEFAULT_DB.parent.name == "alumni-miniapp"


def test_profile_accepts_each_allowed_year() -> None:
    for year in (2013, 2014, 2015):
        assert ProfileIn(dept=" 信息科学与工程学院 ", grad_year=year).dept == "信息科学与工程学院"


def test_profile_rejects_out_of_range_year() -> None:
    with pytest.raises(ValidationError):
        ProfileIn(dept="信息科学与工程学院", grad_year=2012)


def test_profile_rejects_blank_or_too_long_dept() -> None:
    with pytest.raises(ValidationError):
        ProfileIn(dept="   ", grad_year=2014)
    with pytest.raises(ValidationError):
        ProfileIn(dept="院" * 31, grad_year=2014)


def test_post_body_length_limit() -> None:
    assert PostIn(body="  " + "字" * 1000).body == "字" * 1000
    with pytest.raises(ValidationError):
        PostIn(body="字" * 1001)
    with pytest.raises(ValidationError):
        PostIn(body="   ")


def test_dm_body_length_limit() -> None:
    DmIn(body="字" * 200)
    with pytest.raises(ValidationError):
        DmIn(body="字" * 201)


def test_report_rejects_unknown_level() -> None:
    with pytest.raises(ValidationError):
        ReportIn(target_type="post", target_id=1, level="unknown")


def test_ok_wraps_payload() -> None:
    assert ok({"id": 1}) == {"ok": True, "data": {"id": 1}}
    assert ok() == {"ok": True, "data": None}
