"""导出：把一次执行转成 JSON / Markdown。

设计边界
--------
- 只做结构整形与渲染，不重新判定（判定结论已在 services/runs.get_run 里算好）；
- JSON 字段与既有 `deepeval-report/report.json` 对齐（case_id / success /
  latency_ms / steps / tools_called / expected_tools），便于沿用现有阅读与对比习惯；
- Markdown 面向人读：概览 → 逐条结果 → 失败原因与建议。
"""
from __future__ import annotations

from typing import Any

from test_platform.config import now


def build_export(run: dict[str, Any]) -> dict[str, Any]:
    """产出可序列化的导出结构。

    字段名刻意与既有 ``deepeval-report/report.json`` 对齐（``actual_output`` /
    ``tools_called`` / ``success``），这样历史报告与新平台的导出能用同一套脚本对比。
    """
    results = []
    for item in run["results"]:
        results.append(
            {
                "case_id": item["case_id"],
                "name": item["name"],
                "severity": item["severity"],
                "input": item["input"],
                "actual_output": item["answer"],
                "success": bool(item["success"]),
                "latency_ms": item["latency_ms"],
                "steps": item["steps"],
                # 工具轨迹只导出工具名序列：参数级细节在页面"原始日志"里，不进导出契约
                "tools_called": [str(trace.get("tool", "")) for trace in item["trace"]],
                "expected_tools": item["expected_tools"],
                # 保留机器可读的差异类型（missing/extra/...），中文标签只用于界面
                "diff_kinds": item["kinds"],
            }
        )
    return {
        "meta": {
            "run_id": run["id"],
            "generated_at": now(),
            "mode": run["mode"],
            "status": run["status"],
            "dataset_size": run["total"],
            "command": f"flomo-mcp 测试平台 · 执行 #{run['id']}",
        },
        "summary": {
            "total": run["total"],
            "passed": run["passed"],
            "failed": run["failed"],
            "pass_rate": run["pass_rate"],
            "p0_failed": run["p0_failed"],
            "elapsed_ms": run["elapsed_ms"],
        },
        "results": results,
    }


def render_markdown(run: dict[str, Any]) -> str:
    """渲染人读版本：概览 + 逐条结果 + 失败建议。

    刻意保持线性结构（不嵌套折叠）：导出文件常被贴进工单或 IM，
    嵌套在纯文本里会丢失层次，反而更难读。
    """
    lines = [
        f"# 执行 #{run['id']} 报告",
        "",
        f"- 生成时间：{now()}",
        f"- 状态：{run['status']}",
        f"- 模式：{'离线（确定性判定）' if run['mode'] == 'offline' else '真实'}",
        f"- 通过率：{run['passed']}/{run['total']}（{run['pass_rate']}%）",
        f"- 总耗时：{run['elapsed_ms'] / 1000:.1f} 秒（单条均值 {run['avg_ms'] / 1000:.1f} 秒）",
        f"- P0 失败：{'、'.join(run['p0_failed']) if run['p0_failed'] else '无'}",
        "",
    ]
    if run.get("error"):
        lines += [f"> 执行中断：{run['error']}", ""]

    lines += [
        "## 用例结果",
        "",
        "| 状态 | 编号 | 场景 | 耗时 | 步数 | 期望工具 | 实际工具 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in run["results"]:
        actual = [str(trace.get("tool", "")) for trace in item["trace"]]
        # 表格列固定 7 列：手机/IM 里横向滚动可控；空轨迹统一写"不调用工具"而非留空
        lines.append(
            "| {status} | {cid} | {name} | {cost} | {steps} | {exp} | {act} |".format(
                status="通过" if item["success"] else "未通过",
                cid=item["case_id"],
                name=item["name"],
                cost=f"{item['latency_ms'] / 1000:.1f}s",
                steps=item["steps"],
                exp=" → ".join(item["expected_tools"]) or "不调用工具",
                act=" → ".join(actual) or "不调用工具",
            )
        )

    failed = [item for item in run["results"] if not item["success"]]
    if failed:
        lines += ["", "## 失败详情", ""]
        for item in failed:
            lines += [
                f"### {item['case_id']} {item['name']}",
                "",
                f"- 期望工具：{' → '.join(item['expected_tools']) or '不调用工具'}",
                f"- 实际工具：{' → '.join(str(t.get('tool', '')) for t in item['trace']) or '不调用工具'}",
                f"- 差异类型：{'、'.join(item['kinds']) or '无'}",
                f"- 最终回答：{item['answer'] or '（没有产生最终回答）'}",
                f"- 建议：{item['suggestion'] or '无'}",
                "",
            ]
    return "\n".join(lines) + "\n"


__all__ = ["build_export", "render_markdown"]
