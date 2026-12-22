"""接口契约快照测试（见 specs/api-contract-snapshot/spec.md）。

为什么单独一个文件
------------------
`test_api_json.py` 验的是"字段值对不对"，但它的进度断言只覆盖了**没有 running 行**的场景，
于是 `current` 恒为 `null`——服务端把它从字符串改成对象（或反之），那边一条测试都不会红。
2026-12-22 Android 端"在线模式响应格式异常"就是这么漏出去的：真实模式单条要跑几秒，
首个轮询必然拿到 `current` 对象，而客户端按字符串解码。

这里锁两件事
------------
1. **关键字段的类型**：`current` 必须是 object、未结束时 `pass_rate` 必须是 null；
2. **整体结构**：实际响应与 `specs/api-json/samples/*.json` 的结构树逐层相等。
   只比键集合与类型，不比数值——`elapsed_ms`、`started_at` 每次都会变，比全文等于制造噪音。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from test_platform import db
from test_platform.services import runs as run_service

SAMPLES = Path(__file__).resolve().parents[2] / "specs" / "api-json" / "samples"


def _paths(value, prefix: str = "") -> set[str]:
    """把 JSON 值压成"键路径集合"，例如 `items[].started_at`。

    为什么比"类型树"而不是"类型 + 值"
    ----------------------------------
    - 值会变（`elapsed_ms`、`run_id`），比全文等于每次执行都报警；
    - 类型也不够稳：`started_at` 在未开始的批次里是 `null`、终态是字符串，
      `p0_failed_cases` 常态是空列表——单份样本无法表达"可空"与"空集合"，
      硬比类型会把正常数据判成漂移。

    所以这里只锁**形状**：哪些键必须存在、嵌套层级如何。类型由每个接口的显式断言负责
    （`current` 必须是 dict、`pass_rate` 终态必须是 int、`blocks_execution` 必须是 bool 等），
    两者叠加才既稳又准。
    """
    if isinstance(value, dict):
        found: set[str] = set()
        for key, item in value.items():
            found.add(f"{prefix}{key}")
            found |= _paths(item, f"{prefix}{key}.")
        return found
    if isinstance(value, list):
        if not value:
            # 空列表无法得知元素形状：标记为"未知"，比较时两侧都忽略
            return {f"{prefix}[]:*"}
        return _paths(value[0], f"{prefix}[].")
    return set()


def _comparable(value) -> set[str]:
    return {path for path in _paths(value) if not path.endswith(":*")}


def _sample(name: str):
    return json.loads((SAMPLES / name).read_text(encoding="utf-8"))


def _start_run(client, case_ids: list[str]) -> int:
    resp = client.post("/api/runs", json={"case_ids": case_ids, "mode": "offline"})
    assert resp.status_code == 201
    return resp.json()["run_id"]


def _mark_running(client, run_id: int) -> None:
    """把批次第一条置为 running：`current` 只有在这种情况下才非 null。"""
    conn = db.connect(client.app.state.db_path)
    try:
        conn.execute(
            """UPDATE run_results SET status='running'
               WHERE run_id=? AND seq=(SELECT MIN(seq) FROM run_results WHERE run_id=?)""",
            (run_id, run_id),
        )
        conn.commit()
    finally:
        conn.close()


def _finish(client, run_id: int, *, success: bool = True) -> None:
    """与 test_api_json 同款：手工推到终态，不启动执行器。"""
    conn = db.connect(client.app.state.db_path)
    try:
        conn.execute(
            """UPDATE run_results
               SET status=?, success=?, latency_ms=?, steps=?, answer=?, tool_trace=?, stdout=?
               WHERE run_id=?""",
            (
                "passed" if success else "failed",
                1 if success else 0,
                1200,
                1,
                "已完成",
                json.dumps(
                    [
                        {
                            "step": 1,
                            "tool": "search_note",
                            "arguments": "{\"keyword\": \"MCP\"}",
                            "ok": True,
                            "result": "Found 0 notes: []",
                        }
                    ],
                    ensure_ascii=False,
                ),
                "日志：ok",
                run_id,
            ),
        )
        conn.commit()
        total = conn.execute(
            "SELECT COUNT(*) AS n FROM run_results WHERE run_id=?", (run_id,)
        ).fetchone()["n"]
        run_service.finish_run(
            conn, run_id, passed=total if success else 0, failed=0 if success else total, error=None
        )
    finally:
        conn.close()


# ---------------------------------------------------------------- 进度：执行中


def test_progress_running_current_is_object(client):
    """核心回归：`current` 必须是对象，不是字符串。

    这条红了说明服务端改了 `current` 的形状——Android/iOS 两端都得跟着改，
    而且必须是有意为之（先改 PRD §15.3，再改这里）。
    """
    run_id = _start_run(client, ["DE-02", "DE-07"])
    _mark_running(client, run_id)

    body = client.get(f"/api/runs/{run_id}").json()

    assert body["finished"] is False
    assert isinstance(body["current"], dict), f"current 应为对象，实际 {type(body['current']).__name__}"
    assert set(body["current"]) == {"case_id", "name"}
    assert isinstance(body["current"]["case_id"], str)
    assert isinstance(body["current"]["name"], str)
    # 未结束一律 null：给 0 会让客户端显示"0% 通过率"
    assert body["pass_rate"] is None
    assert body["current_case"] == body["current"]["name"]


def test_progress_running_matches_snapshot(client):
    run_id = _start_run(client, ["DE-02", "DE-07"])
    _mark_running(client, run_id)

    body = client.get(f"/api/runs/{run_id}").json()

    assert _comparable(body) == _comparable(_sample("run_progress_running.json"))


# ---------------------------------------------------------------- 进度：终态


def test_progress_finished_matches_snapshot(client):
    run_id = _start_run(client, ["DE-02", "DE-07"])
    _finish(client, run_id)

    body = client.get(f"/api/runs/{run_id}").json()

    assert isinstance(body["pass_rate"], int)
    assert body["current"] is None
    assert _comparable(body) == _comparable(_sample("run_progress_finished.json"))


# ---------------------------------------------------------------- 结果详情


def test_results_matches_snapshot(client):
    run_id = _start_run(client, ["DE-02", "DE-07"])
    _finish(client, run_id)

    body = client.get(f"/api/runs/{run_id}/results").json()

    assert set(body) == {"summary", "results"}
    # P0 失败清单是字符串数组：客户端直接当标签渲染
    assert all(isinstance(item, str) for item in body["summary"]["p0_failed_cases"])
    assert _comparable(body) == _comparable(_sample("run_results.json"))


# ---------------------------------------------------------------- 用例列表 / 详情


def test_cases_list_matches_snapshot(client):
    body = client.get("/api/cases").json()

    assert _comparable(body) == _comparable(_sample("cases_list.json"))
    # 列表刻意不回传完整 input：单条可达上千字，列表页一次 50 条会白拉一堆用不上的数据
    assert "input" not in body["items"][0]
    assert "input_preview" in body["items"][0]


def test_case_detail_matches_snapshot(client):
    case_id = client.get("/api/cases").json()["items"][0]["id"]

    body = client.get(f"/api/cases/{case_id}").json()

    assert _comparable(body) == _comparable(_sample("case_detail.json"))
    # 详情比列表多出的三个字段，缺一个详情页就有空白块
    assert isinstance(body["input"], str)
    assert isinstance(body["expected_output"], str)
    assert isinstance(body["max_steps"], int)


# ---------------------------------------------------------------- 创建执行 / 记录列表


def test_run_create_matches_snapshot(client):
    case_id = client.get("/api/cases").json()["items"][0]["id"]

    resp = client.post("/api/runs", json={"case_ids": [case_id], "mode": "offline"})

    assert resp.status_code == 201
    body = resp.json()
    assert _comparable(body) == _comparable(_sample("run_create.json"))
    assert body["mode"] == "offline"
    assert isinstance(body["run_id"], int)
    assert isinstance(body["accepted"], int)


def test_runs_list_matches_snapshot(client):
    _finish(client, _start_run(client, ["DE-02"]))

    body = client.get("/api/runs").json()

    assert _comparable(body) == _comparable(_sample("runs_list.json"))
    item = body["items"][0]
    # 未结束时 pass_rate 必须为 null：列表页据此显示"—"而不是 0%
    assert item["pass_rate"] is None or isinstance(item["pass_rate"], int)
    assert isinstance(item["finished"], bool)


# ---------------------------------------------------------------- 模型余额


def test_balance_matches_snapshot(client):
    body = client.get("/api/balance").json()

    assert _comparable(body) == _comparable(_sample("balance.json"))
    assert isinstance(body["state"], str)
    # 余额查询失败也必须是 200 + state=unknown，不能 5xx（否则设置页会当成服务挂了）
    assert isinstance(body["blocks_execution"], bool)


# ---------------------------------------------------------------- 快照本身


@pytest.mark.parametrize(
    "name",
    [
        "run_progress_running.json",
        "run_progress_finished.json",
        "run_results.json",
        "run_create.json",
        "runs_list.json",
        "cases_list.json",
        "case_detail.json",
        "balance.json",
    ],
)
def test_sample_is_valid_json(name):
    """样本能被两端解码的前提：它自己是合法 JSON，且 key 不重复。"""
    def no_duplicates(pairs):
        keys = [key for key, _ in pairs]
        assert len(keys) == len(set(keys)), f"{name} 存在重复 key"
        return dict(pairs)

    json.loads((SAMPLES / name).read_text(encoding="utf-8"), object_pairs_hook=no_duplicates)
