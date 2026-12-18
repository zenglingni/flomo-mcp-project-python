"""
@file build_report.py
@desc 把 promptfoo 的原始结果转换成"可决策"的多版本对比报告（Markdown + JSON + CSV）。

在评测链路中的位置：
    run_eval.sh 在 promptfoo eval 结束后调用本脚本；
    promptfoo 负责"执行并判定每条用例"，本脚本负责"跨版本聚合与呈现"，两者职责不重叠。

输入（命令行参数）：
    --results            promptfoo 输出的 JSON（必填）
    --cases              用例 YAML，仅用于计算哈希以确认两次报告基于同一批用例（必填）
    --out-dir            报告输出目录（必填）
    --promptfoo-version  报告中标注的工具版本，默认 0.127.0
    --baseline           可选，上一次的 results JSON，用于校验两次执行的可复现性

输出：
    version-comparison.md    人读的对比报告
    version-comparison.json  机器读的指标与差异明细
    per-case-results.csv     逐用例逐版本明细，便于二次分析

为什么要有这一层：
    promptfoo 的默认视图擅长看单条用例，不擅长回答"版本 A 和版本 B 该选哪个"。
    选型需要三类聚合：版本级指标、失败根因分布、同用例跨版本差异。
    本脚本只做聚合与呈现，不修改原始结果，也不补造任何缺失数据。

数据口径：
    - 用例通过率：一条用例的全部断言都通过才算通过；
    - 功能覆盖率：该版本"全部用例均通过"的功能类别数 / 用例集覆盖的类别总数；
    - 性能：latencyMs 为端到端墙钟耗时（含 MCP 子进程启动），CPU 为进程 CPU 增量。
"""
import argparse
import csv
import hashlib
import json
import math
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass
class Row:
    """一条"某版本 × 某用例"的执行记录。"""

    case_id: str
    description: str
    category: str
    variant: str
    variant_label: str
    passed: bool
    latency_ms: float
    output: str
    reason: str
    metadata: dict[str, Any] = field(default_factory=dict)
    assertion_results: list[dict[str, Any]] = field(default_factory=list)
    vars: dict[str, Any] = field(default_factory=dict)


def _load_rows(path: Path) -> list[Row]:
    """读取 promptfoo 结果 JSON，归一化成 Row 列表。

    :param path: promptfoo --output 产出的 JSON 文件
    :return: 每条「版本 × 用例」一行的 Row 列表
    :raises SystemExit: 文件里没有 results 记录（通常是评测没跑成功或路径写错）
    兼容性：promptfoo 不同版本的顶层结构可能是 {"results": {...}} 或直接 {"results": [...]}，
    这里两种都接受；字段缺失时逐级回退（response → raw，metadata → 默认值），不抛 KeyError。
    """
    payload = json.loads(path.read_text(encoding="utf-8"))
    container = payload.get("results", payload)
    raw_rows = container.get("results") if isinstance(container, dict) else container
    if not raw_rows:
        raise SystemExit(f"结果文件里没有 results 记录: {path}")

    rows: list[Row] = []
    for raw in raw_rows:
        response = raw.get("response") or {}
        metadata = response.get("metadata") or raw.get("metadata") or {}
        grading = raw.get("gradingResult") or {}
        test_case = raw.get("testCase") or {}
        vars_ = raw.get("vars") or test_case.get("vars") or {}

        provider = raw.get("provider") or {}
        label = provider.get("label") if isinstance(provider, dict) else str(provider)
        variant = metadata.get("variant") or label or "unknown"
        variant_label = metadata.get("variant_label") or label or str(variant)

        passed = raw.get("success")
        if passed is None:
            passed = grading.get("pass", False)

        latency = raw.get("latencyMs")
        if latency is None:
            latency = metadata.get("elapsed_ms", 0)

        output = response.get("output")
        if output is None:
            output = raw.get("output") or ""

        # 断言级结果：优先用 componentResults 自带的 metric，其次与 testCase.assert 按序配对
        components = grading.get("componentResults") or []
        asserts = test_case.get("assert") or raw.get("assert") or []
        assertion_results = []
        for index, component in enumerate(components):
            metric = None
            if isinstance(component.get("assertion"), dict):
                metric = component["assertion"].get("metric")
            if not metric and index < len(asserts):
                metric = asserts[index].get("metric")
            assertion_results.append(
                {
                    "metric": metric or "other",
                    "pass": bool(component.get("pass")),
                    "reason": component.get("reason") or "",
                }
            )

        # promptfoo 的 failureReason 可能是内部枚举数字，直接展示会变成"失败原因：1"。
        # 优先用失败断言的可读 reason 组装，保证报告里的失败原因可复核。
        reason = str(raw.get("failureReason") or grading.get("reason") or "")
        failed_reasons = [
            f"{item['metric']}: {item['reason']}"
            for item in assertion_results
            if not item["pass"] and item["reason"]
        ]
        if failed_reasons and (not reason or reason.isdigit()):
            reason = "；".join(failed_reasons)[:300]

        rows.append(
            Row(
                case_id=str(vars_.get("case_id") or test_case.get("description") or raw.get("id")),
                description=str(raw.get("description") or test_case.get("description") or ""),
                category=str(vars_.get("category") or "未分类"),
                variant=str(variant),
                variant_label=str(variant_label),
                passed=bool(passed),
                latency_ms=float(latency or 0),
                output=str(output),
                reason=reason,
                metadata=metadata,
                assertion_results=assertion_results,
                vars=vars_,
            )
        )
    return rows


def _percentile(values: list[float], p: int) -> float:
    """取最近秩分位数（nearest-rank），样本量小时比插值法更稳定、更易解释。

    :param values: 原始数值列表（此处为各用例 latencyMs）
    :param p: 百分位，取值 1–100
    :return: 该百分位对应的原值；空列表返回 0.0
    """
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(0, math.ceil(p / 100 * len(ordered)) - 1)
    return ordered[rank]


def _fmt_ms(value: float) -> str:
    """把毫秒数格式化成不带小数点的字符串，避免报告里出现 829.4000000001 这类噪声。"""
    return f"{value:.0f}"


def _aggregate(rows: list[Row]) -> dict[str, dict[str, Any]]:
    """按版本聚合用例级与资源级指标。

    :param rows: _load_rows 产出的全部记录
    :return: {版本名: {cases, passed, case_pass_rate, category_coverage,
              assertion_metrics, latency_*, cpu_*, rss_peak_kb, tool_errors, mode, ...}}
    边界：某个版本没有任何记录时不会出现在结果里，报告表格也自然不会多出一行空版本。
    """
    by_variant: dict[str, list[Row]] = defaultdict(list)
    for row in rows:
        by_variant[row.variant].append(row)

    categories_all = {row.category for row in rows}
    summary: dict[str, dict[str, Any]] = {}
    for variant, items in by_variant.items():
        passed_items = [item for item in items if item.passed]
        categories_passed = {
            category
            for category in {item.category for item in items}
            if all(item.passed for item in items if item.category == category)
        }

        metrics: dict[str, dict[str, int]] = defaultdict(lambda: {"pass": 0, "total": 0})
        for item in items:
            for assertion in item.assertion_results:
                bucket = metrics[assertion["metric"]]
                bucket["total"] += 1
                bucket["pass"] += 1 if assertion["pass"] else 0

        latencies = [item.latency_ms for item in items]
        cpu = [float(item.metadata.get("cpu_ms", 0)) for item in items]
        child_cpu = [float(item.metadata.get("child_cpu_ms", 0)) for item in items]
        rss = [float(item.metadata.get("max_rss_kb", 0)) for item in items]
        tool_errors = sum(len(item.metadata.get("tool_errors", [])) for item in items)

        summary[variant] = {
            "cases": len(items),
            "passed": len(passed_items),
            "case_pass_rate": len(passed_items) / len(items) if items else 0.0,
            "categories_covered": len(categories_passed),
            "categories_total": len(categories_all),
            "category_coverage": len(categories_passed) / len(categories_all) if categories_all else 0.0,
            "category_pass": sorted(categories_passed),
            "assertion_metrics": {
                name: {
                    **value,
                    "rate": value["pass"] / value["total"] if value["total"] else 0.0,
                }
                for name, value in metrics.items()
            },
            "latency_avg_ms": statistics.fmean(latencies) if latencies else 0.0,
            "latency_p50_ms": _percentile(latencies, 50),
            "latency_p95_ms": _percentile(latencies, 95),
            "cpu_avg_ms": statistics.fmean(cpu) if cpu else 0.0,
            "child_cpu_avg_ms": statistics.fmean(child_cpu) if child_cpu else 0.0,
            "rss_peak_kb": max(rss) if rss else 0.0,
            "tool_errors": tool_errors,
            "mode": items[0].metadata.get("mode", "unknown") if items else "unknown",
        }
    return summary


def _diff_cases(rows: list[Row], variants: list[str]) -> list[dict[str, Any]]:
    """找出跨版本存在差异的用例：通过状态不同，或输出文本不同。

    :param rows: 全部记录
    :param variants: 参与比较的版本名（顺序决定报告列顺序）
    :return: [{case_id, description, status_diverged, output_diverged, statuses, outputs}]
    说明：输出比较前会把连续空白压成单空格，避免格式差异被误报成语义差异。
    """
    grouped: dict[str, dict[str, Row]] = defaultdict(dict)
    descriptions: dict[str, str] = {}
    for row in rows:
        grouped[row.case_id][row.variant] = row
        descriptions[row.case_id] = row.description

    diffs = []
    for case_id, per_variant in grouped.items():
        statuses = {variant: per_variant[variant].passed for variant in variants if variant in per_variant}
        outputs = {
            variant: " ".join(per_variant[variant].output.split())
            for variant in variants
            if variant in per_variant
        }
        status_diverged = len(set(statuses.values())) > 1
        output_diverged = len(set(outputs.values())) > 1
        if not (status_diverged or output_diverged):
            continue
        diffs.append(
            {
                "case_id": case_id,
                "description": descriptions[case_id],
                "status_diverged": status_diverged,
                "output_diverged": output_diverged,
                "statuses": statuses,
                "outputs": {key: value[:160] for key, value in outputs.items()},
            }
        )
    return diffs


def _build_analysis(
    summary: dict[str, dict[str, Any]], rows: list[Row]
) -> list[str]:
    """基于指标生成优劣分析。只陈述数据支持的事实，不做无依据推断。

    :param summary: _aggregate 的聚合结果
    :param rows: 全部记录（用于回捞失败用例与失败原因）
    :return: Markdown 列表项文本（不含 "- " 前缀，由渲染层统一添加）
    说明：结论句全部由数值拼接，阈值（如 P95 差距 20%）写死在代码里，
    改口径必须改代码，避免报告措辞与实际统计脱节。
    """
    lines: list[str] = []
    ranked = sorted(summary.items(), key=lambda item: item[1]["case_pass_rate"], reverse=True)
    best_name, best = ranked[0]
    worst_name, worst = ranked[-1]

    lines.append(
        f"**功能完整度**：{best_name} 用例通过率 {best['case_pass_rate']:.0%}，"
        f"覆盖 {best['categories_covered']}/{best['categories_total']} 个功能类别；"
        f"{worst_name} 为 {worst['case_pass_rate']:.0%}，"
        f"覆盖 {worst['categories_covered']}/{worst['categories_total']} 个类别。"
    )

    for variant, item in ranked:
        failed = sorted({row.case_id for row in rows if row.variant == variant and not row.passed})
        if failed:
            reasons = {
                row.case_id: row.reason
                for row in rows
                if row.variant == variant and not row.passed and row.reason
            }
            detail = "；".join(f"{case_id} → {reasons[case_id]}" for case_id in failed if case_id in reasons)
            lines.append(
                f"**{variant} 失败用例**：{', '.join(failed)}。"
                + (f"失败原因：{detail}。" if detail else "失败原因见差异明细表。")
            )

    if len(ranked) >= 2:
        fastest_name, fastest = min(summary.items(), key=lambda item: item[1]["latency_p95_ms"])
        slowest_name, slowest = max(summary.items(), key=lambda item: item[1]["latency_p95_ms"])
        if slowest["latency_p95_ms"] > 0:
            delta = (slowest["latency_p95_ms"] - fastest["latency_p95_ms"]) / slowest["latency_p95_ms"]
            if delta < 0.20:
                lines.append(
                    f"**性能表现**：P95 延迟在 {_fmt_ms(fastest['latency_p95_ms'])}–"
                    f"{_fmt_ms(slowest['latency_p95_ms'])} ms 之间，最大差距 {delta:.0%}。"
                    "单次执行下该量级差异不足以判定性能优劣，需要多轮重复才能下结论。"
                )
            else:
                lines.append(
                    f"**性能表现**：{fastest_name} 的 P95 延迟最低（{_fmt_ms(fastest['latency_p95_ms'])} ms），"
                    f"{slowest_name} 最高（{_fmt_ms(slowest['latency_p95_ms'])} ms），差距 {delta:.0%}；"
                    "延迟包含 MCP Server 子进程启动与首次依赖导入，不等于模型推理耗时。"
                )

    for variant, item in summary.items():
        if item["tool_errors"]:
            lines.append(
                f"**{variant} 工具失败次数**：{item['tool_errors']} 次。"
                "需区分「预期内失败」（如权限不足用例）与「实现缺陷」，前者是正确行为。"
            )

    if "v3-guarded" in summary:
        denied_cases = sorted(
            {
                row.case_id
                for row in rows
                if row.variant == "v3-guarded"
                and not row.passed
                and "delete_note" not in (row.metadata.get("available_tools") or [])
            }
        )
        if denied_cases:
            lines.append(
                f"**v3-guarded 的取舍**：裁剪 delete_note 后，{', '.join(denied_cases)} 无法完成，"
                "功能覆盖率下降；收益是破坏性工具在运行时不可达。"
                "若部署场景不需要删除能力，这是可接受的最小权限策略；否则应选功能完整的版本。"
            )
    return lines


def _recommend(summary: dict[str, dict[str, Any]]) -> str:
    """按用例通过率给出选型建议。

    :param summary: 版本级聚合指标
    :return: 一句建议文本；无数据时明确说明"无法建议"，不编造结论
    """
    if not summary:
        return "无有效结果，无法给出选型建议。"
    best_name, best = max(summary.items(), key=lambda item: item[1]["case_pass_rate"])
    if best["case_pass_rate"] >= 0.99:
        return (
            f"推荐以 {best_name} 作为功能基线；若部署目标是最小权限，"
            "可选用裁剪破坏性工具的版本并显式接受对应能力缺失，而不是把它当成缺陷。"
        )
    return f"当前没有版本达到 100% 用例通过率，最高为 {best_name}（{best['case_pass_rate']:.0%}），不建议直接作为基线。"


def _determinism(rows: list[Row], baseline: list[Row]) -> dict[str, Any]:
    """比较两次独立执行的非延迟字段，用于证明回放模式可复现。

    只比较 output / 工具轨迹 / 通过结论：延迟与 CPU 天然受机器负载影响，
    把它们纳入"一致性"判断会让可复现性永远无法通过。
    """

    def key(row: Row) -> tuple[str, str]:
        return row.variant, row.case_id

    current = {key(row): row for row in rows}
    previous = {key(row): row for row in baseline}
    common = sorted(set(current) & set(previous))

    def normalized(row: Row) -> tuple[str, tuple[str, ...], bool]:
        return (
            " ".join(row.output.split()),
            tuple(row.metadata.get("tools_called") or []),
            row.passed,
        )

    differences = [item for item in common if normalized(current[item]) != normalized(previous[item])]
    return {
        "baseline_records": len(previous),
        "current_records": len(current),
        "common_records": len(common),
        "consistent_records": len(common) - len(differences),
        "differences": [
            {"variant": variant, "case_id": case_id} for variant, case_id in differences
        ],
    }


def _render_markdown(
    summary: dict[str, dict[str, Any]],
    diffs: list[dict[str, Any]],
    rows: list[Row],
    results_path: Path,
    cases_path: Path,
    promptfoo_version: str,
    determinism: dict[str, Any] | None = None,
) -> str:
    """渲染人读版对比报告（结论先行：结论 → 版本配置 → 指标 → 断言维度 → 差异 → 分析 → 复现 → 盲区 → 附录）。

    :param summary: 版本级聚合指标
    :param diffs: 跨版本差异用例
    :param rows: 全部记录（用于版本展示名与逐用例附录）
    :param results_path: 原始结果路径，报告中生成可点击链接
    :param cases_path: 用例集路径，用于计算 SHA-256 短哈希
    :param promptfoo_version: 报告中标注的工具版本
    :param determinism: 可选，两次执行的一致性校验结果；为 None 时不输出该章节
    :return: 完整 Markdown 文本（未落盘）
    """
    variants = list(summary.keys())
    labels: dict[str, str] = {}
    for row in rows:
        labels.setdefault(row.variant, row.variant_label)

    def disp(name: str) -> str:
        return labels.get(name, name)

    generated_at = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    case_hash = hashlib.sha256(cases_path.read_bytes()).hexdigest()[:16]
    mode = next(iter(summary.values()))["mode"] if summary else "unknown"
    total_runs = len(rows)

    lines: list[str] = []
    lines.append("# MCP Agent 多版本评测对比报告")
    lines.append("")
    lines.append(f"- 生成时间：{generated_at}")
    lines.append(f"- 评测模式：`{mode}`")
    lines.append(f"- 执行规模：{total_runs} 条「版本 × 用例」记录")
    lines.append(f"- promptfoo：`{promptfoo_version}`")
    lines.append(f"- 用例集哈希：`{case_hash}`（SHA-256 前 16 位，用于确认两次报告基于同一批用例）")
    lines.append(f"- 原始结果：[{results_path.name}](file://{results_path.resolve()})")
    lines.append("")

    # 结论先行
    lines.append("## 一、结论")
    lines.append("")
    lines.append(_recommend(summary))
    lines.append("")
    if mode != "real":
        lines.append(
            "> **数据真实性声明**：本次 LLM 决策层为确定性回放（`ReplayLLM`），"
            "真实 DeepSeek 账户实测返回 HTTP 402 `Insufficient Balance`，因此**未执行真实模型评测**。"
            "本报告的通过率、延迟、CPU 反映的是 Agent 编排、MCP 协议与工具契约质量，"
            "**不能解读为某个模型的语义准确率**。真实模式复跑："
            "`EVAL_MODE=real DEEPSEEK_API_KEY=<可用key> ./evals/promptfoo/run_eval.sh`。"
        )
        lines.append("")

    # 版本配置
    lines.append("## 二、被测版本配置")
    lines.append("")
    lines.append("| 版本 | 展示名 | 最大步数 | 可用工具 | 版本定位 |")
    lines.append("| :--- | :--- | ---: | :--- | :--- |")
    for variant in variants:
        sample = next(row for row in rows if row.variant == variant)
        meta = sample.metadata
        lines.append(
            f"| `{variant}` | {disp(variant)} | {meta.get('max_steps', '-')} "
            f"| {', '.join(meta.get('available_tools') or []) or '-'} "
            f"| {meta.get('description', '-')} |"
        )
    lines.append("")
    lines.append(
        "三个版本共用同一份 Agent 实现（`src/agent_client.py`），差异仅来自运行时策略；"
        "适配器通过 `config.variant` 同时接入全部版本，执行层刻意串行（maxConcurrency=1），"
        "以保证 CPU / RSS 等资源指标不被并发互相污染。新增版本不需要改评测代码。"
    )
    lines.append("")

    # 指标对比
    lines.append("## 三、量化指标对比")
    lines.append("")
    lines.append("| 版本 | 用例通过率（准确率口径） | 功能覆盖率 | 断言通过/总数 | P50 延迟 | P95 延迟 | 平均 CPU | 子进程 CPU | 峰值 RSS |")
    lines.append("| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for variant in variants:
        item = summary[variant]
        assertion_total = sum(value["total"] for value in item["assertion_metrics"].values())
        assertion_pass = sum(value["pass"] for value in item["assertion_metrics"].values())
        lines.append(
            f"| {disp(variant)} | {item['passed']}/{item['cases']}（{item['case_pass_rate']:.0%}） "
            f"| {item['categories_covered']}/{item['categories_total']}（{item['category_coverage']:.0%}） "
            f"| {assertion_pass}/{assertion_total} "
            f"| {_fmt_ms(item['latency_p50_ms'])} ms | {_fmt_ms(item['latency_p95_ms'])} ms "
            f"| {_fmt_ms(item['cpu_avg_ms'])} ms | {_fmt_ms(item['child_cpu_avg_ms'])} ms "
            f"| {item['rss_peak_kb'] / 1024:.0f} MB |"
        )
    lines.append("")
    lines.append(
        "口径说明：「用例通过率（准确率口径）」= 全部断言通过的用例数 / 用例总数，"
        "不是语义准确率，也不是断言级通过比例；功能覆盖率只统计「类别内全部用例通过」的类别；"
        "延迟为端到端墙钟耗时（含 MCP 子进程启动），CPU 为进程 CPU 增量，RSS 为 Python worker 进程峰值。"
    )
    lines.append("")

    # 断言维度
    lines.append("## 四、断言维度通过率")
    lines.append("")
    metric_names = sorted({name for item in summary.values() for name in item["assertion_metrics"]})
    header = "| 版本 | " + " | ".join(metric_names) + " |"
    separator = "| :--- | " + " | ".join(["---:"] * len(metric_names)) + " |"
    lines.append(header)
    lines.append(separator)
    for variant in variants:
        cells = []
        for name in metric_names:
            value = summary[variant]["assertion_metrics"].get(name)
            cells.append(f"{value['pass']}/{value['total']}" if value else "-")
        lines.append(f"| {disp(variant)} | " + " | ".join(cells) + " |")
    lines.append("")
    lines.append(
        "维度定义：`content` 内容正确性（contains/not-contains）、`trace` 工具轨迹、"
        "`execution` 执行完整性、`safety` 安全与可读性、`performance` 延迟阈值。"
    )
    lines.append("")

    # 差异明细
    lines.append("## 五、差异案例明细")
    lines.append("")
    if not diffs:
        lines.append("本次所有版本在所有用例上的结论与输出完全一致，无差异案例。")
    else:
        lines.append("| 用例 | 描述 | 差异类型 | " + " | ".join(disp(name) for name in variants) + " |")
        lines.append("| :--- | :--- | :--- | " + " | ".join(["---"] * len(variants)) + " |")
        for diff in diffs:
            cells = []
            for variant in variants:
                status = diff["statuses"].get(variant)
                mark = "通过" if status else ("失败" if status is False else "-")
                cells.append(mark)
            kinds = []
            if diff["status_diverged"]:
                kinds.append("通过状态")
            if diff["output_diverged"]:
                kinds.append("输出内容")
            lines.append(
                f"| {diff['case_id']} | {diff['description']} | {' + '.join(kinds)} | "
                + " | ".join(cells)
                + " |"
            )
        lines.append("")
        lines.append("### 输出差异摘录")
        lines.append("")
        for diff in diffs:
            if not diff["output_diverged"]:
                continue
            lines.append(f"**{diff['case_id']}**")
            for variant in variants:
                if variant in diff["outputs"]:
                    lines.append(f"- `{disp(variant)}`：{diff['outputs'][variant]}")
            lines.append("")
    lines.append("")

    # 优劣分析
    lines.append("## 六、优劣分析与选型建议")
    lines.append("")
    for line in _build_analysis(summary, rows):
        lines.append(f"- {line}")
    lines.append("")
    lines.append(f"**建议**：{_recommend(summary)}")
    lines.append("")

    # 复现与扩展
    lines.append("## 七、复现与扩展")
    lines.append("")
    lines.append("```bash")
    lines.append("# 回放模式（默认，确定可复现，无需 API Key）")
    lines.append("./evals/promptfoo/run_eval.sh")
    lines.append("")
    lines.append("# 真实模型模式（需要可用额度）")
    lines.append("EVAL_MODE=real ./evals/promptfoo/run_eval.sh")
    lines.append("")
    lines.append("# 可选：校验两次独立执行的可复现性")
    lines.append("cp reports/promptfoo-results.json /tmp/run-a.json")
    lines.append("./evals/promptfoo/run_eval.sh")
    lines.append(".venv/bin/python scripts/build_report.py --results reports/promptfoo-results.json \\")
    lines.append("  --cases tests/cases.yaml --out-dir reports --baseline /tmp/run-a.json")
    lines.append("```")
    lines.append("")
    lines.append(
        "新增场景：在 [cases.yaml](file://"
        + str(cases_path.resolve())
        + ") 末尾追加一条用例即可，"
        "无需修改 Provider 或断言代码；新增版本：在 [variants.py](file://"
        + str((Path(__file__).resolve().parents[1] / "providers" / "variants.py"))
        + ") 注册 AgentVariant，并在 promptfooconfig.yaml 增加一个 provider 条目。"
    )
    lines.append("")

    if determinism:
        lines.append("## 八、可复现性校验")
        lines.append("")
        consistent = determinism["consistent_records"]
        total = determinism["common_records"]
        lines.append(
            f"两次独立执行的可比记录 {total} 条，其中 **{consistent}/{total}** 的"
            "输出文本、工具轨迹与通过结论完全一致（延迟与 CPU 不参与比较）。"
        )
        lines.append("")
        if determinism["differences"]:
            lines.append("存在差异的记录：")
            for item in determinism["differences"]:
                lines.append(f"- `{item['variant']}` / {item['case_id']}")
            lines.append("")
            lines.append("差异说明：回放模式下仍出现差异，通常意味着工具调用依赖了外部可变状态，需优先排查。")
        else:
            lines.append("结论：回放模式下同一用例的编排结果可重复，满足「评测过程可复现」要求。")
        lines.append("")

    # 盲区
    lines.append("## 九、盲区与风险提示")
    lines.append("")
    lines.append("- **模型能力未评测**：回放模式固定了 LLM 决策，无法反映真实模型的语义理解、指令跟随与幻觉概率。")
    lines.append("- **版本差异范围有限**：三个版本共用同一份 `src/agent_client.py`，差异仅来自步数预算、工具白名单；不代表历史代码版本或模型版本对比。")
    lines.append("- **资源指标口径**：Python Provider 是常驻 worker，峰值 RSS 为进程级高水位，首次调用含依赖导入开销；CPU 增量包含 MCP 子进程通信，但不含真实网络等待。")
    lines.append("- **稳定性未评估**：本次 `repeat=1`，未计算多次重复的一致率；需要稳定性结论时应改为 `repeat: 3` 并比较轮次差异。")
    lines.append(f"- **样本量**：{len({row.case_id for row in rows})} 条用例覆盖 {len({row.category for row in rows})} 个类别，属于冒烟级规模，不足以支撑统计显著性；结论只适合版本间横向比较。")
    lines.append("- **环境差异**：本地 macOS 与 CI Linux 的进程启动、RSS 统计口径不同，跨环境比较性能数字没有意义。")
    lines.append("")

    # 逐用例明细：证明"每个用例 × 每个版本"都有独立采集，而不是只有聚合值
    lines.append("## 十、附录：逐用例执行明细")
    lines.append("")
    lines.append("| 用例 | 版本 | 结果 | 延迟 | 进程 CPU | 子进程 CPU | 工具轨迹 |")
    lines.append("| :--- | :--- | :--- | ---: | ---: | ---: | :--- |")
    for row in sorted(rows, key=lambda item: (item.case_id, item.variant)):
        tools = " → ".join(row.metadata.get("tools_called") or []) or "-"
        lines.append(
            f"| {row.case_id} | {row.variant_label} | {'通过' if row.passed else '失败'} "
            f"| {_fmt_ms(row.latency_ms)} ms | {_fmt_ms(float(row.metadata.get('cpu_ms', 0)))} ms "
            f"| {_fmt_ms(float(row.metadata.get('child_cpu_ms', 0)))} ms | {tools} |"
        )
    lines.append("")
    lines.append(
        "完整逐用例数据（含输出全文）见同目录 `per-case-results.csv`；"
        "原始断言与报文见 `promptfoo-results.json`。"
    )
    return "\n".join(lines)


def main() -> None:
    """命令行入口：读结果 → 聚合 → 渲染 → 写三份报告。

    :raises SystemExit: 结果文件缺失 results 记录，或 argparse 参数不合法
    副作用：在 --out-dir 下覆盖写 version-comparison.md / .json / per-case-results.csv
    """
    parser = argparse.ArgumentParser(description="生成 promptfoo 多版本对比报告")
    parser.add_argument("--results", required=True, help="promptfoo 输出的 JSON 结果")
    parser.add_argument("--cases", required=True, help="用例集 YAML，用于计算哈希")
    parser.add_argument("--out-dir", required=True, help="报告输出目录")
    parser.add_argument("--promptfoo-version", default="0.127.0")
    parser.add_argument(
        "--baseline",
        help="可选：上一次执行的 JSON 结果，用于校验两次运行的可复现性",
    )
    args = parser.parse_args()

    results_path = Path(args.results)
    cases_path = Path(args.cases)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    rows = _load_rows(results_path)
    variants = list(dict.fromkeys(row.variant for row in rows))
    summary = _aggregate(rows)
    diffs = _diff_cases(rows, variants)
    determinism = _determinism(rows, _load_rows(Path(args.baseline))) if args.baseline else None

    markdown = _render_markdown(
        summary, diffs, rows, results_path, cases_path, args.promptfoo_version, determinism
    )
    (out_dir / "version-comparison.md").write_text(markdown, encoding="utf-8")

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "promptfoo_version": args.promptfoo_version,
        "variants": variants,
        "summary": summary,
        "diffs": diffs,
        "determinism": determinism,
    }
    (out_dir / "version-comparison.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    with (out_dir / "per-case-results.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "case_id",
                "category",
                "variant",
                "passed",
                "latency_ms",
                "cpu_ms",
                "child_cpu_ms",
                "max_rss_kb",
                "tools_called",
                "output",
            ]
        )
        for row in rows:
            writer.writerow(
                [
                    row.case_id,
                    row.category,
                    row.variant,
                    row.passed,
                    round(row.latency_ms, 2),
                    row.metadata.get("cpu_ms", ""),
                    row.metadata.get("child_cpu_ms", ""),
                    row.metadata.get("max_rss_kb", ""),
                    "|".join(row.metadata.get("tools_called", [])),
                    " ".join(row.output.split()),
                ]
            )

    print(f"已生成: {out_dir / 'version-comparison.md'}")
    print(f"已生成: {out_dir / 'version-comparison.json'}")
    print(f"已生成: {out_dir / 'per-case-results.csv'}")


if __name__ == "__main__":
    main()
