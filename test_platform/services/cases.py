"""用例服务：CRUD、搜索过滤、唯一性、引用保护、复制与停用。

设计边界
--------
- 本模块是 `test_cases` 的唯一写入点，路由层不得直接写表；
- 抛出的异常带明确语义，由路由层转成 409/404 或表单错误；
- 分页排序固定 ``updated_at DESC, id ASC``，保证翻页不跳行。
"""
from __future__ import annotations

import json
import sqlite3

from test_platform.config import now
from test_platform.models import CaseIn

PAGE_SIZE = 50


class DuplicateCaseId(Exception):
    """用例编号已存在。"""


class CaseNotFound(Exception):
    """用例不存在。"""


def _row_to_dict(row: sqlite3.Row) -> dict:
    """把行转成模板友好的字典，顺带解析 expected_tools。"""
    data = dict(row)
    try:
        data["expected_tools"] = json.loads(data.get("expected_tools") or "[]")
    except json.JSONDecodeError:
        data["expected_tools"] = []
    return data


def list_cases(
    conn: sqlite3.Connection,
    *,
    q: str = "",
    category: str = "",
    level: str = "",
    page: int = 1,
    size: int = PAGE_SIZE,
) -> dict:
    """按条件分页查询。

    :return: ``{"items": [...], "total": n, "page": p, "pages": k, "size": s}``
    """
    where, params = ["1=1"], []
    if q:
        where.append("(name LIKE ? OR input LIKE ?)")
        params += [f"%{q}%", f"%{q}%"]
    if category:
        where.append("category = ?")
        params.append(category)
    if level:
        where.append("severity = ?")
        params.append(level)
    clause = " AND ".join(where)

    total = conn.execute(f"SELECT COUNT(*) AS n FROM test_cases WHERE {clause}", params).fetchone()["n"]
    page = max(1, min(page, max(1, (total + size - 1) // size)))
    rows = conn.execute(
        f"SELECT * FROM test_cases WHERE {clause} ORDER BY updated_at DESC, id ASC LIMIT ? OFFSET ?",
        [*params, size, (page - 1) * size],
    ).fetchall()
    return {
        "items": [_row_to_dict(row) for row in rows],
        "total": total,
        "page": page,
        "pages": max(1, (total + size - 1) // size),
        "size": size,
    }


def summary(conn: sqlite3.Connection) -> dict:
    """列表页顶部计数：总数、启用数、P0 数。"""
    row = conn.execute(
        """SELECT COUNT(*) AS total,
                  SUM(CASE WHEN enabled = 1 THEN 1 ELSE 0 END) AS enabled,
                  SUM(CASE WHEN severity = 'P0' THEN 1 ELSE 0 END) AS p0
           FROM test_cases"""
    ).fetchone()
    return {"total": row["total"] or 0, "enabled": row["enabled"] or 0, "p0": row["p0"] or 0}


def get_case(conn: sqlite3.Connection, case_id: str) -> dict:
    """取单条用例，不存在抛 :class:`CaseNotFound`。"""
    row = conn.execute("SELECT * FROM test_cases WHERE id = ?", (case_id,)).fetchone()
    if row is None:
        raise CaseNotFound(case_id)
    return _row_to_dict(row)


def create_case(conn: sqlite3.Connection, data: CaseIn) -> str:
    """新建用例；编号重复抛 :class:`DuplicateCaseId`。"""
    exists = conn.execute("SELECT 1 FROM test_cases WHERE id = ?", (data.id,)).fetchone()
    if exists:
        raise DuplicateCaseId(data.id)
    stamp = now()
    conn.execute(
        """INSERT INTO test_cases
           (id, name, category, severity, input, expected_output, expected_tools,
            max_steps, enabled, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (
            data.id,
            data.name,
            data.category,
            data.severity,
            data.input,
            data.expected_output,
            json.dumps(data.expected_tools, ensure_ascii=False),
            data.max_steps,
            1 if data.enabled else 0,
            stamp,
            stamp,
        ),
    )
    conn.commit()
    return data.id


def update_case(conn: sqlite3.Connection, case_id: str, data: CaseIn) -> None:
    """更新用例；允许改编号，但新编号不能与他人冲突。"""
    if conn.execute("SELECT 1 FROM test_cases WHERE id = ?", (case_id,)).fetchone() is None:
        raise CaseNotFound(case_id)
    if data.id != case_id:
        clash = conn.execute("SELECT 1 FROM test_cases WHERE id = ?", (data.id,)).fetchone()
        if clash:
            raise DuplicateCaseId(data.id)
        # 历史结果跟着编号走：先改引用再改主键，避免出现孤儿结果
        conn.execute("UPDATE run_results SET case_id = ? WHERE case_id = ?", (data.id, case_id))
    conn.execute(
        """UPDATE test_cases
           SET id=?, name=?, category=?, severity=?, input=?, expected_output=?,
               expected_tools=?, max_steps=?, enabled=?, updated_at=?
           WHERE id=?""",
        (
            data.id,
            data.name,
            data.category,
            data.severity,
            data.input,
            data.expected_output,
            json.dumps(data.expected_tools, ensure_ascii=False),
            data.max_steps,
            1 if data.enabled else 0,
            now(),
            case_id,
        ),
    )
    conn.commit()


def delete_case(conn: sqlite3.Connection, case_id: str) -> None:
    """删除用例。

    只删用例定义，**不动历史执行结果**：``run_results`` 里的行继续保留，
    详情页对缺失的用例显示「（用例已删除）」，因此历史仍可追溯。
    """
    if conn.execute("SELECT 1 FROM test_cases WHERE id = ?", (case_id,)).fetchone() is None:
        raise CaseNotFound(case_id)
    conn.execute("DELETE FROM test_cases WHERE id = ?", (case_id,))
    conn.commit()


def duplicate_case(conn: sqlite3.Connection, case_id: str) -> str:
    """复制为新用例，返回新编号；冲突时追加序号。"""
    source = get_case(conn, case_id)
    base = f"{case_id}-COPY"[:20]
    candidate, index = base, 1
    while conn.execute("SELECT 1 FROM test_cases WHERE id = ?", (candidate,)).fetchone():
        index += 1
        candidate = f"{base}{index}"[:20]
    data = CaseIn(
        id=candidate,
        name=f"{source['name']}（副本）"[:60],
        category=source["category"],
        severity=source["severity"],
        input=source["input"],
        expected_output=source["expected_output"],
        expected_tools=source["expected_tools"],
        max_steps=source["max_steps"],
        enabled=bool(source["enabled"]),
    )
    return create_case(conn, data)


def set_enabled(conn: sqlite3.Connection, case_id: str, enabled: bool) -> None:
    """启用/停用；停用后不参与批量执行，但历史结果保留。"""
    if conn.execute("SELECT 1 FROM test_cases WHERE id = ?", (case_id,)).fetchone() is None:
        raise CaseNotFound(case_id)
    conn.execute(
        "UPDATE test_cases SET enabled = ?, updated_at = ? WHERE id = ?",
        (1 if enabled else 0, now(), case_id),
    )
    conn.commit()


__all__ = [
    "CaseNotFound",
    "DuplicateCaseId",
    "PAGE_SIZE",
    "create_case",
    "delete_case",
    "duplicate_case",
    "get_case",
    "list_cases",
    "set_enabled",
    "summary",
    "update_case",
]
