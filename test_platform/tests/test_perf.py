"""M3：性能与质量收口。

阈值来自 PRD §9：列表页 1000 条数据下 P95 < 2s（接口 < 300ms），详情页 < 500ms。
这里用本机顺序请求测量，取三次中位数，避免单次抖动导致假失败。
"""
from __future__ import annotations

import time

from fastapi.testclient import TestClient

from test_platform import db


def seed_many_cases(db_path, total: int = 1000) -> None:
    """直接批量插入，避免走 1000 次表单校验（测的是查询性能，不是写入性能）。"""
    conn = db.connect(db_path)
    stamp = "2026-12-22 10:00:00"
    rows = [
        (
            f"PF-{index:04d}",
            f"压测用例 {index}",
            "核心功能",
            "P1",
            "帮我搜索关键词「MCP」的笔记",
            "返回 1 条笔记",
            '["search_note"]',
            5,
            1,
            stamp,
            stamp,
        )
        for index in range(total)
    ]
    conn.executemany(
        """INSERT OR IGNORE INTO test_cases
           (id,name,category,severity,input,expected_output,expected_tools,max_steps,enabled,created_at,updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        rows,
    )
    conn.commit()
    conn.close()


def measure(client: TestClient, url: str, rounds: int = 3) -> float:
    costs = []
    for _ in range(rounds):
        started = time.perf_counter()
        resp = client.get(url)
        costs.append((time.perf_counter() - started) * 1000)
        assert resp.status_code == 200
    return sorted(costs)[len(costs) // 2]


def test_list_1000_cases_under_300ms(client: TestClient, db_path):
    seed_many_cases(db_path)
    cost = measure(client, "/cases")
    assert cost < 300, f"列表页耗时 {cost:.0f}ms，超过 300ms 阈值"


def test_list_pagination_stays_fast(client: TestClient, db_path):
    seed_many_cases(db_path)
    cost = measure(client, "/cases?page=20")
    assert cost < 300, f"第 20 页耗时 {cost:.0f}ms"


def test_search_under_300ms(client: TestClient, db_path):
    seed_many_cases(db_path)
    cost = measure(client, "/cases?q=MCP")
    assert cost < 300, f"搜索耗时 {cost:.0f}ms"


def test_detail_under_500ms(client: TestClient, db_path):
    conn = db.connect(db_path)
    conn.execute("INSERT INTO test_runs (status, mode, total) VALUES ('passed','offline',1)")
    conn.execute(
        "INSERT INTO run_results (run_id, case_id, seq, status, success, latency_ms, steps, answer, tool_trace) "
        "VALUES (1,'DE-01',0,'passed',1,900,2,'ok','[{\"tool\":\"search_note\"}]')"
    )
    conn.commit()
    conn.close()
    cost = measure(client, "/runs/1")
    assert cost < 500, f"详情页耗时 {cost:.0f}ms"
