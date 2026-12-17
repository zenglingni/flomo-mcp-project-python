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
        # 空样本返回 0.0 而不是抛错：报告必须能在"一条都没跑"的情况下生成，
        # 否则最需要看报告的时候（全挂/全跳过）反而拿不到输出。
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        # 单样本时插值公式的分母会退化成 0，单独短路
        return ordered[0]
    # 位置用 (n-1)*ratio 而不是 n*ratio：这样 ratio=1.0 恰好落在最后一个样本上，
    # 不会溢出索引，也让 P50/P95 的口径与 numpy.percentile 默认一致。
    position = (len(ordered) - 1) * ratio
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    # 线性插值：小样本下比"最近秩"稳定（后者会在两个样本之间整体跳变），
    # 便于同机跨次对比趋势。
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def _metric_rows(result: Any) -> List[Dict[str, Any]]:
    """从 DeepEval 的 EvaluationResult 抽取每用例每指标的结果。

    直接读 `metrics_data` 而不是重新计算：报告必须反映"DeepEval 实际判定"，
    否则自检与门禁会各说各话。
    """
    rows: List[Dict[str, Any]] = []
    # 全部用 getattr + 缺省值：DeepEval 的 EvaluationResult 字段在不同小版本间有增删，
    # 报告生成不该因为某个字段改名就整批失败（那会把"评测已完成"的结果一起丢掉）。
    for test_result in getattr(result, "test_results", []) or []:
        case_input = getattr(test_result, "input", "")
        for metric_data in getattr(test_result, "metrics_data", []) or []:
            rows.append(
                {
                    "case": case_input,
                    "metric": getattr(metric_data, "name", "?"),
                    "score": float(getattr(metric_data, "score", 0.0) or 0.0),
                    # success 与 threshold 一并留档：只存分数的话，事后无法判断
                    # 某条 0 分是"低于门槛"还是"被 error_config 兜底判失败"。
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
    # 场景通过率的口径：分母是"实际执行过的场景数"而非用例总数，
    # 因为未注册/漏实现的场景在 runner 里已被 assert_registry_consistent 拦住，
    # 能走到这里的 observations 就是全部应有场景。
    durations = [item.duration_ms for item in observations]
    passed = [item for item in observations if item.passed]
    # boundary 从元数据读而不是另维护一份清单：场景的"是否边界"只有一个真相来源，
    # 两处维护迟早会漂移，导致报告里边界覆盖率虚高。
    boundary = [
        item for item in observations if next(s for s in SCENARIOS if s.scenario_id == item.scenario_id).boundary
    ]

    # 分类口径：按 item.category 分桶，label 取自 CATEGORIES（与 cases.py 同一份定义），
    # 保证 markdown 表格里的中文标签不会和执行器的类别字符串脱节。
    by_category: Dict[str, Dict[str, Any]] = {}
    for item in observations:
        bucket = by_category.setdefault(item.category, {"total": 0, "passed": 0, "label": CATEGORIES[item.category]})
        bucket["total"] += 1
        bucket["passed"] += 1 if item.passed else 0
    for bucket in by_category.values():
        # 分类通过率单独存在桶里而不是渲染时现算：JSON 消费者（门禁/趋势）也要用同一个口径
        bucket["rate"] = bucket["passed"] / bucket["total"] if bucket["total"] else 0.0

    # 吞吐只从 PERF-01 的 extra 里取，不重新汇总各场景耗时算：
    # 两者口径不同（前者是并发区间内的完成速率，后者是端到端单请求耗时），
    # 混算会得到一个既不是吞吐也不是延迟的中间数。
    perf = next((item for item in observations if item.scenario_id == "PERF-01"), None)
    perf_extra = perf.extra if perf else {}
    # "异常注入符合预期率"只统计 error + retry 两类：这两类场景的期望结果本身就是"报错"，
    # 若把它们算进"正常路径错误率"，报告会显示大量"错误"，掩盖真正的失败。
    injected = [item for item in observations if item.category in {"error", "retry"}]
    injected_expected = [item for item in injected if item.passed]

    metric_rows = _metric_rows(result)
    # "不适用"行必须剔除分母：一条场景只由所属类别的指标评审，其余 5 个指标会返回 1.0，
    # 若把它们计入分母，指标通过率会恒接近 100%，失去检出能力。
    applicable = [row for row in metric_rows if not row["reason"].startswith("不适用")]
    metric_pass = [row for row in applicable if row["success"]]

    # 失败详情把"执行器的判定"和"指标的复核结论"并排放：
    # 两者不一致本身就是重要线索（执行器说过了但指标说不过，说明执行器的断言写得不够严）。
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
        # 时间用带时区的本地时间（astimezone()）：报告要跨时区对照 CI 日志，
        # 只写 naive 时间会在跨机器比较时差出几个小时且无从判断。
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "summary": {
            "scenarios": len(observations),
            "passed": len(passed),
            "pass_rate": len(passed) / len(observations) if observations else 0.0,
            "boundary_scenarios": len(boundary),
            "boundary_passed": sum(1 for item in boundary if item.passed),
            # 框架描述写死在载荷里：报告脱离仓库单独传阅时，
            # 读者仍能知道"这些分数是确定性规则算的，没有 LLM 参与"，避免误读为语义评测。
            "framework": "DeepEval 4.x（自定义确定性指标，零 LLM 调用）",
        },
        "by_category": by_category,
        "latency_ms": {
            # samples 一并输出：P95 只有在样本量足够时才可解释，
            # 少了这个数，读者无法判断 P99 是不是"由 3 个样本插值出来的"。
            "samples": len(durations),
            "p50": round(percentile(durations, 0.50), 2),
            "p95": round(percentile(durations, 0.95), 2),
            "p99": round(percentile(durations, 0.99), 2),
            "max": round(max(durations), 2) if durations else 0.0,
        },
        "throughput": {
            # 单位在字段名与渲染里双重声明（rps / _ms）：只靠表头说明时，
            # JSON 消费方极易把毫秒当秒用。
            "rps": perf_extra.get("throughput_rps", 0.0),
            "worst_ms": perf_extra.get("worst_ms", 0.0),
            "concurrency": len(perf_extra.get("latencies_ms", [])),
            "per_request_ms": perf_extra.get("latencies_ms", []),
        },
        "error_rate": {
            # 口径说明（易误读，故在此写明）：
            # normal_path_errors 只排除 error 类，retry 类失败仍会被计入正常路径错误；
            # 而 injected_cases 统计的是 error + retry。两个口径略有差异，
            # 是有意保守（宁可把重试类问题也暴露在"正常路径"里），不是笔误。
            "normal_path_errors": sum(1 for item in observations if not item.passed and item.category not in {"error"}),
            "injected_cases": len(injected),
            "injected_as_expected": len(injected_expected),
            "injected_expected_rate": len(injected_expected) / len(injected) if injected else 0.0,
        },
        "metrics": {
            # rows 保留"不适用"行：它是"某指标确实被调用过"的证据，
            # 若全部过滤掉，指标未被触达和指标不适用就无法区分。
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
        # 覆盖度可能不可用（未安装 coverage / 子进程失败 / 主动跳过），
        # 缺省给空 dict 而不是 None：下游渲染统一按 dict 取值，少一层判空分支。
        "coverage": coverage or {},
        "failures": failures,
        "observations": [
            {
                "scenario_id": item.scenario_id,
                "category": item.category,
                "passed": item.passed,
                "detail": item.detail,
                # 耗时只保留两位小数：JSON 里保留浮点尾部噪声会让 diff 变得不可读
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

    # 每条建议都必须"有动作、有依据"：泛泛而谈的"建议加强测试"没有任何价值，
    # 所以下面每条都由一个实测阈值触发，且触发条件与阈值同时可在报告里查到。
    if summary["pass_rate"] < 1.0:
        # 点名失败场景 ID 而不是只说"有失败"：读者能直接跳到第 5 节对照证据定位
        failed = ", ".join(item["scenario_id"] for item in payload["failures"])
        items.append(f"先修失败场景：{failed}。逐条对照报告的失败详情定位，不要靠重跑碰运气。")

    if latency["p95"] > 500:
        # 明确写"不能直接当阈值"：本机数据受并发场景与机器空闲度影响，
        # 若读者把它当 CI 预算抄走，换台机器就会出现莫名其妙的红。
        items.append(
            f"P95 场景耗时 {latency['p95']:.0f}ms 偏高，建议在 CI 上单独跑一次基线并据此设预算；"
            "本机数据受并发场景影响，不能直接当阈值。"
        )

    percent = coverage.get("percent_covered")
    # 先判类型再比较：覆盖度可能整个缺失（不可用），直接比较会抛 TypeError 让报告生成失败。
    if isinstance(percent, (int, float)) and percent < 90:
        items.append(f"覆盖度 {percent:.1f}% 低于 90% 目标，优先补 GET 推送流与重试退避的异常分支。")

    if not payload["self_check"]["passed"] == payload["self_check"]["total"]:
        # 自检不过时其它数字一律不可信，这条建议要在语义上压过前面几条
        items.append("指标判别力自检未全通过：指标本身可能有 bug，修复前不要采信任何通过率。")

    if payload["throughput"]["rps"] and payload["throughput"]["rps"] < 20:
        # 先判非零：吞吐为 0 通常意味着 PERF-01 没跑或采集失败，
        # 那种情况下给"吞吐偏低"的建议会误导人往性能方向排查。
        items.append("并发吞吐低于 20 req/s，建议检查是否被 GET 推送流或日志 I/O 拖慢。")

    # 固定收尾条目：防止读者把本报告的"准确率"误当成 Agent 回答质量分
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
        # 两个条件必须同时满足：场景全通过 + 自检全通过。
        # 只看场景通过率是不够的——指标若失去判别力，"全通过"本身就不可信，
        # 这正是很多测试体系在指标退化后依然报绿的原因。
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
        # 表格里的 | 会把单元格切断，先替换成 / 再输出，
        # 否则某些证据文本（如 "a||b"）会让整张表错位，报告直接不可读。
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
    # 目录可能不存在：允许用户用 --output-dir 指定任意路径，这里代为创建，
    # 免得把"目录没建"这种无关错误伪装成评测失败。
    output_dir.mkdir(parents=True, exist_ok=True)
    # 文件名固定（不带时间戳）：便于 CI 里按固定路径上传制品与做跨次趋势对比；
    # 需要历史留档时由调用方按运行号分目录。
    md_path = output_dir / "streamable_http_report.md"
    json_path = output_dir / "streamable_http_report.json"
    # 两个文件都显式指定 utf-8：报告含中文，依赖系统默认编码在 CI 容器上会写成乱码。
    md_path.write_text(render_markdown(payload, observations), encoding="utf-8")
    # JSON 用 indent=2 而不是压缩：这份文件要被人工 review 与 diff，
    # 单行输出会让"这次哪条场景的耗时变了"完全看不出来。
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return md_path, json_path
