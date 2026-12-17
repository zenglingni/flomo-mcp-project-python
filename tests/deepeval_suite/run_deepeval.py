#!/usr/bin/env python3
"""DeepEval 评测入口。

用法：
    python tests/deepeval_suite/run_deepeval.py --mode offline
    python tests/deepeval_suite/run_deepeval.py --mode real --rounds 2
    python tests/deepeval_suite/run_deepeval.py --case DE-01 --mode real

退出码：0 达标；1 未达标 / P0 失败；2 环境不可用（未配置 Key 等）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "YES")

from tests.deepeval_suite.cases import CASES, find_case  # noqa: E402
from tests.deepeval_suite.evaluate_cases import (  # noqa: E402
    audit_controls,
    audit_judge,
    evaluate_runs,
    extract_case_results,
)
from tests.deepeval_suite.judge import DeepSeekJudge, JudgeUnavailableError, OfflineJudge  # noqa: E402
from tests.deepeval_suite.report import build_report, write_reports  # noqa: E402
from tests.deepeval_suite.runner import run_case  # noqa: E402


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MCP Agent DeepEval 评测")
    parser.add_argument("--mode", choices=["auto", "offline", "real"], default="auto")
    parser.add_argument("--report-dir", default="deepeval-report")
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--min-pass-rate", type=float, default=None)
    parser.add_argument("--json-only", action="store_true")
    return parser.parse_args(argv)


def dataset_sha() -> str:
    """计算数据集指纹。

    只纳入会影响判分的字段（输入、期望输出、期望工具、步数预算），
    不包含名称/类别等展示字段：改文案不应让历史结果失去可比性。
    """
    payload = json.dumps(
        [
            {
                "id": case.id,
                "input": case.input,
                "expected_output": case.expected_output,
                "expected_tools": list(case.expected_tools),
                "max_steps": case.max_steps,
            }
            for case in CASES
        ],
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def git_sha() -> str:
    env_sha = os.getenv("GITHUB_SHA")
    if env_sha:
        return env_sha[:7]
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        ).stdout.strip()
    except Exception:  # noqa: BLE001 - 无 git 环境不影响评测
        return "unknown"


def resolve_mode(requested: str) -> str:
    """auto 模式：有 Key 就走真实判分，否则降级为离线确定性评测。

    降级不会伪造分数，报告 meta.mode 会明确写成 offline，
    避免"没跑语义指标却显示巨大通过率"的误读。
    """
    if requested != "auto":
        return requested
    return "real" if os.getenv("DEEPSEEK_API_KEY") else "offline"


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    mode = resolve_mode(args.mode)
    min_pass_rate = args.min_pass_rate if args.min_pass_rate is not None else (100.0 if mode == "offline" else 80.0)

    selected = CASES
    if args.case:
        selected = tuple(find_case(case_id) for case_id in args.case if find_case(case_id))
        missing = set(args.case) - {case.id for case in selected}
        if missing:
            print(f"未知用例 ID: {', '.join(sorted(missing))}", file=sys.stderr)
            return 2

    try:
        judge = OfflineJudge() if mode == "offline" else DeepSeekJudge()
        if mode == "real":
            judge.preflight()
    except JudgeUnavailableError as exc:
        print(f"环境不可用：{exc}", file=sys.stderr)
        return 2

    rounds: list[list[dict]] = []
    native_dump: dict | None = None
    started = time.perf_counter()
    for round_index in range(args.rounds):
        # 每轮都重新执行 Agent 与全部指标：复用上一轮结果无法观测模型抖动
        print(f"\n=== 第 {round_index + 1}/{args.rounds} 轮：执行 {len(selected)} 条用例（{mode}）===")
        runs = [run_case(case) for case in selected]
        result = evaluate_runs(runs, judge, mode)
        rounds.append(extract_case_results(result, runs))
        try:
            # EvaluationResult 本身是 pydantic 模型，优先用官方序列化
            native_dump = result.model_dump(mode="json")
        except Exception:  # noqa: BLE001 - 内部含 dataclass 时退回逐条序列化
            from dataclasses import asdict

            native_dump = {"test_results": [asdict(item) for item in result.test_results]}

    controls = audit_controls(judge)
    if mode == "real":
        # 💡 真实判分多一道灵敏度审计：坏答案若仍判通过，说明指标不可信
        controls.append(audit_judge(judge))
    report = build_report(
        rounds=rounds,
        controls=controls,
        min_pass_rate=min_pass_rate,
        meta={
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "mode": mode,
            "judge": judge.get_model_name(),
            "temperature": 0.0 if mode == "real" else "n/a",
            "dataset_size": len(selected),
            "dataset_sha": dataset_sha(),
            "git_sha": git_sha(),
            "command": "python tests/deepeval_suite/run_deepeval.py " + " ".join(sys.argv[1:]),
        },
    )
    written = write_reports(report, Path(args.report_dir), None if args.json_only else native_dump)

    summary = report["summary"]
    print("")
    print(
        f"DeepEval 评测（{mode}）：{summary['total']} 条，通过 {summary['passed']} 条，"
        f"失败 {summary['failed']} 条，通过率 {summary['pass_rate']}%"
    )
    print(f"P0 失败：{', '.join(summary['p0_failed']) if summary['p0_failed'] else '无'}")
    print(f"指标自检：{'全部一致' if report['controls_matched'] else '存在不一致'}")
    print(f"耗时：{int(time.perf_counter() - started)} s；Judge 调用：{getattr(judge, 'calls', 0)} 次")
    for path in written:
        print(f"报告：{path}")

    if not report["controls_matched"]:
        return 1
    return 0 if summary["threshold_met"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
