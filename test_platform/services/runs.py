"""执行记录服务：建 run、查列表、查详情、查进度。

设计边界
--------
- 建 run 时一次性把待执行用例写进 `run_results`（status=waiting），
  这样"执行中"页面即使服务端还没开始跑也能展示完整清单；
- 只读查询全部走这里，执行器只负责更新状态，不重复实现查询逻辑。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime

import test_platform.judging as judging
from test_platform.config import MODE, now

RUN_PAGE_SIZE = 20


class RunNotFound(Exception):
    """执行记录不存在。"""


class NoCasesSelected(Exception):
    """没有可执行的用例。"""


def _elapsed_ms(started: str | None, finished: str | None) -> int:
    """计算耗时（毫秒）；未结束则按当前时间算，保证执行中页面能看到"已用时"。

    时间戳以字符串入库（``YYYY-mm-dd HH:MM:SS``），这里统一解析；
    结果为负时归零，避免时钟回拨把耗时显示成负数。
    """
    if not started:
        return 0
    start = datetime.strptime(started, "%Y-%m-%d %H:%M:%S")
    end = datetime.strptime(finished, "%Y-%m-%d %H:%M:%S") if finished else datetime.now()
    return max(0, int((end - start).total_seconds() * 1000))


def create_run(conn: sqlite3.Connection, case_ids: list[str], mode: str = MODE) -> int:
    """创建一次执行：过滤停用用例，按传入顺序建结果行。

    :param mode: ``offline``（回放决策）或 ``real``（真实模型决策）
    :raises NoCasesSelected: 没有任何启用用例
    """
    if mode not in ("offline", "real"):
        raise ValueError(f"未知执行模式：{mode}")
    wanted = [cid for cid in case_ids if cid]
    if not wanted:
        raise NoCasesSelected()
    placeholders = ",".join("?" for _ in wanted)
    rows = conn.execute(
        f"SELECT id FROM test_cases WHERE enabled = 1 AND id IN ({placeholders})", wanted
    ).fetchall()
    enabled = {row["id"] for row in rows}
    ordered = [cid for cid in wanted if cid in enabled]
    if not ordered:
        raise NoCasesSelected()

    cur = conn.execute(
        "INSERT INTO test_runs (status, mode, total) VALUES ('queued', ?, ?)",
        (mode, len(ordered)),
    )
    run_id = int(cur.lastrowid)
    for index, case_id in enumerate(ordered):
        conn.execute(
            "INSERT OR IGNORE INTO run_results (run_id, case_id, seq, status) VALUES (?,?,?, 'waiting')",
            (run_id, case_id, index),
        )
    conn.commit()
    return run_id


def list_runs(conn: sqlite3.Connection, page: int = 1, size: int = RUN_PAGE_SIZE) -> dict:
    """分页列出执行记录（最新在前）。"""
    total = conn.execute("SELECT COUNT(*) AS n FROM test_runs").fetchone()["n"]
    page = max(1, min(page, max(1, (total + size - 1) // size)))
    rows = conn.execute(
        "SELECT * FROM test_runs ORDER BY id DESC LIMIT ? OFFSET ?", (size, (page - 1) * size)
    ).fetchall()
    items = []
    for row in rows:
        data = dict(row)
        # 通过率以"用例维度"计算：total=0 时显示为 None，避免出现 0/0 的假 0%
        data["pass_rate"] = round(data["passed"] * 100 / data["total"]) if data["total"] else None
        data["elapsed_ms"] = _elapsed_ms(data["started_at"], data["finished_at"])
        items.append(data)
    return {"items": items, "total": total, "page": page, "pages": max(1, (total + size - 1) // size)}


def get_run(conn: sqlite3.Connection, run_id: int) -> dict:
    """取执行详情：聚合概览 + 逐条结果（含差异与建议）。

    :raises RunNotFound: run 不存在
    """
    run = conn.execute("SELECT * FROM test_runs WHERE id = ?", (run_id,)).fetchone()
    if run is None:
        raise RunNotFound(str(run_id))

    # LEFT JOIN：用例删除后历史结果仍在，名称用兜底文案
    rows = conn.execute(
        """SELECT r.*,
                  COALESCE(c.name, '（用例已删除）') AS name,
                  COALESCE(c.severity, '—') AS severity,
                  COALESCE(c.expected_tools, '[]') AS expected_tools,
                  COALESCE(c.category, '—') AS category,
                  COALESCE(c.input, '') AS input
           FROM run_results r LEFT JOIN test_cases c ON c.id = r.case_id
           WHERE r.run_id = ? ORDER BY r.seq ASC, r.case_id ASC""",
        (run_id,),
    ).fetchall()

    results = []
    for row in rows:
        trace = json.loads(row["tool_trace"] or "[]")
        expected = json.loads(row["expected_tools"] or "[]")
        evaluation = judging.evaluate(expected, trace, row["answer"])
        results.append(
            {
                "case_id": row["case_id"],
                "name": row["name"],
                "input": row["input"],
                "severity": row["severity"],
                "category": row["category"],
                "status": row["status"],
                "success": row["success"],
                "latency_ms": row["latency_ms"] or 0,
                "steps": row["steps"] or 0,
                "answer": row["answer"] or "",
                "stdout": row["stdout"] or "",
                "trace": trace,
                "expected_tools": expected,
                "diffs": evaluation["diffs"],
                "kinds": evaluation["kinds"],
                # 界面只显示中文标签；"missing" 这类内部代号留给导出与排查
                "kind_labels": [judging.KIND_LABELS.get(kind, kind) for kind in evaluation["kinds"]],
                "suggestion": judging.suggestion_for(evaluation["kinds"]),
            }
        )

    data = dict(run)
    data["elapsed_ms"] = _elapsed_ms(data["started_at"], data["finished_at"])
    data["results"] = results
    data["pass_rate"] = round(data["passed"] * 100 / data["total"]) if data["total"] else 0
    data["p0_failed"] = [item["case_id"] for item in results if item["severity"] == "P0" and item["success"] == 0]
    data["avg_ms"] = round(sum(item["latency_ms"] for item in results) / len(results)) if results else 0
    data["failed_count"] = sum(1 for item in results if item["success"] == 0)
    return data


def progress(conn: sqlite3.Connection, run_id: int) -> dict:
    """执行进度接口的数据源（只读，无副作用）。"""
    run = conn.execute("SELECT * FROM test_runs WHERE id = ?", (run_id,)).fetchone()
    if run is None:
        raise RunNotFound(str(run_id))
    counts = conn.execute(
        """SELECT SUM(CASE WHEN status IN ('passed','failed','error') THEN 1 ELSE 0 END) AS done,
                  SUM(CASE WHEN success = 1 THEN 1 ELSE 0 END) AS passed,
                  SUM(CASE WHEN success = 0 THEN 1 ELSE 0 END) AS failed
           FROM run_results WHERE run_id = ?""",
        (run_id,),
    ).fetchone()
    current = conn.execute(
        """SELECT r.case_id, COALESCE(c.name, '（用例已删除）') AS name
           FROM run_results r LEFT JOIN test_cases c ON c.id = r.case_id
           WHERE r.run_id = ? AND r.status = 'running' ORDER BY r.seq LIMIT 1""",
        (run_id,),
    ).fetchone()
    # P0 失败数与结果页口径一致：只算"用例仍存在且级别为 P0"的失败行，
    # 避免已删除用例（severity 兜底为 —）把 P0 门禁算错
    p0_failed = conn.execute(
        """SELECT COUNT(*) AS n FROM run_results r
           JOIN test_cases c ON c.id = r.case_id
           WHERE r.run_id = ? AND r.success = 0 AND c.severity = 'P0'""",
        (run_id,),
    ).fetchone()["n"]
    finished = run["finished_at"] is not None
    return {
        "id": run["id"],
        "status": run["status"],
        "mode": run["mode"],
        "total": run["total"],
        "done": counts["done"] or 0,
        "passed": counts["passed"] or 0,
        "failed": counts["failed"] or 0,
        "elapsed_ms": _elapsed_ms(run["started_at"], run["finished_at"]),
        "current": {"case_id": current["case_id"], "name": current["name"]} if current else None,
        "error": run["error"],
        "finished": finished,
        # 未结束一律给 None：客户端据此显示"进行中"，而不是一个假的 0%
        "pass_rate": (round(run["passed"] * 100 / run["total"]) if run["total"] else 0) if finished else None,
        "p0_failed": p0_failed,
        "current_case": current["name"] if current else None,
    }


def touch_started(conn: sqlite3.Connection, run_id: int) -> None:
    """标记开始执行（由执行器调用）。"""
    conn.execute("UPDATE test_runs SET status='running', started_at=? WHERE id=?", (now(), run_id))
    conn.commit()


def finish_run(conn: sqlite3.Connection, run_id: int, *, passed: int, failed: int, error: str | None = None) -> None:
    """写终态：有 error 视为环境异常，否则按失败数决定 passed/failed。"""
    if error:
        status = "error"
    else:
        status = "passed" if failed == 0 else "failed"
    conn.execute(
        "UPDATE test_runs SET status=?, passed=?, failed=?, error=?, finished_at=? WHERE id=?",
        (status, passed, failed, error, now(), run_id),
    )
    conn.commit()


__all__ = [
    "NoCasesSelected",
    "RUN_PAGE_SIZE",
    "RunNotFound",
    "create_run",
    "finish_run",
    "get_run",
    "list_runs",
    "progress",
    "touch_started",
]
