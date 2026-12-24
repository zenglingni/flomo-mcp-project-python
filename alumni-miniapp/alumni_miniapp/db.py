"""SQLite 访问层：建表、连接参数、幂等种子。

设计边界
--------
- 只做"结构与连接"，不含业务逻辑（业务在各 service 模块）；
- 表结构不使用 SQLite 专有语法（除 ``AUTOINCREMENT``），时间统一 ISO8601 字符串，保证可平移 PostgreSQL；
- 不引 ORM、不引迁移框架：11 张表、无版本演进需求。
"""
from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from alumni_miniapp.config import DEFAULT_DB, now

SCHEMA = """
-- 邀请码：限量、可过期
CREATE TABLE IF NOT EXISTS invites (
  code        TEXT PRIMARY KEY,
  max_uses    INTEGER NOT NULL DEFAULT 3,
  used        INTEGER NOT NULL DEFAULT 0,
  issuer_id   INTEGER,
  expires_at  TEXT,
  created_at  TEXT NOT NULL
);

-- 用户：昵称展示用，真名不入库
CREATE TABLE IF NOT EXISTS users (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  openid      TEXT NOT NULL UNIQUE,
  nickname    TEXT NOT NULL,
  school      TEXT NOT NULL DEFAULT '湖南大学',
  dept        TEXT,
  grad_year   INTEGER,
  status      TEXT NOT NULL DEFAULT 'unverified',
  avatar      TEXT,
  created_at  TEXT NOT NULL,
  deleted_at  TEXT
);
CREATE INDEX IF NOT EXISTS idx_users_status ON users(status);

-- 单独同意留痕（合规证据，不随用户注销删除）
CREATE TABLE IF NOT EXISTS consents (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id     INTEGER NOT NULL,
  doc_version TEXT NOT NULL,
  agreed_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_consents_user ON consents(user_id, doc_version);

-- 认证申请：证件路径只在审核期存在
CREATE TABLE IF NOT EXISTS verifications (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id      INTEGER NOT NULL,
  status       TEXT NOT NULL DEFAULT 'pending',
  dept         TEXT NOT NULL,
  grad_year    INTEGER NOT NULL,
  cert_path    TEXT,
  cert_deleted_at TEXT,
  reason       TEXT,
  submitted_at TEXT NOT NULL,
  reviewed_at  TEXT,
  reviewer     TEXT
);
CREATE INDEX IF NOT EXISTS idx_veri_status ON verifications(status, submitted_at);

-- 内容：帖子与岗位共用一张表，kind 区分
CREATE TABLE IF NOT EXISTS posts (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id     INTEGER NOT NULL,
  kind        TEXT NOT NULL DEFAULT 'post',
  body        TEXT NOT NULL,
  status      TEXT NOT NULL DEFAULT 'published',
  created_at  TEXT NOT NULL,
  deleted_at  TEXT,
  purge_after TEXT
);
CREATE INDEX IF NOT EXISTS idx_posts_feed ON posts(status, created_at DESC);

-- 岗位扩展信息；owner_type / paid 为二期预留
CREATE TABLE IF NOT EXISTS jobs (
  post_id     INTEGER PRIMARY KEY,
  company     TEXT NOT NULL,
  title       TEXT NOT NULL,
  city        TEXT NOT NULL,
  years       TEXT,
  owner_type  TEXT NOT NULL DEFAULT 'personal',
  paid        INTEGER NOT NULL DEFAULT 0,
  status      TEXT NOT NULL DEFAULT 'open'
);

CREATE TABLE IF NOT EXISTS comments (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  post_id    INTEGER NOT NULL,
  user_id    INTEGER NOT NULL,
  body       TEXT NOT NULL,
  status     TEXT NOT NULL DEFAULT 'published',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_comments_post ON comments(post_id, created_at);

CREATE TABLE IF NOT EXISTS likes (
  post_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  PRIMARY KEY (post_id, user_id)
);

-- 收藏：本人可见的个人标记，与点赞完全独立；注销时物理删除（属个人数据）
CREATE TABLE IF NOT EXISTS favorites (
  post_id    INTEGER NOT NULL,
  user_id    INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (post_id, user_id)
);
-- 我的收藏按收藏时间倒序取，故按 user_id 建索引
CREATE INDEX IF NOT EXISTS idx_favorites_user ON favorites(user_id, created_at DESC);

-- 一次性私信：唯一约束即产品规则
CREATE TABLE IF NOT EXISTS dm_threads (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  job_post_id INTEGER NOT NULL,
  from_user  INTEGER NOT NULL,
  to_user    INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE (job_post_id, from_user)
);
CREATE INDEX IF NOT EXISTS idx_dm_to ON dm_threads(to_user);

CREATE TABLE IF NOT EXISTS dm_messages (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  thread_id  INTEGER NOT NULL,
  sender_id  INTEGER NOT NULL,
  body       TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dm_msg ON dm_messages(thread_id, created_at);

CREATE TABLE IF NOT EXISTS reports (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  target_type   TEXT NOT NULL,
  target_id     INTEGER NOT NULL,
  reporter_id   INTEGER NOT NULL,
  level         TEXT NOT NULL,
  note          TEXT,
  status        TEXT NOT NULL DEFAULT 'open',
  action        TEXT,
  dispose_due_at TEXT NOT NULL,
  created_at    TEXT NOT NULL,
  disposed_at   TEXT,
  UNIQUE (target_type, target_id, reporter_id)
);
CREATE INDEX IF NOT EXISTS idx_reports_open ON reports(status, dispose_due_at);

CREATE TABLE IF NOT EXISTS blocks (
  user_id    INTEGER NOT NULL,
  blocked_id INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (user_id, blocked_id)
);
"""

# 开发期邀请码：本地联调用。正式发布前用 ALUMNI_INVITE_CODES 覆盖或清空。
DEV_INVITE_CODES = ("HNU-2013", "HNU-2014", "HNU-2015")


def connect(db_path: str | Path) -> sqlite3.Connection:
    """打开连接并设置并发兜底参数。

    :param db_path: 数据库文件路径；父目录不存在时自动创建
    :return: 已配置 row_factory 的连接（调用方负责 close）
    """
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    # WAL：读写不互相阻塞；busy_timeout：偶发写锁时等待而不是直接抛 database is locked
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def ensure_schema(conn: sqlite3.Connection) -> None:
    """创建全部表与索引（幂等，重复调用不改动已有数据）。"""
    conn.executescript(SCHEMA)
    migrate(conn)
    conn.commit()


def migrate(conn: sqlite3.Connection) -> None:
    """老库补列：``CREATE TABLE IF NOT EXISTS`` 不会给已存在的表加字段，只能显式 ALTER。

    目前只有一条：``users.avatar``（T12 头像）。新增列一律按「先查 PRAGMA 再 ALTER」写，
    保证已有数据库（开发机上的 alumni_miniapp.db）升级后不报错、不丢数据。
    """
    columns = {row[1] for row in conn.execute("PRAGMA table_info(users)")}
    if "avatar" not in columns:
        conn.execute("ALTER TABLE users ADD COLUMN avatar TEXT")


def seed_invites(
    conn: sqlite3.Connection,
    codes: tuple[str, ...] = DEV_INVITE_CODES,
    *,
    max_uses: int = 3,
    expires_at: str | None = None,
) -> int:
    """幂等写入邀请码，重复启动不会重复插入也不会重置已用次数。

    :return: 本次实际新插入的条数
    """
    stamp = now()
    inserted = 0
    for code in codes:
        cur = conn.execute(
            "INSERT OR IGNORE INTO invites (code, max_uses, used, expires_at, created_at) "
            "VALUES (?,?,0,?,?)",
            (code, max_uses, expires_at, stamp),
        )
        inserted += cur.rowcount
    conn.commit()
    return inserted


def init_db(db_path: str | Path) -> None:
    """启动期初始化：建表 + 写开发邀请码。"""
    conn = connect(db_path)
    try:
        ensure_schema(conn)
        seed_invites(conn)
    finally:
        conn.close()


def connect_app(app) -> sqlite3.Connection:
    """按 ``app.state.db_path`` 打开连接。

    路由里统一走这里，避免每个 handler 各写一遍路径解析；
    不接收 FastAPI 的 Request 类型，保持本模块不依赖 Web 框架。
    """
    return connect(app.state.db_path)


@contextmanager
def session(app) -> Iterator[sqlite3.Connection]:
    """路由级连接上下文：进入时开连接，退出时关闭（异常也关）。"""
    conn = connect_app(app)
    try:
        yield conn
    finally:
        conn.close()


def default_db() -> Path:
    """默认库路径（供测试断言与启动日志使用）。"""
    return DEFAULT_DB
