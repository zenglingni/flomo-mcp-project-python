"""DeepEval 结构化报告生成（JSON + Markdown）。

在评测链路中的位置
------------------
链路的最后一环：把 ``evaluate_cases.extract_case_results`` 产出的行级结果
聚合成"可交付的报告"，并由 ``run_deepeval.main`` 决定退出码。

    rounds: list[每轮的行级结果]
      + controls: 指标自检行
      + meta: 模式 / Judge / 数据集指纹 / 代码版本
      → build_report() → dict
      → render_markdown() / write_reports() → *.json / *.md

报告口径（阅读报告前必须先看这三条）
------------------------------------
1. **用例维度通过率**：先按用例聚合，再算通过条数 / 用例总数；
   不是"轮次维度"（否则多跑几轮就会把通过率稀释或放大）。
2. **多轮全部通过才算通过**：某用例 2 轮中只过 1 轮，计为失败，
   避免模型抖动时用单轮最好成绩掩盖不稳定。
3. **P0 单独门禁**：``threshold_met = 通过率 ≥ min_pass_rate 且 无 P0 失败``，
   即使总通过率达标，只要有一条 P0 失败仍判未通过。

设计边界
--------
- 本模块不做任何判分，只做聚合与渲染；分数与结论全部来自实测数据；
- 指标名到"确定性 / LLM"的归类依赖 ``DETERMINISTIC_METRICS`` 字面量，
  新增指标必须同步登记，否则会被误标成 LLM 指标；
- 延迟分位数取第一轮数据（见 ``build_report`` 中的说明）。
"""
from __future__ import annotations

import json
import statistics
from pathlib import Path
from typing import Any

from deepeval_test.cases import CASES, EvalCase

# 确定性指标白名单：不调用任何模型即可得到分数。
# 未登记在此的指标一律按 "LLM" 归类，报告里据此提示读者"该指标依赖模型判分"。
DETERMINISTIC_METRICS = {"Tool Correctness", "Latency Budget", "Tool Argument Exactness"}

# 失败指标 → 排查建议。只覆盖本数据集会产出的指标名；
# 未登记的指标不会生成建议行（报告里保留原始原因，不臆造修复方案）。
SUGGESTIONS = {
    "Tool Correctness": "工具名或参数与期望不一致：先核对回放计划/提示词里的参数抽取，再检查工具 schema 描述是否让模型误解。",
    "Tool Argument Exactness": "工具名正确但参数不匹配：检查参数抽取规则（引号、ID 正则）与工具入参类型转换。",
    "Latency Budget": "端到端延迟超出预算：区分 MCP 子进程冷启动与真实处理耗时；必要时预热子进程或调整预算并说明依据。",
    "Answer Quality": "最终回答未覆盖目标事实：检查 _final_answer 的结果摘要是否丢失关键信息，以及失败原因是否如实转述。",
}


def _case_map() -> dict[str, EvalCase]:
    """构建用例编号到用例对象的索引。

    :return: ``{case_id: EvalCase}``，用于从行级结果回查名称/类别/严重级别
    """
    return {case.id: case for case in CASES}


def _metric_type(name: str) -> str:
    """判断指标是否依赖模型判分。

    :param name: 指标名
    :return: ``"确定性"`` 或 ``"LLM"``
    """
    return "确定性" if name in DETERMINISTIC_METRICS else "LLM"


def _percentile(values: list[int], ratio: float) -> float:
    """最近秩法计算分位数。

    样本只有 9 条，插值法会给出"看起来更平滑"但实际不存在的值；
    最近秩法直接取真实观测值，便于回溯到具体用例。

    :param values: 延迟样本（毫秒）；允许为空
    :param ratio: 分位比例，如 0.5 / 0.95
    :return: 取到的真实观测值；``values`` 为空时返回 0.0
    """
    if not values:
        return 0.0
    ordered = sorted(values)
    # round 后夹到 [0, n-1]，避免比例越界导致索引错误
    index = min(len(ordered) - 1, max(0, round(ratio * (len(ordered) - 1))))
    return float(ordered[index])


def build_report(
    *,
    rounds: list[list[dict[str, Any]]],
    controls: list[dict[str, Any]],
    meta: dict[str, Any],
    min_pass_rate: float,
) -> dict[str, Any]:
    """聚合多轮结果，产出可序列化的报告字典。

    :param rounds: 每轮的行级结果列表（``extract_case_results`` 的返回值）；
        要求每轮用例数一致，``total`` 取第一轮长度
    :param controls: 指标自检行（``audit_controls`` + real 模式的 ``audit_judge``）
    :param meta: 报告元信息（生成时间 / 模式 / Judge / 数据集指纹 / 代码版本 / 命令）
    :param min_pass_rate: 通过率门禁（百分比，如 100.0 / 80.0）
    :return: 含 ``summary`` / ``metrics`` / ``cases`` / ``controls`` / ``controls_matched``
        的报告字典
    :raises KeyError: ``rounds`` 中出现用例集之外的 ``case_id``（说明用例被删但结果残留）
    :raises IndexError: ``rounds`` 为空列表时无法取得 ``total``
    """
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
        # 明细里展示最后一轮的输出与轨迹：既是"最近一次实测"，也避免多轮数据混杂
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
    # 按编号排序：报告行序稳定，便于跨版本 diff
    details.sort(key=lambda item: item["case_id"])

    passed_cases = [item for item in details if item["success"]]
    # 通过率按"用例"而非"轮次"计算，四舍五入保留 2 位
    pass_rate = round(len(passed_cases) / total * 100, 2) if total else 0.0
    # P0 失败清单会单独渲染成告警行，并直接决定 threshold_met
    p0_failed = [item["case_id"] for item in details if not item["success"] and item["severity"] == "P0"]

    metric_stats: dict[str, dict[str, Any]] = {}
    for round_rows in rounds:
        for row in round_rows:
            for metric in row["metrics"]:
                name = metric["name"]
                # 指标统计跨全部轮次累计（与用例维度通过率是两种口径，报告里都标注）
                bucket = metric_stats.setdefault(
                    name, {"type": _metric_type(name), "scores": [], "passed": 0, "total": 0, "errors": 0}
                )
                bucket["total"] += 1
                # 判分异常时 score 为 None，不计入平均值，避免把异常算成 0 分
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
                # 没有任何有效分数时 avg_score 为 None，渲染成 "—" 而不是 0.000
                "avg_score": round(statistics.fmean(bucket["scores"]), 3) if bucket["scores"] else None,
                "pass_rate": round(bucket["passed"] / bucket["total"] * 100, 2) if bucket["total"] else 0.0,
                "errors": bucket["errors"],
            }
        )

    # 延迟分位数只取第一轮：多轮延迟会包含"子进程已预热"的差异，
    # 混在一起会让 P50/P95 无法对应到某一次具体观测
    latencies = [row["latency_ms"] for row in rounds[0] if row.get("latency_ms") is not None]
    # 门禁两条同时满足才算达标：总通过率达标 且 P0 零失败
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
        # 自检为空时视为通过（offline 场景理论上仍应有 3 条对照样本）
        "controls_matched": all(item["matched"] for item in controls) if controls else True,
    }


def render_markdown(report: dict[str, Any]) -> str:
    """把报告字典渲染成 Markdown 文本。

    :param report: ``build_report`` 的返回值
    :return: 完整的 Markdown 文档（结论 / 指标总览 / 用例明细 / 失败定位 /
        指标自检 / 可复现性 / 口径与局限）
    :raises KeyError: report 缺少必需字段时（属于上游数据结构不一致）
    """
    meta = report["meta"]
    summary = report["summary"]
    verdict = "通过" if summary["threshold_met"] else "未通过"
    lines = [
        "# MCP Agent DeepEval 自动化评测报告",
        "",
        f"- 生成时间：{meta['generated_at']}",
        f"- 执行模式：**{meta['mode']}**（Judge：`{meta['judge']}`）",
        # 数据集指纹只显示前 12 位：足够区分版本，又不至于挤占版面（完整值在 JSON 里）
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
        # P0 失败用引用块突出，避免读者只看总通过率
        lines += ["", f"> P0 失败：{', '.join(summary['p0_failed'])}"]
    if not report["controls_matched"]:
        # 自检不一致时明确否定本期结论：指标本身不可信，任何分数都不应被采信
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
        # 无工具用例（如 DE-08 澄清）渲染成 "—"，避免表格出现空单元格歧义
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
                # 优先展示判分原因；没有原因时退回 error，再退回占位文案
                reason = metric["reason"] or metric["error"] or "无原因返回"
                lines.append(f"- 失败指标：**{metric['name']}**，得分 {metric['score']}，原因：{reason}")
        # 用集合去重后排序，保证同一份报告多次渲染结果一致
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
    """把 JSON / Markdown / 原生结果写入磁盘。

    :param report: ``build_report`` 的返回值
    :param out_dir: 输出目录；不存在时递归创建
    :param native: DeepEval 原生结果（``--json-only`` 时为 None，则跳过写原生文件）
    :return: 实际写出的文件路径列表（顺序：JSON、Markdown、原生结果）
    :raises OSError: 目录不可创建或无写权限（由调用方决定如何提示用户）
    """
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
