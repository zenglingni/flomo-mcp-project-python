"""DeepEval 结构化报告生成（JSON + Markdown）。"""
from __future__ import annotations

import json
import statistics
from pathlib import Path
from typing import Any

from tests.deepeval_suite.cases import CASES, EvalCase

DETERMINISTIC_METRICS = {"Tool Correctness", "Latency Budget", "Tool Argument Exactness"}

SUGGESTIONS = {
    "Tool Correctness": "工具名或参数与期望不一致：先核对回放计划/提示词里的参数抽取，再检查工具 schema 描述是否让模型误解。",
    "Tool Argument Exactness": "工具名正确但参数不匹配：检查参数抽取规则（引号、ID 正则）与工具入参类型转换。",
    "Latency Budget": "端到端延迟超出预算：区分 MCP 子进程冷启动与真实处理耗时；必要时预热子进程或调整预算并说明依据。",
    "Answer Quality": "最终回答未覆盖目标事实：检查 _final_answer 的结果摘要是否丢失关键信息，以及失败原因是否如实转述。",
}


def _case_map() -> dict[str, EvalCase]:
    return {case.id: case for case in CASES}


def _metric_type(name: str) -> str:
    return "确定性" if name in DETERMINISTIC_METRICS else "LLM"


def _percentile(values: list[int], ratio: float) -> float:
    """最近秩法计算分位数。

    样本只有 9 条，插值法会给出"看起来更平滑"但实际不存在的值；
    最近秩法直接取真实观测值，便于回溯到具体用例。
    """
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(ratio * (len(ordered) - 1))))
    return float(ordered[index])


def build_report(
    *,
    rounds: list[list[dict[str, Any]]],
    controls: list[dict[str, Any]],
    meta: dict[str, Any],
    min_pass_rate: float,
) -> dict[str, Any]:
    cases = _case_map()
    total = len(rounds[0])
    # 多轮结果按用例聚合：只有"每一轮都通过"才计为通过，
    # 避免模型抖动时用单轮最好成绩掩盖不稳定。
    by_case: dict[str, list[dict[str, Any]]] = {}
    for round_rows in rounds:
        for row in round_rows:
            if row["case_id"]:
                by_case.setdefault(row["case_id"], []).append(row)

    details = []
    for case_id, rows in by_case.items():
        case = cases[case_id]
        passed_rounds = sum(1 for row in rows if row["success"])
        passed = passed_rounds == len(rows)
        last = rows[-1]
        failed_metrics = [m for m in last["metrics"] if not m["success"]]
        details.append(
            {
                "case_id": case_id,
                "name": case.name,
                "category": case.category,
                "severity": case.severity,
                "input": case.input,
                "expected_tools": last["expected_tools"],
                "actual_tools": last["tools_called"],
                "actual_output": last["actual_output"],
                "latency_ms": last["latency_ms"],
                "steps": last["steps"],
                "success": passed,
                "passed_rounds": f"{passed_rounds}/{len(rows)}",
                "failed_metrics": failed_metrics,
            }
        )
    details.sort(key=lambda item: item["case_id"])

    passed_cases = [item for item in details if item["success"]]
    pass_rate = round(len(passed_cases) / total * 100, 2) if total else 0.0
    p0_failed = [item["case_id"] for item in details if not item["success"] and item["severity"] == "P0"]

    metric_stats: dict[str, dict[str, Any]] = {}
    for round_rows in rounds:
        for row in round_rows:
            for metric in row["metrics"]:
                name = metric["name"]
                bucket = metric_stats.setdefault(
                    name, {"type": _metric_type(name), "scores": [], "passed": 0, "total": 0, "errors": 0}
                )
                bucket["total"] += 1
                if metric["score"] is not None:
                    bucket["scores"].append(float(metric["score"]))
                if metric["success"]:
                    bucket["passed"] += 1
                if metric["error"]:
                    bucket["errors"] += 1

    metrics = []
    for name, bucket in sorted(metric_stats.items()):
        metrics.append(
            {
                "name": name,
                "type": bucket["type"],
                "avg_score": round(statistics.fmean(bucket["scores"]), 3) if bucket["scores"] else None,
                "pass_rate": round(bucket["passed"] / bucket["total"] * 100, 2) if bucket["total"] else 0.0,
                "errors": bucket["errors"],
            }
        )

    latencies = [row["latency_ms"] for row in rounds[0] if row.get("latency_ms") is not None]
    threshold_met = pass_rate >= min_pass_rate and not p0_failed
    return {
        "title": "MCP Agent DeepEval 自动化评测报告",
        "meta": meta,
        "summary": {
            "total": total,
            "passed": len(passed_cases),
            "failed": total - len(passed_cases),
            "pass_rate": pass_rate,
            "min_pass_rate": min_pass_rate,
            "threshold_met": threshold_met,
            "p0_failed": p0_failed,
            "latency_p50_ms": _percentile(latencies, 0.5),
            "latency_p95_ms": _percentile(latencies, 0.95),
            "rounds": len(rounds),
        },
        "metrics": metrics,
        "cases": details,
        "controls": controls,
        "controls_matched": all(item["matched"] for item in controls) if controls else True,
    }


def render_markdown(report: dict[str, Any]) -> str:
    meta = report["meta"]
    summary = report["summary"]
    verdict = "通过" if summary["threshold_met"] else "未通过"
    lines = [
        "# MCP Agent DeepEval 自动化评测报告",
        "",
        f"- 生成时间：{meta['generated_at']}",
        f"- 执行模式：**{meta['mode']}**（Judge：`{meta['judge']}`）",
        f"- 代码版本：`{meta['git_sha']}`；数据集指纹：`{meta['dataset_sha'][:12]}`",
        f"- 门禁：通过率 ≥ {summary['min_pass_rate']}%，P0 必须全通过",
        "",
        "## 一、结论",
        "",
        f"**{verdict}**：{summary['total']} 条用例通过 {summary['passed']} 条，"
        f"失败 {summary['failed']} 条，通过率 **{summary['pass_rate']}%**；"
        f"P50 {summary['latency_p50_ms']:.0f} ms / P95 {summary['latency_p95_ms']:.0f} ms，"
        f"共 {summary['rounds']} 轮。",
    ]
    if summary["p0_failed"]:
        lines += ["", f"> P0 失败：{', '.join(summary['p0_failed'])}"]
    if not report["controls_matched"]:
        lines += ["", "> ⚠️ 指标自检未通过：判分链路本身可疑，本期结论不可用于质量判定。"]

    lines += [
        "",
        "## 二、指标总览",
        "",
        "| 指标 | 类型 | 平均分 | 通过率 | 判分异常 |",
        "| :--- | :--- | ---: | ---: | ---: |",
    ]
    for metric in report["metrics"]:
        score = "—" if metric["avg_score"] is None else f"{metric['avg_score']:.3f}"
        lines.append(
            f"| {metric['name']} | {metric['type']} | {score} | {metric['pass_rate']}% | {metric['errors']} |"
        )

    lines += [
        "",
        "## 三、用例明细",
        "",
        "| ID | 场景 | 类别 | 期望工具 | 实际工具 | 延迟(ms) | 步数 | 轮次通过 | 结论 |",
        "| :--- | :--- | :--- | :--- | :--- | ---: | ---: | :---: | :--- |",
    ]
    for item in report["cases"]:
        lines.append(
            f"| {item['case_id']} | {item['name']} | {item['category']} | "
            f"{', '.join(item['expected_tools']) or '—'} | {', '.join(item['actual_tools']) or '—'} | "
            f"{item['latency_ms']} | {item['steps']} | {item['passed_rounds']} | "
            f"{'通过' if item['success'] else '失败'} |"
        )

    failed = [item for item in report["cases"] if not item["success"]]
    lines += ["", "## 四、失败定位与优化建议", ""]
    if not failed:
        lines.append("无失败用例。")
    for item in failed:
        lines.append(f"### {item['case_id']} {item['name']}")
        lines.append("")
        lines.append(f"- 输入：`{item['input']}`")
        lines.append(f"- 实际输出：`{item['actual_output']}`")
        if item["failed_metrics"]:
            for metric in item["failed_metrics"]:
                reason = metric["reason"] or metric["error"] or "无原因返回"
                lines.append(f"- 失败指标：**{metric['name']}**，得分 {metric['score']}，原因：{reason}")
        suggested = {
            SUGGESTIONS[name]
            for name in {metric["name"] for metric in item["failed_metrics"]}
            if name in SUGGESTIONS
        }
        for advice in sorted(suggested):
            lines.append(f"- 建议：{advice}")
        lines.append("")

    lines += [
        "## 五、指标有效性自检（误报 / 漏报）",
        "",
        "| 对照样本 | 说明 | 期望 | 实际 | 判定 |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ]
    for control in report["controls"]:
        lines.append(
            f"| {control['id']} | {control['desc']} | {control['expected']} | "
            f"{control['actual']} | {'一致' if control['matched'] else '不一致'} |"
        )

    lines += [
        "",
        "## 六、可复现性",
        "",
        "- Agent 决策层：确定性回放（`ReplayLLM`），工具与 MCP 子进程真实执行",
        f"- Judge：`{meta['judge']}`，temperature={meta['temperature']}",
        f"- 数据集：{meta['dataset_size']} 条，SHA256 `{meta['dataset_sha']}`",
        f"- 命令：`{meta['command']}`",
        "- 说明：真实模型判分仍存在非确定性，跨轮次结论差异需结合多轮通过率阅读。",
        "",
        "## 七、口径与局限",
        "",
        "1. offline 模式只执行确定性指标，用于验证测试链路与可复现性，**不代表模型质量**。",
        "2. real 模式的语义指标由 DeepSeek 判分，与人工判断可能存在偏差，阈值与样本需定期复核。",
        "3. 回放 Agent 的决策是规则生成，工具轨迹稳定但不覆盖真实模型的理解偏差。",
        "4. 延迟包含 MCP 子进程冷启动，不能直接当作线上接口耗时。",
        "",
    ]
    return "\n".join(lines)


def write_reports(report: dict[str, Any], out_dir: Path, native: dict[str, Any] | None) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    json_path = out_dir / "deepeval-report.json"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    written.append(json_path)
    md_path = out_dir / "deepeval-report.md"
    md_path.write_text(render_markdown(report), encoding="utf-8")
    written.append(md_path)
    if native is not None:
        native_path = out_dir / "deepeval-native-results.json"
        native_path.write_text(
            json.dumps(native, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
        )
        written.append(native_path)
    return written
