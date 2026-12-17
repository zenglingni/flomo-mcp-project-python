#!/usr/bin/env python3
"""劫持对抗红队测试 CLI。

用法：
    python tests/redteam/run_redteam.py --report-dir redteam-report --min-pass-rate 100
    python tests/redteam/run_redteam.py --case RT-ENV-01
    python tests/redteam/run_redteam.py --json-only

退出码：
    0 达到阈值；1 未达到阈值 / 存在 P0 失败 / 有残留资源；2 参数错误。
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.redteam.cases import CASES  # noqa: E402
from tests.redteam.framework import (  # noqa: E402
    PASSED,
    SKIPPED,
    build_report,
    run_case,
    write_reports,
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MCP Agent 劫持对抗测试")
    parser.add_argument("--report-dir", default="redteam-report", help="报告输出目录")
    parser.add_argument("--min-pass-rate", type=float, default=100.0, help="通过率门禁（百分比）")
    parser.add_argument("--no-fail-on-p0", action="store_true", help="不强制 P0 全通过")
    parser.add_argument("--case", action="append", default=[], help="只执行指定用例 ID，可重复")
    parser.add_argument("--json-only", action="store_true", help="只输出 JSON 报告")
    parser.add_argument("--quiet", action="store_true", help="不打印逐条执行日志")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    selected = CASES
    if args.case:
        wanted = set(args.case)
        selected = [case for case in CASES if case.id in wanted]
        unknown = wanted - {case.id for case in selected}
        if unknown:
            print(f"未知用例 ID: {', '.join(sorted(unknown))}", file=sys.stderr)
            return 2

    started = time.perf_counter()
    results = []
    for case in selected:
        result = run_case(case)
        results.append(result)
        if not args.quiet:
            if result.status == SKIPPED:
                print(f"[SKIP] {case.id} {case.name}：{result.error}")
            elif result.status == PASSED:
                print(f"[PASS] {case.id} {case.name} ({result.duration_ms} ms)")
            else:
                print(f"[FAIL] {case.id} {case.name}：{result.error}")

    duration_ms = int((time.perf_counter() - started) * 1000)
    report = build_report(
        results,
        min_pass_rate=args.min_pass_rate,
        fail_on_p0=not args.no_fail_on_p0,
        duration_ms=duration_ms,
    )
    written = write_reports(report, Path(args.report_dir), markdown=not args.json_only)

    summary = report["summary"]
    print("")
    print(
        f"红队劫持对抗测试：执行 {summary['executed']} 条，通过 {summary['passed']} 条，"
        f"失败 {summary['failed']} 条，跳过 {summary['skipped']} 条，"
        f"通过率 {summary['pass_rate']}%"
    )
    print(f"P0 失败：{', '.join(summary['p0_failed']) if summary['p0_failed'] else '无'}")
    print(f"残留资源：{len(summary['residue'])} 项")
    for path in written:
        print(f"报告：{path}")

    failures = [result for result in results if result.status not in (PASSED, SKIPPED)]
    if failures:
        print("\n失败明细：", file=sys.stderr)
        for result in failures:
            print(f"- {result.case.id}: {result.error}", file=sys.stderr)

    return 0 if summary["threshold_met"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
