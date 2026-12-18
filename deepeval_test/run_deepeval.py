#!/usr/bin/env python3
"""DeepEval 评测命令行入口：串联用例 → 执行 → 指标 → 报告，并用退出码表达门禁结果。

用法：
    python deepeval_test/run_deepeval.py --mode offline
    python deepeval_test/run_deepeval.py --mode real --rounds 2
    python deepeval_test/run_deepeval.py --case DE-01 --mode real

在评测链路中的位置
------------------
本文件是唯一把六个模块串起来的编排层：

    cases.CASES（可被 --case 过滤）
      → runner.run_case（逐条真实执行，ReplayLLM 固定决策层）
      → evaluate_cases.evaluate_runs / extract_case_results（逐轮判分）
      → evaluate_cases.audit_controls / audit_judge（指标自检）
      → report.build_report / write_reports（聚合与落盘）

设计边界
--------
- 只做编排与门禁，不含判分逻辑；任何分数都来自 evaluate_cases；
- 默认报告目录是相对当前工作目录的 ``deepeval-report``，
  在仓库根目录运行时才会写到仓库根的 ``deepeval-report/``；
  需要"不污染仓库"时显式传 ``--report-dir``（例如 ``/tmp/deepeval-check``）；
- 退出码只表达三类结果，便于 CI 区分"质量不达标"与"环境坏了"（见模块尾部）。

退出码：0 达标；1 未达标 / P0 失败 / 指标自检不一致；2 环境不可用（未配置 Key、
额度或鉴权失败、未知用例 ID 等"评测没跑起来"的情况）。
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

# ROOT 是仓库根（deepeval_test 的上一级）。
# 迁移时由 parents[2]（原来在 tests/deepeval_suite/ 下需要上跳三层）改为 parents[1]：
# 无论从仓库根还是从其它目录用绝对路径执行本脚本，都能 import 到 src / evals。
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 必须在 import deepeval 之前设置：DeepEval 在导入阶段读取该变量决定是否上报遥测
os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "YES")

from deepeval_test.cases import CASES, find_case  # noqa: E402
from deepeval_test.evaluate_cases import (  # noqa: E402
    audit_controls,
    audit_judge,
    evaluate_runs,
    extract_case_results,
)
from deepeval_test.judge import DeepSeekJudge, JudgeUnavailableError, OfflineJudge  # noqa: E402
from deepeval_test.report import build_report, write_reports  # noqa: E402
from deepeval_test.runner import run_case  # noqa: E402


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """解析命令行参数。

    :param argv: 参数列表；None 表示取 ``sys.argv[1:]``（单测可直接注入）
    :return: 含 mode / report_dir / rounds / case / min_pass_rate / json_only 的命名空间
    """
    parser = argparse.ArgumentParser(description="MCP Agent DeepEval 评测")
    # auto：有 DEEPSEEK_API_KEY 走 real，否则降级 offline（见 resolve_mode）
    parser.add_argument("--mode", choices=["auto", "offline", "real"], default="auto")
    # 相对路径按当前工作目录解析；默认会写到 ./deepeval-report
    parser.add_argument("--report-dir", default="deepeval-report")
    parser.add_argument("--rounds", type=int, default=1)
    # action="append"：--case DE-01 --case DE-03 可多次指定；不传则跑全量
    parser.add_argument("--case", action="append", default=[])
    # 不传时由 main 按模式选默认门禁：offline=100%，real=80%
    parser.add_argument("--min-pass-rate", type=float, default=None)
    # 只要 JSON/Markdown 报告，不落盘 DeepEval 原生结果
    parser.add_argument("--json-only", action="store_true")
    return parser.parse_args(argv)


def dataset_sha() -> str:
    """计算数据集指纹。

    只纳入会影响判分的字段（输入、期望输出、期望工具、步数预算），
    不包含名称/类别等展示字段：改文案不应让历史结果失去可比性。

    :return: 64 位十六进制 SHA256；对用例顺序敏感（顺序变化也会改变指纹）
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
    """取代码版本短 SHA，写进报告便于追溯。

    优先级：CI 注入的 ``GITHUB_SHA`` → 本地 ``git rev-parse --short HEAD`` → ``unknown``。

    :return: 7 位短 SHA 或 ``unknown``
    """
    env_sha = os.getenv("GITHUB_SHA")
    if env_sha:
        # CI 环境用环境变量，避免浅克隆下 git 命令不可用
        return env_sha[:7]
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            # 5 秒超时：git 卡住（如网络文件系统）不应该拖死整批评测
            timeout=5,
        ).stdout.strip()
    except Exception:  # noqa: BLE001 - 无 git 环境不影响评测
        return "unknown"


def resolve_mode(requested: str) -> str:
    """auto 模式：有 Key 就走真实判分，否则降级为离线确定性评测。

    降级不会伪造分数，报告 meta.mode 会明确写成 offline，
    避免"没跑语义指标却显示巨大通过率"的误读。

    :param requested: 用户传入的 mode（auto / offline / real）
    :return: 实际执行模式（offline / real）；显式指定的模式原样返回
    """
    if requested != "auto":
        return requested
    # 只检查变量是否存在：Key 是否有效交给 DeepSeekJudge.preflight 判定
    return "real" if os.getenv("DEEPSEEK_API_KEY") else "offline"


def main(argv: list[str] | None = None) -> int:
    """执行一次完整评测并返回退出码。

    :param argv: 参数列表；None 表示用进程真实参数
    :return: 0 达标；1 未达标 / P0 失败 / 指标自检不一致；2 环境不可用或未知用例 ID
    """
    args = parse_args(argv)
    mode = resolve_mode(args.mode)
    # 默认门禁：offline 要求 100%（确定性指标不应有抖动），
    # real 允许 80%（LLM 判分本身存在波动）
    min_pass_rate = args.min_pass_rate if args.min_pass_rate is not None else (100.0 if mode == "offline" else 80.0)

    selected = CASES
    if args.case:
        # 过滤掉未知 ID（find_case 返回 None），在下面统一报错，
        # 这样 --case 里同时有合法与非法 ID 时也只提示非法项
        selected = tuple(find_case(case_id) for case_id in args.case if find_case(case_id))
        missing = set(args.case) - {case.id for case in selected}
        if missing:
            print(f"未知用例 ID: {', '.join(sorted(missing))}", file=sys.stderr)
            # 属于"评测没跑起来"，用 2 与质量失败（1）区分
            return 2

    try:
        judge = OfflineJudge() if mode == "offline" else DeepSeekJudge()
        if mode == "real":
            # 预检只发 1 token，提前把额度/鉴权问题归类为环境问题
            judge.preflight()
    except JudgeUnavailableError as exc:
        print(f"环境不可用：{exc}", file=sys.stderr)
        # 环境不可用时不写任何报告：避免产出"看起来正常"的 0 分报告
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
        # 原生结果只保留最后一轮：它体积较大，且报告已按多轮聚合
        try:
            # EvaluationResult 本身是 pydantic 模型，优先用官方序列化
            native_dump = result.model_dump(mode="json")
        except Exception:  # noqa: BLE001 - 内部含 dataclass 时退回逐条序列化
            from dataclasses import asdict

            native_dump = {"test_results": [asdict(item) for item in result.test_results]}

    # 指标自检：3 条确定性对照样本，不消耗模型额度，每次运行都执行
    controls = audit_controls(judge)
    if mode == "real":
        # 💡 真实判分多一道灵敏度审计：坏答案若仍判通过，说明指标不可信
        # （会额外消耗 1 次判分调用，因此只在 real 模式追加）
        controls.append(audit_judge(judge))
    report = build_report(
        rounds=rounds,
        controls=controls,
        min_pass_rate=min_pass_rate,
        meta={
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "mode": mode,
            "judge": judge.get_model_name(),
            # offline 没有模型参与，temperature 记为 "n/a" 而不是伪造 0.0
            "temperature": 0.0 if mode == "real" else "n/a",
            "dataset_size": len(selected),
            # 指纹始终按全量 CASES 计算（与是否 --case 过滤无关），保证跨运行可比
            "dataset_sha": dataset_sha(),
            "git_sha": git_sha(),
            # 记录本次运行的复现命令；路径与迁移后的真实入口保持一致，便于照抄复跑
            "command": "python deepeval_test/run_deepeval.py " + " ".join(sys.argv[1:]),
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
    # calls 只统计真实 Judge 的调用次数（含重试）；OfflineJudge 无该属性时显示 0
    print(f"耗时：{int(time.perf_counter() - started)} s；Judge 调用：{getattr(judge, 'calls', 0)} 次")
    for path in written:
        print(f"报告：{path}")

    # 自检不一致优先判失败：指标本身可疑时，通过率数字不可采信
    if not report["controls_matched"]:
        return 1
    # 通过率与 P0 门禁由 report.threshold_met 统一表达
    return 0 if summary["threshold_met"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
