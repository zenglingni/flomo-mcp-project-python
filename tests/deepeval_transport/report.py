"""报告生成：把场景观测、DeepEval 指标结果、覆盖度汇总成 Markdown + JSON。

为什么同时产出两种格式
----------------------
- Markdown：给人看，结论先行、失败可定位；
- JSON：给机器看，便于后续接入门禁、趋势对比或上传制品。

统计口径一律写在报告里（样本量、单位、来源），避免"数字好看但不知道从哪来"。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .cases import CATEGORIES, SCENARIOS
from .runner import Observation


def percentile(values: Sequence[float], ratio: float) -> float:
    """计算分位数（线性插值）。

    样本量只有几十条，用"最近秩"会在小样本上跳变明显，
    线性插值更能反映真实分布，且与常见 APM 工具口径一致。
    """
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * ratio
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def _metric_rows(result: Any) -> List[Dict[str, Any]]:
    """从 DeepEval 的 EvaluationResult 抽取每用例每指标的结果。

    直接读 `metrics_data` 而不是重新计算：报告必须反映"DeepEval 实际判定"，
    否则自检与门禁会各说各话。
    """
    rows: List[Dict[str, Any]] = []
    for test_result in getattr(result, "test_results", []) or []:
        case_input = getattr(test_result, "input", "")
        for metric_data in getattr(test_result, "metrics_data", []) or []:
            rows.append(
                {
                    "case": case_input,
                    "metric": getattr(metric_data, "name", "?"),
                    "score": float(getattr(metric_data, "score", 0.0) or 0.0),
                    "success": bool(getattr(metric_data, "success", False)),
                    "threshold": float(getattr(metric_data, "threshold", 1.0) or 1.0),
                    "reason": getattr(metric_data, "reason", "") or "",
                }
            )
    return rows


def build_payload(
    observations: List[Observation],
    result: Any,
    self_checks: List[Dict[str, Any]],
    coverage: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """汇总全部数据为报告载荷。"""
    durations = [item.duration_ms for item in observations]
    passed = [item for item in observations if item.passed]
    boundary = [
        item for item in observations if next(s for s in SCENARIOS if s.scenario_id == item.scenario_id).boundary
    ]

    by_category: Dict[str, Dict[str, Any]] = {}
    for item in observations:
        bucket = by_category.setdefault(item.category, {"total": 0, "passed": 0, "label": CATEGORIES[item.category]})
        bucket["total"] += 1
        bucket["passed"] += 1 if item.passed else 0
    for bucket in by_category.values():
        bucket["rate"] = bucket["passed"] / bucket["total"] if bucket["total"] else 0.0

    perf = next((item for item in observations if item.scenario_id == "PERF-01"), None)
    perf_extra = perf.extra if perf else {}
    injected = [item for item in observations if item.category in {"error", "retry"}]
    injected_expected = [item for item in injected if item.passed]

    metric_rows = _metric_rows(result)
    applicable = [row for row in metric_rows if not row["reason"].startswith("不适用")]
    metric_pass = [row for row in applicable if row["success"]]

    failures = [
        {
            "scenario_id": item.scenario_id,
            "category": item.category,
            "detail": item.detail,
            "extra": item.extra,
            "reason": next(
                (row["reason"] for row in metric_rows if item.scenario_id in row["case"] and not row["success"]), ""
            ),
        }
        for item in observations
        if not item.passed
    ]

    return {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "summary": {
            "scenarios": len(observations),
            "passed": len(passed),
            "pass_rate": len(passed) / len(observations) if observations else 0.0,
            "boundary_scenarios": len(boundary),
            "boundary_passed": sum(1 for item in boundary if item.passed),
            "framework": "DeepEval 4.x（自定义确定性指标，零 LLM 调用）",
        },
        "by_category": by_category,
        "latency_ms": {
            "samples": len(durations),
            "p50": round(percentile(durations, 0.50), 2),
            "p95": round(percentile(durations, 0.95), 2),
            "p99": round(percentile(durations, 0.99), 2),
            "max": round(max(durations), 2) if durations else 0.0,
        },
        "throughput": {
            "rps": perf_extra.get("throughput_rps", 0.0),
            "worst_ms": perf_extra.get("worst_ms", 0.0),
            "concurrency": len(perf_extra.get("latencies_ms", [])),
            "per_request_ms": perf_extra.get("latencies_ms", []),
        },
        "error_rate": {
            "normal_path_errors": sum(1 for item in observations if not item.passed and item.category not in {"error"}),
            "injected_cases": len(injected),
            "injected_as_expected": len(injected_expected),
            "injected_expected_rate": len(injected_expected) / len(injected) if injected else 0.0,
        },
        "metrics": {
            "rows": metric_rows,
            "applicable": len(applicable),
            "passed": len(metric_pass),
            "rate": len(metric_pass) / len(applicable) if applicable else 0.0,
        },
        "self_check": {
            "total": len(self_checks),
            "passed": sum(1 for item in self_checks if item["ok"]),
            "rows": self_checks,
        },
        "coverage": coverage or {},
        "failures": failures,
        "observations": [
            {
                "scenario_id": item.scenario_id,
                "category": item.category,
                "passed": item.passed,
                "detail": item.detail,
                "duration_ms": round(item.duration_ms, 2),
                "extra": item.extra,
            }
            for item in observations
        ],
    }


def _suggestions(payload: Dict[str, Any]) -> List[str]:
    """按实测数据给出可执行建议（只写有动作、有依据的条目）。"""
    items: List[str] = []
    summary = payload["summary"]
    latency = payload["latency_ms"]
    coverage = payload.get("coverage") or {}

    if summary["pass_rate"] < 1.0:
        failed = ", ".join(item["scenario_id"] for item in payload["failures"])
        items.append(f"先修失败场景：{failed}。逐条对照报告的失败详情定位，不要靠重跑碰运气。")

    if latency["p95"] > 500:
        items.append(
            f"P95 场景耗时 {latency['p95']:.0f}ms 偏高，建议在 CI 上单独跑一次基线并据此设预算；"
            "本机数据受并发场景影响，不能直接当阈值。"
        )

    percent = coverage.get("percent_covered")
    if isinstance(percent, (int, float)) and percent < 90:
        items.append(f"覆盖度 {percent:.1f}% 低于 90% 目标，优先补 GET 推送流与重试退避的异常分支。")

    if not payload["self_check"]["passed"] == payload["self_check"]["total"]:
        items.append("指标判别力自检未全通过：指标本身可能有 bug，修复前不要采信任何通过率。")

    if payload["throughput"]["rps"] and payload["throughput"]["rps"] < 20:
        items.append("并发吞吐低于 20 req/s，建议检查是否被 GET 推送流或日志 I/O 拖慢。")

    items.append("本轮所有判定均为确定性规则；语义层质量（如 Agent 回答质量）不在此报告范围内。")
    return items


def render_markdown(payload: Dict[str, Any], observations: List[Observation]) -> str:
    """渲染 Markdown 报告。"""
    summary = payload["summary"]
    latency = payload["latency_ms"]
    metrics = payload["metrics"]
    error_rate = payload["error_rate"]
    coverage = payload.get("coverage") or {}
    lines: List[str] = []

    verdict = (
        "达到准出标准"
        if summary["pass_rate"] == 1.0 and payload["self_check"]["passed"] == payload["self_check"]["total"]
        else "未达准出标准"
    )
    lines.append("# Streamable HTTP 协议测试报告（DeepEval）")
    lines.append("")
    lines.append(f"**结论：{verdict}**")
    lines.append("")
    lines.append(f"- 生成时间：{payload['generated_at']}")
    lines.append(f"- 评测框架：{summary['framework']}")
    lines.append(f"- 场景通过：{summary['passed']}/{summary['scenarios']}（{summary['pass_rate'] * 100:.1f}%）")
    lines.append(f"- 边界/异常注入：{summary['boundary_passed']}/{summary['boundary_scenarios']}")
    lines.append(f"- 指标判定：{metrics['passed']}/{metrics['applicable']}（{metrics['rate'] * 100:.1f}%）")
    lines.append(f"- 覆盖度：{coverage.get('percent_covered', 'n/a')}%（门槛 90%）")
    lines.append("")

    lines.append("## 1. 分类通过情况")
    lines.append("")
    lines.append("| 类别 | 场景数 | 通过 | 通过率 |")
    lines.append("| --- | --- | --- | --- |")
    for category, bucket in payload["by_category"].items():
        lines.append(f"| {bucket['label']} | {bucket['total']} | {bucket['passed']} | {bucket['rate'] * 100:.1f}% |")
    lines.append("")

    lines.append("## 2. 性能与可靠性量化指标")
    lines.append("")
    lines.append("| 指标 | 值 | 采集口径 |")
    lines.append("| --- | --- | --- |")
    lines.append(
        f"| 准确率（场景） | {summary['pass_rate'] * 100:.1f}% | 全部 {summary['scenarios']} 条场景的执行判定 |"
    )
    lines.append(
        f"| 吞吐量 | {payload['throughput']['rps']} req/s | PERF-01 中 10 路并发的请求完成速率（仅统计并发区间） |"
    )
    lines.append(
        f"| 延迟 P50 / P95 / P99 | {latency['p50']} / {latency['p95']} / {latency['p99']} ms | 全部场景端到端耗时（含并发场景） |"
    )
    lines.append(f"| 最大单请求延迟 | {payload['throughput']['worst_ms']} ms | PERF-01 单请求最慢值 |")
    lines.append(
        f"| 错误率（正常路径） | {error_rate['normal_path_errors']}/{summary['scenarios']} | 非异常注入场景中出现失败的数量 |"
    )
    lines.append(
        f"| 异常注入符合预期率 | {error_rate['injected_as_expected']}/{error_rate['injected_cases']}"
        f"（{error_rate['injected_expected_rate'] * 100:.1f}%） | error + retry 类场景按预期报错的比例 |"
    )
    lines.append("")

    lines.append("## 3. DeepEval 指标明细")
    lines.append("")
    lines.append("| 指标 | 覆盖维度 | 判定次数 | 通过 |")
    lines.append("| --- | --- | --- | --- |")
    for metric_name, label in [
        ("Connection Lifecycle", "连接建立与断开"),
        ("Stream Integrity", "流式数据传输完整性"),
        ("Multiplex Isolation", "多路复用能力"),
        ("Error Handling", "异常场景处理"),
        ("Retry Policy", "超时与重试机制"),
        ("Performance Budget", "并发性能"),
    ]:
        rows = [
            row for row in metrics["rows"] if row["metric"] == metric_name and not row["reason"].startswith("不适用")
        ]
        lines.append(f"| {metric_name} | {label} | {len(rows)} | {sum(1 for row in rows if row['success'])} |")
    lines.append("")

    lines.append("## 4. 场景执行明细")
    lines.append("")
    lines.append("| 场景 | 类别 | 结果 | 耗时(ms) | 证据摘要 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for item in observations:
        detail = item.detail.replace("|", "/")
        flag = "PASS" if item.passed else "FAIL"
        lines.append(
            f"| {item.scenario_id} {next(s.title for s in SCENARIOS if s.scenario_id == item.scenario_id)} "
            f"| {CATEGORIES[item.category]} | {flag} | {item.duration_ms:.0f} | {detail} |"
        )
    lines.append("")

    lines.append("## 5. 失败用例详情")
    lines.append("")
    if not payload["failures"]:
        lines.append("无。全部场景按预期完成。")
    else:
        for item in payload["failures"]:
            lines.append(f"### {item['scenario_id']}")
            lines.append("")
            lines.append(f"- 期望 vs 实际：{item['detail']}")
            if item.get("reason"):
                lines.append(f"- 指标复核结论：{item['reason']}")
            lines.append(f"- 结构化证据：`{json.dumps(item['extra'], ensure_ascii=False)}`")
            lines.append("")
    lines.append("")

    lines.append("## 6. 指标判别力自检")
    lines.append("")
    lines.append(f"自检通过：{payload['self_check']['passed']}/{payload['self_check']['total']}")
    lines.append("")
    lines.append("| 指标 | 注入样本 | 期望分 | 实际分 | 结果 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for row in payload["self_check"]["rows"]:
        lines.append(
            f"| {row['metric']} | {row['case']} | {row['expected']} | {row['actual']} | {'PASS' if row['ok'] else 'FAIL'} |"
        )
    lines.append("")

    lines.append("## 7. 优化建议")
    lines.append("")
    for index, suggestion in enumerate(_suggestions(payload), start=1):
        lines.append(f"{index}. {suggestion}")
    lines.append("")

    lines.append("## 8. 盲区与风险提示")
    lines.append("")
    lines.append("- **单 worker 前提**：会话保存在进程内存，本报告不覆盖多副本部署下的会话路由问题。")
    lines.append("- **未覆盖鉴权**：当前端点不校验身份，越权与敏感信息风险不在本轮验证范围。")
    lines.append("- **异常注入靠 MockTransport**：5xx 重试与半截流是模拟响应，真实网络抖动（丢包、慢速链路）未覆盖。")
    lines.append("- **吞吐数据受本机影响**：数字仅用于同机趋势对比，不可跨机器横向比较。")
    lines.append("- **压测规模有限**：10 路并发只能证明「无明显竞态」，不能替代正式压测的容量拐点分析。")
    lines.append("")
    return "\n".join(lines)


def write_report(payload: Dict[str, Any], observations: List[Observation], output_dir: Path) -> tuple[Path, Path]:
    """写出 Markdown 与 JSON 报告，返回两个路径。"""
    output_dir.mkdir(parents=True, exist_ok=True)
    md_path = output_dir / "streamable_http_report.md"
    json_path = output_dir / "streamable_http_report.json"
    md_path.write_text(render_markdown(payload, observations), encoding="utf-8")
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return md_path, json_path
