"""定时清理：证件原图 24h 物理删除、逻辑删除帖子满 6 个月后清理。

时间一律由调用方注入（``ts``），测试不依赖真实时钟也不 ``sleep``。
"""
from __future__ import annotations

import asyncio
import logging
import sqlite3
from pathlib import Path

from alumni_miniapp import db, storage
from alumni_miniapp.config import CERT_RETENTION_HOURS, now, ts_after

logger = logging.getLogger("alumni_miniapp.tasks")


def purge_certs(
    conn: sqlite3.Connection,
    *,
    ts: str | None = None,
    private_dir: str | Path | None = None,
) -> dict[str, int]:
    """删除提交超过 24 小时的证件原图，只清文件与路径，认证结论行保留。

    :return: ``{"purged": 处理条数}``
    """
    stamp = ts or now()
    deadline = ts_after(stamp, hours=-CERT_RETENTION_HOURS)
    rows = conn.execute(
        "SELECT id, cert_path FROM verifications WHERE cert_path IS NOT NULL AND submitted_at <= ?",
        (deadline,),
    ).fetchall()

    purged = 0
    for row in rows:
        try:
            storage.delete_cert(row["cert_path"], private_dir)
        except storage.CertRejected as exc:
            # 路径异常也不能把认证结论留在"证件未删"的状态里：照常置空并告警
            logger.warning("证件删除失败：verification=%s reason=%s", row["id"], exc)
        conn.execute(
            "UPDATE verifications SET cert_path = NULL, cert_deleted_at = ? WHERE id = ?",
            (stamp, row["id"]),
        )
        purged += 1
    conn.commit()
    if purged:
        logger.info("证件清理：%s 份 at=%s", purged, stamp)
    return {"purged": purged}


def purge_deleted_posts(conn: sqlite3.Connection, *, ts: str | None = None) -> int:
    """物理删除已过保留期的逻辑删除帖（保留期在删除时写入 ``purge_after``）。

    :return: 删除的帖子条数
    """
    stamp = ts or now()
    cursor = conn.execute(
        "DELETE FROM posts WHERE status = 'deleted' AND purge_after IS NOT NULL AND purge_after <= ?",
        (stamp,),
    )
    conn.commit()
    if cursor.rowcount:
        logger.info("帖子清理：%s 条 at=%s", cursor.rowcount, stamp)
    return cursor.rowcount


def run_purge(
    db_path: str | Path,
    private_dir: str | Path | None = None,
    *,
    ts: str | None = None,
) -> dict[str, int]:
    """跑一轮清理（启动时执行一次，之后每小时一次）。"""
    conn = db.connect(db_path)
    try:
        certs = purge_certs(conn, ts=ts, private_dir=private_dir)
        posts = purge_deleted_posts(conn, ts=ts)
    finally:
        conn.close()
    return {"purged_certs": certs["purged"], "purged_posts": posts}


async def purge_forever(  # pragma: no cover - 常驻循环，靠 run_purge 单测覆盖同一逻辑
    db_path: str | Path,
    private_dir: str | Path | None = None,
    *,
    interval_seconds: float = 3600,
) -> None:
    """每小时跑一次清理，直到进程退出（由 lifespan 负责取消）。"""
    while True:
        await asyncio.sleep(interval_seconds)
        await asyncio.to_thread(run_purge, db_path, private_dir)
