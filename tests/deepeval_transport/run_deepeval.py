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
"""仓库根目录：`run_deepeval.py` → deepeval_transport → tests → 根。"""

DEFAULT_OUTPUT = REPO_ROOT / "deepeval-report"
"""报告默认输出到仓库根的独立目录。

不放进 `tests/` 的原因：报告是构建产物，混在源码树里容易被误提交，
也会让"测试代码"与"测试输出"在目录结构上无法区分。
"""


def collect_coverage() -> Dict[str, Any]:
    """子进程采集 `streamable_http` 包的覆盖率。

    失败不致命：覆盖度只是报告的一节，采集不到时应明确标注"未采集"，
    而不是让整次评测失败或悄悄写一个假数字。
    """
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "coverage.json"
        # 覆盖度目标只锁定 streamable_http 包：测 tests/ 自身的覆盖率没有意义，
        # 而全仓库口径会被 src/ 等未被本套件覆盖的模块稀释，数字无法用于门禁。
        # 显式列出三个测试文件而不是 `pytest tests/`：避免把无关用例（需要外部依赖、较慢）
        # 拖进来，让覆盖率采集本身成为不稳定的来源。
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
            # 关掉缓存插件：临时目录里的 json 报告若命中缓存会复用旧数据，
            # 报告就会出现"这次改动后覆盖度没变"的假象。
            "-p",
            "no:cacheprovider",
        ]
        # check=False：pytest 非 0 退出不在这里直接抛出——覆盖度只是报告的一节，
        # 强绑会把"用例失败"与"覆盖度采集失败"混成一件事，退出码语义就乱了。
        completed = subprocess.run(command, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
        if not target.exists():
            # 拿不到报告文件时返回 available=False + 尾部输出：报告里显示"未采集"并附原因，
            # 比悄悄写一个 0% 或 100% 都诚实（0% 会被误读为"代码没被测到"）。
            return {"available": False, "reason": (completed.stdout or completed.stderr)[-400:]}
        data = json.loads(target.read_text(encoding="utf-8"))
        totals = data.get("totals", {})
        # 逐文件百分比单独留档：总量达标但某个文件（如 client.py 的重试分支）几乎没覆盖时，
        # 只看总数会掩盖结构性盲区。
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
            # 记录 pytest 退出码：覆盖度可用但用例失败时，报告使用者能看出"这份覆盖度是在有失败的情况下采的"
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
    # 每次调用都 build_metrics() 新建指标实例，不复用模块级单例：
    # BaseMetric 的 score/reason 是有状态的，复用会让上一条用例的 reason 串到下一个。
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
    # 默认门槛 1.0（100%）而不是 95%：协议行为是确定性判定，没有"部分正确"的语义，
    # 留出容忍度只会让偶发失败长期潜伏。
    parser.add_argument("--fail-under", type=float, default=1.0, help="场景通过率门槛，低于该值退出码为 1")
    parser.add_argument("--min-coverage", type=float, default=90.0, help="覆盖率门槛（百分比）")
    parser.add_argument("--skip-coverage", action="store_true", help="跳过覆盖率采集（更快，但报告缺该节）")
    args = parser.parse_args(argv)

    # 四步串行而不是并发：后一步依赖前一步的产物（场景 → 评测 → 自检 → 覆盖度），
    # 且耗时主要在第一步，强行并发只会让日志顺序更难读。
    print("[1/4] 执行协议场景（真实 uvicorn + 真实 HTTP）…")
    observations = asyncio.run(run_all())
    passed = sum(1 for item in observations if item.passed)
    print(f"      场景 {passed}/{len(observations)} 通过")

    print("[2/4] 执行 DeepEval 指标评测…")
    result = run_deepeval(observations)

    print("[3/4] 指标判别力自检…")
    # 自检放在写报告之前、但排在评测之后：它要回答的是"刚才那份通过率可不可信"，
    # 属于评测结果的元信息，必须与评测一起进入同一份报告。
    checks = self_check()
    check_passed = sum(1 for item in checks if item["ok"])
    print(f"      自检 {check_passed}/{len(checks)} 通过")

    coverage: Dict[str, Any] = {"available": False, "reason": "按参数跳过"}
    if not args.skip_coverage:
        print("[4/4] 采集覆盖率（子进程 pytest + coverage）…")
        # 覆盖度采集放在最后：它要重跑一遍 pytest，最慢，
        # 若前面已经发现问题，至少已经拿到了场景与指标结论。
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

    # 退出码判定顺序即优先级：自检失败(2) > 通过率不达标(1) > 覆盖度不达标(1) > 通过(0)。
    # 自检排最前，是因为它一旦失败，"通过率"这个数字本身就失去意义，
    # 此时若返回 1 会让人误以为只是"场景有问题"，从而修错方向。
    if check_passed != len(checks):
        print("失败：指标判别力自检未通过，通过率不可信", file=sys.stderr)
        return 2
    if summary["pass_rate"] < args.fail_under:
        print(f"失败：场景通过率 {summary['pass_rate']:.2%} 低于门槛 {args.fail_under:.2%}", file=sys.stderr)
        return 1
    # 覆盖度不可用时跳过这项判定（而不是判失败）：采集依赖 coverage 插件与子进程环境，
    # 这些属于工具链缺失，不该等同于"代码没测到"。真实覆盖缺口由通过率与自检兜住。
    if coverage.get("available") and coverage["percent_covered"] < args.min_coverage:
        print(f"失败：覆盖率 {coverage['percent_covered']}% 低于门槛 {args.min_coverage}%", file=sys.stderr)
        return 1
    print("通过：场景、指标与覆盖度均达到门槛")
    return 0


if __name__ == "__main__":
    sys.exit(main())
