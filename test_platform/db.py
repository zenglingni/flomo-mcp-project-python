"""SQLite 访问层：连接参数、建表、幂等种子、残留任务清理。

设计边界
--------
- 只做"结构与初始数据"，不含业务查询（业务在 services/ 下）；
- 连接统一开启 WAL 与 busy_timeout，单写者模型的兜底；
- schema 用 CREATE TABLE IF NOT EXISTS，不引入迁移框架（3 张表，无版本演进需求）。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from test_platform.config import ROOT, now

SCHEMA = """
CREATE TABLE IF NOT EXISTS test_cases (
  id              TEXT PRIMARY KEY,
  name            TEXT NOT NULL,
  category        TEXT NOT NULL,
  severity        TEXT NOT NULL DEFAULT 'P1',
  input           TEXT NOT NULL,
  expected_output TEXT NOT NULL,
  expected_tools  TEXT NOT NULL DEFAULT '[]',
  max_steps       INTEGER NOT NULL DEFAULT 5,
  enabled         INTEGER NOT NULL DEFAULT 1,
  created_at      TEXT NOT NULL,
  updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cases_updated ON test_cases(updated_at DESC, id);

CREATE TABLE IF NOT EXISTS test_runs (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  status      TEXT NOT NULL,
  mode        TEXT NOT NULL DEFAULT 'offline',
  total       INTEGER NOT NULL DEFAULT 0,
  passed      INTEGER NOT NULL DEFAULT 0,
  failed      INTEGER NOT NULL DEFAULT 0,
  error       TEXT,
  started_at  TEXT,
  finished_at TEXT
);

CREATE TABLE IF NOT EXISTS run_results (
  run_id     INTEGER NOT NULL,
  case_id    TEXT    NOT NULL,
  seq        INTEGER NOT NULL DEFAULT 0,
  status     TEXT    NOT NULL DEFAULT 'waiting',
  success    INTEGER,
  latency_ms INTEGER,
  steps      INTEGER,
  answer     TEXT,
  tool_trace TEXT,
  stdout     TEXT,
  PRIMARY KEY (run_id, case_id)
);
CREATE INDEX IF NOT EXISTS idx_results_status ON run_results(run_id, status);
"""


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
    """创建全部表与索引（幂等）。"""
    conn.executescript(SCHEMA)
    conn.commit()


def seed_cases(conn: sqlite3.Connection) -> int:
    """从既有评测资产导入用例作为种子数据。

    数据源是 ``deepeval_test.cases.CASES``——它只依赖标准库 dataclasses，
    因此在**未安装 deepeval** 的环境中也能导入（平台运行时不装 dev 依赖）。
    使用 INSERT OR IGNORE 保证重复启动不会重复插入，也不会覆盖用户改过的内容。

    :return: 本次实际新插入的条数
    """
    from deepeval_test.cases import CASES

    stamp = now()
    inserted = 0
    for case in CASES:
        cur = conn.execute(
            """INSERT OR IGNORE INTO test_cases
               (id, name, category, severity, input, expected_output,
                expected_tools, max_steps, enabled, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,1,?,?)""",
            (
                case.id,
                case.name,
                case.category,
                case.severity,
                case.input,
                case.expected_output,
                json.dumps(list(case.expected_tools), ensure_ascii=False),
                case.max_steps,
                stamp,
                stamp,
            ),
        )
        inserted += cur.rowcount
    conn.commit()
    return inserted


def mark_interrupted(conn: sqlite3.Connection) -> int:
    """把进程重启后残留的未完成任务标记为异常。

    :return: 被标记的 run 数量
    """
    rows = conn.execute(
        "SELECT id FROM test_runs WHERE status IN ('queued','running')"
    ).fetchall()
    if not rows:
        return 0
    ids = [row["id"] for row in rows]
    marks = ",".join("?" for _ in ids)
    conn.execute(
        f"UPDATE test_runs SET status='error', error=?, finished_at=? WHERE id IN ({marks})",
        ["服务重启导致中断", now(), *ids],
    )
    conn.execute(
        f"UPDATE run_results SET status='error' WHERE run_id IN ({marks}) "
        "AND status IN ('waiting','running')",
        ids,
    )
    conn.commit()
    return len(ids)


__all__ = ["SCHEMA", "connect", "ensure_schema", "mark_interrupted", "seed_cases", "ROOT"]
