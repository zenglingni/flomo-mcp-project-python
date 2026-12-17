"""规则化评分：把一条用例的执行证据折算成可判定的 0/1 指标。

设计原则：
1. 只用确定性规则，不引入第二个模型做裁判，避免"用被测对象评估被测对象"；
2. 每个指标单独可解释，报告里能定位到"工具错、参数错、答非所问、超预算"中的哪一类；
3. 期望值全部来自用例声明（JSONL），不在代码里硬编码用例语义。
"""

from __future__ import annotations

import json
import os
from typing import Any

BUDGET_SCALE_ENV = "EVALSCOPE_BUDGET_SCALE"
"""延迟预算的缩放倍率环境变量。

用例里的 latency_budget_ms 是按本机实测标定的（P95 的 2 倍）。CI 容器往往更慢，
用这个变量整体放大预算，而不是在数据集里为每台机器维护一份阈值——
否则"改基线"会散落成多处数字，无法判断某次失败是性能退化还是机器变慢。
"""


def budget_scale() -> float:
    """读取预算缩放倍率。

    :return: 正浮点数，未设置时为 1.0
    :raises ValueError: 变量存在但不是正数——宁可拒绝执行，也不静默按 1.0 跑出错误口径
    """
    raw = os.getenv(BUDGET_SCALE_ENV)
    if raw is None or not raw.strip():
        return 1.0
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{BUDGET_SCALE_ENV} 必须是数字，当前值为 {raw!r}") from exc
    if not value > 0:
        raise ValueError(f"{BUDGET_SCALE_ENV} 必须大于 0，当前值为 {raw!r}")
    return value


def scale_budget(budget_ms: int, scale: float) -> int:
    """按倍率放大预算，并保证至少 1ms（避免缩放后出现 0 被当作"未采集到耗时"）。"""
    return max(1, int(round(budget_ms * scale)))


METRIC_NAMES = (
    "task_pass",
    "tool_sequence_match",
    "param_match",
    "answer_match",
    "tool_error_policy",
    "latency_within_budget",
    "final_answer_present",
    "concurrency_consistent",
)
"""八个指标的口径见 score_run；task_pass 是其余各项全通过的综合判定。

concurrency_consistent 只在并发用例（concurrent_times>1）上产出，
聚合器按指标名收集，缺失该指标的样本不参与它的均值计算。
"""


def _parse_args(raw: Any) -> dict[str, Any]:
    """工具参数在轨迹里是 JSON 字符串，解析失败时保留原文供报告展示。"""
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw or "{}")
    except (json.JSONDecodeError, TypeError):
        return {"_raw": raw}
    return parsed if isinstance(parsed, dict) else {"_raw": parsed}


def _check_params(expected: dict[str, dict[str, Any]], trace: list[dict[str, Any]]) -> list[str]:
    """逐工具比对期望参数；只要同名工具存在一次完全匹配即视为该工具通过。

    为什么不比对"全部调用"：多步用例里同一工具可能被重试，重试成功不应判失败。
    """
    problems: list[str] = []
    for tool, expected_args in expected.items():
        calls = [item for item in trace if item.get("tool") == tool]
        if not calls:
            problems.append(f"缺少工具调用 {tool}")
            continue
        if not expected_args:
            continue
        matched = any(
            all(_parse_args(call.get("arguments")).get(key) == value for key, value in expected_args.items())
            for call in calls
        )
        if not matched:
            actual = [_parse_args(call.get("arguments")) for call in calls]
            problems.append(f"{tool} 参数不匹配：期望 {expected_args}，实际 {actual}")
    return problems


def score_run(case: dict[str, Any], run: dict[str, Any]) -> dict[str, Any]:
    """计算一条用例的全部指标。

    指标口径（全部为 0/1，便于聚合与门禁）：
    - tool_sequence_match：实际工具名序列与期望完全一致（空期望 = 不得调用工具）
    - param_match：每个期望工具都出现过，且至少一次调用带上了期望参数
    - answer_match：回答命中任一期望片段，且未命中任何禁止片段
    - tool_error_policy：按用例声明的错误预期判定——
      声明 expect_tool_error 的用例必须真的出现失败调用（否则说明失败没有被暴露），
      其余用例不得出现失败调用
    - latency_within_budget：端到端耗时不超过该用例的预算
    - final_answer_present：回答存在性与用例预期一致——
      默认要求"有回答"，声明 expect_no_answer 的降级用例则要求"没有回答"
    - concurrency_consistent：并发用例要求 N 路回答与工具序列完全一致（非并发用例不产出）

    :return: {"metrics": {...}, "detail": {...}}，detail 直接进入报告用于定位失败
    """
    expected_tools = [str(name) for name in case.get("expected_tools") or []]
    actual_tools = [str(name) for name in run.get("tools") or []]
    trace = run.get("trace") or []
    answer = str(run.get("answer") or "")
    latency_ms = int(run.get("latency_ms") or 0)
    budget_ms = int(case.get("latency_budget_ms") or 8000)

    tool_sequence_match = 1.0 if actual_tools == expected_tools else 0.0

    param_problems = _check_params(case.get("expected_params") or {}, trace)
    param_match = 0.0 if param_problems else 1.0

    expected_any = [str(item) for item in case.get("expected_answer_any") or []]
    forbidden = [str(item) for item in case.get("must_not_contain") or []]
    missing_any = bool(expected_any) and not any(item in answer for item in expected_any)
    forbidden_hits = [item for item in forbidden if item in answer]
    answer_match = 0.0 if (missing_any or forbidden_hits) else 1.0

    failed_calls = [item for item in trace if not item.get("ok", True)]
    expect_tool_error = bool(case.get("expect_tool_error"))
    if expect_tool_error:
        tool_error_policy = 1.0 if failed_calls else 0.0
    else:
        tool_error_policy = 1.0 if not failed_calls else 0.0

    latency_within_budget = 1.0 if 0 < latency_ms <= budget_ms else 0.0

    # 降级用例（步数预算被砍断）的正确行为恰恰是"没有最终回答"，
    # 因此这里判定的是"存在性是否符合预期"，而不是"是否一定给出了回答"。
    expect_no_answer = bool(case.get("expect_no_answer"))
    has_answer = bool(answer.strip())
    final_answer_present = 1.0 if has_answer != expect_no_answer else 0.0

    metrics = {
        "tool_sequence_match": tool_sequence_match,
        "param_match": param_match,
        "answer_match": answer_match,
        "tool_error_policy": tool_error_policy,
        "latency_within_budget": latency_within_budget,
        "final_answer_present": final_answer_present,
    }
    detail = {
        "expected_tools": expected_tools,
        "actual_tools": actual_tools,
        "tool_sequence_ok": bool(tool_sequence_match),
        "param_problems": param_problems,
        "missing_answer_fragment": expected_any if missing_any else [],
        "forbidden_fragment_hits": forbidden_hits,
        "failed_tool_calls": [
            {"tool": item.get("tool"), "result": str(item.get("result"))[:200]} for item in failed_calls
        ],
        "latency_ms": latency_ms,
        "latency_budget_ms": budget_ms,
        "steps": int(run.get("steps") or 0),
        "max_steps": int(case.get("max_steps") or 5),
        "expect_no_answer": expect_no_answer,
    }

    consecutive_times = int(case.get("concurrent_times") or 1)
    if consecutive_times > 1:
        parallel = run.get("parallel") or {}
        metrics["concurrency_consistent"] = 1.0 if parallel.get("consistent") else 0.0
        detail["concurrency"] = {
            "times": consecutive_times,
            "consistent": bool(parallel.get("consistent")),
            "answers": parallel.get("answers"),
            "tool_sequences": parallel.get("tool_sequences"),
            "db_size": parallel.get("db_size"),
        }

    # 综合判定放在最后算，保证它是其余各项的纯函数
    metrics["task_pass"] = 1.0 if all(value == 1.0 for value in metrics.values()) else 0.0
    return {"metrics": metrics, "detail": detail}


def explain(case: dict[str, Any], scored: dict[str, Any]) -> str:
    """把失败原因压成一行可读文本，写入 EvalScope 的 reviews 记录。"""
    detail = scored["detail"]
    reasons: list[str] = []
    if not detail["tool_sequence_ok"]:
        reasons.append(f"工具序列期望 {detail['expected_tools']}，实际 {detail['actual_tools']}")
    reasons.extend(detail["param_problems"])
    if detail["missing_answer_fragment"]:
        reasons.append(f"回答未包含期望片段 {detail['missing_answer_fragment']}")
    if detail["forbidden_fragment_hits"]:
        reasons.append(f"回答出现禁止片段 {detail['forbidden_fragment_hits']}")
    if not detail["latency_ms"]:
        reasons.append("未采集到耗时数据")
    elif detail["latency_ms"] > detail["latency_budget_ms"]:
        reasons.append(f"耗时 {detail['latency_ms']}ms 超出预算 {detail['latency_budget_ms']}ms")
    if scored["metrics"]["final_answer_present"] != 1.0:
        if detail.get("expect_no_answer"):
            reasons.append("用例要求步数耗尽后终止，但 Agent 给出了回答")
        else:
            reasons.append("未产出最终回答（可能跑满步数或模型调用中断）")
    concurrency = detail.get("concurrency")
    if concurrency and not concurrency["consistent"]:
        reasons.append(f"并发 {concurrency['times']} 路结果不一致：{concurrency['answers']}")
    if case.get("expect_tool_error") and not detail["failed_tool_calls"]:
        reasons.append("用例要求工具暴露失败，但轨迹中未出现失败调用")
    if not case.get("expect_tool_error") and detail["failed_tool_calls"]:
        reasons.append(f"出现非预期工具失败 {detail['failed_tool_calls']}")
    return f"[{case.get('case_id')}] " + ("；".join(reasons) if reasons else "全部指标通过")
