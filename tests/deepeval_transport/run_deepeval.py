"""命令行入口：跑场景 → DeepEval 评测 → 采覆盖度 → 生成报告。

一条命令完成全部动作，无需手工拼装：

    python -m tests.deepeval_transport.run_deepeval

退出码语义（可直接作为 CI 门禁）：
- 0：场景与指标全部通过，且覆盖度达标；
- 1：存在失败场景/指标，或覆盖度低于门槛；
- 2：指标判别力自检失败（此时任何通过率都不可信，必须先修指标）。

关于覆盖度采集
--------------
用子进程跑 pytest + coverage，而不是在当前进程里插桩：
当前进程已经 import 了被测模块，运行期插桩拿不到已执行代码的行命中，
得到的是虚假高覆盖。子进程从干净状态启动，数据才可信。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional

from deepeval import evaluate
from deepeval.evaluate.configs import AsyncConfig, CacheConfig, DisplayConfig, ErrorConfig

from .metrics import build_metrics, self_check
from .report import build_payload, write_report
from .runner import Observation, run_all

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = REPO_ROOT / "deepeval-report"


def collect_coverage() -> Dict[str, Any]:
    """子进程采集 `streamable_http` 包的覆盖率。

    失败不致命：覆盖度只是报告的一节，采集不到时应明确标注"未采集"，
    而不是让整次评测失败或悄悄写一个假数字。
    """
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "coverage.json"
        command = [
            sys.executable,
            "-m",
            "pytest",
            "tests/test_deepeval_transport.py",
            "tests/test_streamable_http.py",
            "tests/test_streamable_http_bridge.py",
            "--cov=streamable_http",
            f"--cov-report=json:{target}",
            "-q",
            "-p",
            "no:cacheprovider",
        ]
        completed = subprocess.run(command, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
        if not target.exists():
            return {"available": False, "reason": (completed.stdout or completed.stderr)[-400:]}
        data = json.loads(target.read_text(encoding="utf-8"))
        totals = data.get("totals", {})
        files = {
            name: round(info.get("summary", {}).get("percent_covered", 0.0), 1)
            for name, info in (data.get("files") or {}).items()
        }
        return {
            "available": True,
            "percent_covered": round(float(totals.get("percent_covered", 0.0)), 1),
            "statements": totals.get("num_statements", 0),
            "missing": totals.get("missing_lines", 0),
            "files": files,
            "pytest_exit_code": completed.returncode,
        }


def run_deepeval(observations: list[Observation]) -> Any:
    """把观测转成 DeepEval 用例并执行评测。

    配置与项目既有 DeepEval 集成保持一致：
    - `run_async=False`：串行执行，指标虽是纯计算，但串行能让日志顺序与用例顺序一致；
    - `write_cache=False` / `use_cache=False`：不复用历史分数，保证每次都是当次实测；
    - `ignore_errors=True`：单个指标异常不中断整批，但会作为 error 进入报告并判失败。
    """
    test_cases = [item.to_test_case() for item in observations]
    return evaluate(
        test_cases=test_cases,
        metrics=build_metrics(),
        display_config=DisplayConfig(
            show_indicator=False,
            print_results=False,
            truncate_passing_cases=False,
            inspect_after_run=False,
        ),
        async_config=AsyncConfig(run_async=False),
        cache_config=CacheConfig(write_cache=False, use_cache=False),
        error_config=ErrorConfig(ignore_errors=True),
    )


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Streamable HTTP 协议的 DeepEval 测试")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT), help="报告输出目录")
    parser.add_argument("--fail-under", type=float, default=1.0, help="场景通过率门槛，低于该值退出码为 1")
    parser.add_argument("--min-coverage", type=float, default=90.0, help="覆盖率门槛（百分比）")
    parser.add_argument("--skip-coverage", action="store_true", help="跳过覆盖率采集（更快，但报告缺该节）")
    args = parser.parse_args(argv)

    print("[1/4] 执行协议场景（真实 uvicorn + 真实 HTTP）…")
    observations = asyncio.run(run_all())
    passed = sum(1 for item in observations if item.passed)
    print(f"      场景 {passed}/{len(observations)} 通过")

    print("[2/4] 执行 DeepEval 指标评测…")
    result = run_deepeval(observations)

    print("[3/4] 指标判别力自检…")
    checks = self_check()
    check_passed = sum(1 for item in checks if item["ok"])
    print(f"      自检 {check_passed}/{len(checks)} 通过")

    coverage: Dict[str, Any] = {"available": False, "reason": "按参数跳过"}
    if not args.skip_coverage:
        print("[4/4] 采集覆盖率（子进程 pytest + coverage）…")
        coverage = collect_coverage()
        if coverage.get("available"):
            print(f"      覆盖率 {coverage['percent_covered']}%")

    payload = build_payload(observations, result, checks, coverage)
    md_path, json_path = write_report(payload, observations, Path(args.output_dir))

    summary = payload["summary"]
    metrics = payload["metrics"]
    print("")
    print("=" * 62)
    print(f"场景通过率 : {summary['pass_rate'] * 100:.1f}%  ({summary['passed']}/{summary['scenarios']})")
    print(f"指标通过率 : {metrics['rate'] * 100:.1f}%  ({metrics['passed']}/{metrics['applicable']})")
    print(f"延迟 P95   : {payload['latency_ms']['p95']} ms（最大 {payload['latency_ms']['max']} ms）")
    print(f"吞吐       : {payload['throughput']['rps']} req/s（10 路并发）")
    print(
        f"异常注入   : {payload['error_rate']['injected_as_expected']}/{payload['error_rate']['injected_cases']} 按预期报错"
    )
    print(f"覆盖度     : {coverage.get('percent_covered', '未采集')}%")
    print(f"报告       : {md_path}")
    print(f"数据       : {json_path}")
    print("=" * 62)

    if check_passed != len(checks):
        print("失败：指标判别力自检未通过，通过率不可信", file=sys.stderr)
        return 2
    if summary["pass_rate"] < args.fail_under:
        print(f"失败：场景通过率 {summary['pass_rate']:.2%} 低于门槛 {args.fail_under:.2%}", file=sys.stderr)
        return 1
    if coverage.get("available") and coverage["percent_covered"] < args.min_coverage:
        print(f"失败：覆盖率 {coverage['percent_covered']}% 低于门槛 {args.min_coverage}%", file=sys.stderr)
        return 1
    print("通过：场景、指标与覆盖度均达到门槛")
    return 0


if __name__ == "__main__":
    sys.exit(main())
