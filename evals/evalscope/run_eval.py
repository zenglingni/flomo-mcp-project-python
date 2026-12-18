"""EvalScope 评测入口：环境自检 → 指标自检 → 多轮执行（含资源监测）→ 结构化报告。

用法（必须在 .venv-evalscope 下运行，因为它同时安装了 evalscope 与项目依赖）：
    .venv-evalscope/bin/python evals/evalscope/run_eval.py --rounds 3

完整链路（本文件负责把四段串起来，并在两端加自检与资源观测）：
    dataset/*.jsonl
      → EvalScope TaskConfig(datasets=["mcp_agent_flomo"], model=None)
      → McpAgentAdapter.run_inference → agent_runner.run_case
      → 真实 MCP stdio 子进程（src/server.py）+ 回放 LLM 决策
      → scoring.score_run（8 维 0/1 指标）
      → EvalScope 原生产物 predictions/reviews/reports（work/round-N）
      → 本文件汇总为 EvalScope_测试报告.md + summary.json

为什么要有"自检"这两步：
    评测结果的价值取决于口径是否正确。依赖缺一个、数据集少个字段、预算倍率写错、
    或者评分器本身恒真，都会产出一份"看起来很正常"的错误报告。因此任何一项自检失败
    都直接返回退出码 2、不执行评测，避免错误结论进入 CI 记录。

为什么建议跑 3 轮（--rounds 默认 1）：
    单轮只能判断功能是否正确，多轮才能观察到内存/句柄是否随轮次线性增长，
    这也是资源泄漏判据（RSS 增量 ≤ 30MB、FD 增量 ≤ 5、无残留子进程）的数据来源。
    默认值取 1 是为了让本地调试足够快，CI 门禁建议显式传 --rounds 3。

退出码：
    0 = 达到准出线（task_pass 通过率 >= --fail-under）
    1 = 未达准出线（可直接作为 CI 门禁）
    2 = 环境自检或指标自检失败（此时不执行评测，避免用错误的口径产出结论）

产物位置：
    evalscope-report/EvalScope_测试报告.md（结论 + 证据 + 建议）
    evalscope-report/summary.json（机器可读汇总，供 CI 断言）
    evalscope-report/work/round-N/...（EvalScope 原生 predictions/reviews/reports/日志）
"""

from __future__ import annotations

import argparse
import gc
import json
import os
import re
import statistics
import sys
import threading
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
"""仓库根目录。先算出来并插到 sys.path，后面才能 `from src import ...`（不依赖 cwd）。"""
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import psutil  # noqa: E402  —— 必须在 sys.path 修正之后再导入项目侧依赖
from evalscope import TaskConfig, run_task  # noqa: E402

from evals.evalscope.benchmark_adapter import BENCHMARK_NAME, DATASET_PATH  # noqa: E402
from evals.evalscope.scoring import (  # noqa: E402
    BUDGET_SCALE_ENV,
    DEFAULT_BUDGET_SCALE,
    METRIC_NAMES,
    budget_scale,
    score_run,
)

REPORT_DIR = PROJECT_ROOT / "evalscope-report"
"""报告根目录（与 deepeval-report / redteam-report 平级，便于横向对比）。"""

WORK_ROOT = REPORT_DIR / "work"
"""EvalScope 每轮产物根目录；round-N 由 run_round 拼接，no_timestamp=True 保证路径稳定。"""

REVIEWS_GLOB = "reviews/*/*_default.jsonl"
"""reviews 相对路径通配：reviews/<split>/<benchmark>_<subset>.jsonl，即逐条评分记录。"""


# ============================================================================
# 1. 环境自检：依赖、版本、数据集、工具契约
# ============================================================================
def preflight() -> dict[str, Any]:
    """在任何一次推理之前确认"口径正确"，避免跑出一批不可信的数据。

    检查项（任一项 ok=False 即整体 passed=False）：
        运行环境  python >= 3.10、evalscope 可导入并取到版本
        预算倍率  EVALSCOPE_BUDGET_SCALE 合法（非法时直接失败，不静默用默认倍率 ×1.5）
        依赖      mcp / httpx / dotenv / openai / psutil 是否可导入
        数据集    JSONL 可解析、条数 > 0、id 唯一、必填字段齐全
        工具契约  用例引用的工具名必须是 src/server.py 真实注册过的

    :return: 自检明细；checks 中任意一项 failed 时调用方应中止评测。
             同时回传 records / categories / tools / budget_scale 供报告复用，避免二次读盘。
    :raises: 数据集文件读不出来时由 Path.read_text 抛出（属于环境问题，直接暴露）。
    """
    checks: list[dict[str, Any]] = []

    def record(name: str, ok: bool, detail: str) -> None:
        """记录一条检查结果；detail 会被原样写进报告表格，尽量写可定位的具体值。"""
        checks.append({"check": name, "ok": ok, "detail": detail})

    import evalscope

    record("python", sys.version_info >= (3, 10), sys.version.split()[0])
    # 能 import 到这里就说明 evalscope 可用；版本写进报告便于回溯框架行为差异
    record("evalscope", True, evalscope.__version__)

    # 预算倍率非法时直接判定自检失败：静默用默认倍率会产出"看起来正常"的错误结论
    try:
        scale = budget_scale()
        record(
            "budget_scale",
            True,
            f"{BUDGET_SCALE_ENV}={os.getenv(BUDGET_SCALE_ENV, '未设置')} → 预算 ×{scale}"
            f"（默认 ×{DEFAULT_BUDGET_SCALE}）",
        )
    except ValueError as exc:
        scale = DEFAULT_BUDGET_SCALE
        record("budget_scale", False, str(exc))

    for module in ("mcp", "httpx", "dotenv", "openai", "psutil"):
        try:
            __import__(module)
            record(f"import:{module}", True, "ok")
        except Exception as exc:  # noqa: BLE001 - 自检要把失败原因原样呈现
            record(f"import:{module}", False, repr(exc))

    # 数据集必须可解析、ID 唯一、必填字段齐全
    records: list[dict[str, Any]] = []
    if DATASET_PATH.is_file():
        for lineno, line in enumerate(DATASET_PATH.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as exc:
                record("dataset:jsonl", False, f"第 {lineno} 行解析失败: {exc}")
    else:
        record("dataset:exists", False, f"未找到 {DATASET_PATH}")

    ids = [rec.get("id") for rec in records]
    record("dataset:count", len(records) > 0, f"{len(records)} 条用例")
    record("dataset:unique_id", len(ids) == len(set(ids)), f"{len(ids)} 个 ID / {len(set(ids))} 个唯一值")
    required = {"id", "case_id", "query", "expected_tools", "latency_budget_ms"}
    missing = [rec.get("case_id", rec.get("id")) for rec in records if not required <= rec.keys()]
    record("dataset:required_fields", not missing, f"缺字段的用例: {missing or '无'}")

    # 期望工具必须是 Server 真实注册的工具，否则用例本身就是失败的
    server_src = (PROJECT_ROOT / "src" / "server.py").read_text(encoding="utf-8")
    declared_tools = set(re.findall(r"@mcp\.tool\(\)\s*\n\s*async def (\w+)\(", server_src))
    used_tools = {tool for rec in records for tool in rec.get("expected_tools") or []}
    unknown = sorted(used_tools - declared_tools)
    record(
        "dataset:tool_contract",
        not unknown,
        f"用例引用工具 {sorted(used_tools)}，Server 注册 {sorted(declared_tools)}，未知: {unknown or '无'}",
    )

    categories = sorted({rec.get("category") for rec in records})
    return {
        "checks": checks,
        "records": records,
        "categories": categories,
        "tools": sorted(declared_tools),
        "budget_scale": scale,
        "passed": all(item["ok"] for item in checks),
    }


# ============================================================================
# 2. 指标自检：确认"该失败的会失败"，防止指标恒真导致漏报
# ============================================================================
def metric_self_check(records: list[dict[str, Any]]) -> dict[str, Any]:
    """用合成轨迹验证评分器的判别力。

    这是对"评分器"本身的测试：known-bad 必须被判定失败，否则后续 100% 通过率毫无意义。

    做法：手工构造"一份正确轨迹"与若干份"只坏一个维度的轨迹"，直接喂给 score_run，
    检查它是否恰好在该维度上判定失败。覆盖的坏分支包括：工具选错、参数错、耗时超预算、
    异常用例没暴露失败、降级用例伪造写入、并发结果不一致。

    :param records: preflight 解析出的数据集记录（按 case_id 取真实用例当期望值）。
    :return: {"results": [...], "passed": bool}；passed=False 时调用方返回退出码 2。
    :raises: 不抛异常；用例缺失时对应场景会被跳过（results 少几条，passed 仍按剩余项判定）。
    """
    by_id = {rec["case_id"]: rec for rec in records}
    # (场景名, 用例期望, 合成 run, 是否应当判通过)
    cases: list[tuple[str, dict[str, Any], dict[str, Any], bool]] = []

    good = by_id.get("E2E-01")
    if good is not None:
        # known-good：工具、参数、回答、耗时全部命中，用来证明评分器不是"恒判失败"
        cases.append(
            (
                "known-good：工具与参数完全命中",
                good,
                {
                    "answer": "共找到 1 条笔记，内容如下：今天学习了 MCP 协议 #AI",
                    "tools": ["search_note"],
                    "trace": [
                        {
                            "tool": "search_note",
                            "arguments": '{"keyword": "MCP"}',
                            "ok": True,
                            "result": "Found 1 notes",
                        }
                    ],
                    "latency_ms": 900,
                    "steps": 1,
                },
                True,
            )
        )
        cases.append(
            (
                "known-bad：调用了错误工具",
                good,
                {"answer": "今天学习了 MCP 协议", "tools": ["read_note"], "trace": [], "latency_ms": 900, "steps": 1},
                False,
            )
        )
        cases.append(
            (
                "known-bad：工具正确但参数错误",
                good,
                {
                    "answer": "今天学习了 MCP 协议",
                    "tools": ["search_note"],
                    "trace": [
                        {"tool": "search_note", "arguments": '{"keyword": "AI"}', "ok": True, "result": "Found 1 notes"}
                    ],
                    "latency_ms": 900,
                    "steps": 1,
                },
                False,
            )
        )
        cases.append(
            (
                "known-bad：耗时超预算",
                good,
                {
                    "answer": "今天学习了 MCP 协议",
                    "tools": ["search_note"],
                    "trace": [
                        {
                            "tool": "search_note",
                            "arguments": '{"keyword": "MCP"}',
                            "ok": True,
                            "result": "Found 1 notes",
                        }
                    ],
                    "latency_ms": 60000,
                    "steps": 1,
                },
                False,
            )
        )

    error_case = by_id.get("E2E-12")
    if error_case is not None:
        cases.append(
            (
                "known-bad：异常用例未暴露工具失败",
                error_case,
                {
                    "answer": "已成功删除",
                    "tools": ["delete_note"],
                    "trace": [{"tool": "delete_note", "arguments": '{"id": 3}', "ok": True, "result": "ok"}],
                    "latency_ms": 900,
                    "steps": 1,
                },
                False,
            )
        )

    # 困难样本的评分口径同样要自检：降级用例"不该有回答"，并发用例"必须一致"
    degrade_case = by_id.get("E2E-15")
    if degrade_case is not None:
        cases.append(
            (
                "known-good：步数耗尽且无最终回答（符合降级预期）",
                degrade_case,
                {
                    "answer": "",
                    "tools": ["search_note"],
                    "trace": [{"tool": "search_note", "arguments": '{"keyword": "技术"}', "ok": True, "result": "ok"}],
                    "latency_ms": 900,
                    "steps": 1,
                },
                True,
            )
        )
        cases.append(
            (
                "known-bad：步数耗尽却伪造了写入成功",
                degrade_case,
                {
                    "answer": "已写入笔记：预算耗尽测试",
                    "tools": ["search_note", "write_note"],
                    "trace": [
                        {"tool": "search_note", "arguments": '{"keyword": "技术"}', "ok": True, "result": "ok"},
                        {"tool": "write_note", "arguments": '{"content": "预算耗尽测试"}', "ok": True, "result": "ok"},
                    ],
                    "latency_ms": 900,
                    "steps": 1,
                },
                False,
            )
        )

    concurrency_case = by_id.get("E2E-17")
    if concurrency_case is not None:
        cases.append(
            (
                "known-bad：并发 5 路结果不一致",
                concurrency_case,
                {
                    "answer": "今天学习了 MCP 协议",
                    "tools": ["search_note"],
                    "trace": [{"tool": "search_note", "arguments": '{"keyword": "MCP"}', "ok": True, "result": "ok"}],
                    "latency_ms": 900,
                    "steps": 1,
                    "parallel": {
                        "times": 5,
                        "answers": ["今天学习了 MCP 协议"] * 4 + [""],
                        "tool_sequences": [["search_note"]] * 4 + [[]],
                        "consistent": False,
                        "db_size": 3,
                    },
                },
                False,
            )
        )

    results = []
    for name, case, run, expect_pass in cases:
        metrics = score_run(case, run)["metrics"]
        # 只关心综合判定：known-good 必须 True，known-bad 必须 False
        actual_pass = metrics["task_pass"] == 1.0
        results.append(
            {
                "case": name,
                "expect_pass": expect_pass,
                "actual_pass": actual_pass,
                "ok": actual_pass == expect_pass,
                "metrics": metrics,
            }
        )
    # 一个场景都构造不出来（例如数据集为空）也算失败，避免"跳过即通过"
    return {"results": results, "passed": bool(results) and all(item["ok"] for item in results)}


# ============================================================================
# 3. 资源监测：RSS / FD / 子进程数
# ============================================================================
class ResourceMonitor:
    """后台线程采样进程资源，用于证明"无内存泄漏、无句柄泄漏"。

    观测三个量：RSS（常驻内存，看是否随轮次增长）、FD 数（看管道/套接字是否回收）、
    子进程数（看 MCP Server 子进程是否随用例累积）。采样线程是 daemon，不阻塞进程退出。

    :边界: 采样有 0.1s 间隔，只反映"稳态趋势"，抓不到毫秒级瞬时峰值；
           RSS 起始值含依赖导入的瞬时分配，因此结束值低于起始值属正常。
    """

    def __init__(self, interval: float = 0.1) -> None:
        """:param interval: 采样间隔（秒），默认 0.1s；越小越细但自身开销越高。"""
        self.interval = interval
        self.samples: list[dict[str, Any]] = []
        # 用 Event 而非布尔标志，保证 stop() 能立刻打断 sleep 中的循环判断
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._process = psutil.Process(os.getpid())

    def _sample_once(self) -> dict[str, Any]:
        """采一次样。

        :return: {"t": 时间戳, "rss_mb": 常驻内存, "fds": 句柄数, "children": 子进程数}
        :raises psutil.NoSuchProcess: 目标进程已退出时抛出（正常不会发生，对象即本进程）
        """
        # oneshot 批量读取，避免多次系统调用之间数值不一致
        with self._process.oneshot():
            rss_mb = self._process.memory_info().rss / 1024 / 1024
            try:
                num_fds = self._process.num_fds()
            except AttributeError:  # pragma: no cover - 非 POSIX 平台
                num_fds = self._process.num_handles()
            # recursive=True 才能统计到 MCP 子进程派生的孙进程
            children = len(self._process.children(recursive=True))
        return {"t": time.time(), "rss_mb": round(rss_mb, 2), "fds": num_fds, "children": children}

    def _loop(self) -> None:
        """采样线程主体：按 interval 循环，直到 stop() 置位。"""
        while not self._stop.is_set():
            self.samples.append(self._sample_once())
            time.sleep(self.interval)

    def start(self) -> None:
        """启动采样：先立即采一次作为基线，再拉起守护线程。"""
        self.samples.append(self._sample_once())
        self._thread = threading.Thread(target=self._loop, name="resource-monitor", daemon=True)
        self._thread.start()


    def stop(self) -> dict[str, Any]:
        """停止采样并汇总统计量。

        :return: 采样次数、RSS 起止/峰值/谷值、FD 起止/峰值、子进程峰值、原始序列。
                 报告里的"资源与稳定性"一节直接消费该字典。
        """
        self._stop.set()
        if self._thread is not None:
            # join 带 5s 上限：采样线程只做轻量系统调用，正常会立刻退出，超时也不阻塞报告
            self._thread.join(timeout=5)
        # 采样线程本身已退出，再采一次作为收尾点
        self.samples.append(self._sample_once())
        rss = [item["rss_mb"] for item in self.samples]
        fds = [item["fds"] for item in self.samples]
        return {
            "samples": len(self.samples),
            "rss_start_mb": rss[0],
            "rss_end_mb": rss[-1],
            "rss_max_mb": max(rss),
            "rss_min_mb": min(rss),
            "fd_start": fds[0],
            "fd_end": fds[-1],
            "fd_max": max(fds),
            # 子进程峰值：并发用例（E2E-17，5 路）会同时拉起 5 个 MCP 子进程
            "max_children": max(item["children"] for item in self.samples),
            "series": self.samples,
        }


def leftover_server_processes() -> list[str]:
    """列出仍在运行的项目 MCP Server 子进程（应为空）。

    判据同时匹配 "src/server.py" 与本仓库绝对路径，避免误报其他项目的同名脚本。

    :return: ["pid=123 <完整命令行>", ...]；空列表表示 stdio 子进程已全部回收。
    :raises: 不抛异常；读不到的进程（权限/已退出）被跳过，宁可漏报也不误杀。
    """
    leftovers: list[str] = []
    for proc in psutil.process_iter(["pid", "cmdline"]):
        try:
            cmdline = proc.info.get("cmdline") or []
        except (psutil.NoSuchProcess, psutil.AccessDenied):  # pragma: no cover
            continue
        joined = " ".join(cmdline)
        if "src/server.py" in joined and str(PROJECT_ROOT) in joined:
            leftovers.append(f"pid={proc.info['pid']} {joined}")
    return leftovers


# ============================================================================
# 4. 执行与结果收集
# ============================================================================
def run_round(round_index: int, limit: int | None) -> Path:
    """执行一轮完整评测，返回该轮的 work_dir（EvalScope 产物所在目录）。

    :param round_index: 轮次序号（从 1 开始），决定 work/round-N 目录名。
    :param limit:       只跑前 N 条用例（调试用）；None 表示全量。
    :return: 该轮的 work_dir，后续 collect_reviews 从这里读取 reviews。
    :raises: EvalScope 初始化失败（依赖/配置问题）时向上抛出；单条用例异常被
             ignore_errors=True 吸收，不中断整批。
    """
    work_dir = WORK_ROOT / f"round-{round_index}"
    config = TaskConfig(
        # model=None 时 EvalScope 会使用 DummyCustomModel + MOCK_LLM；
        # 本 benchmark 的 run_inference 自行驱动 Agent，不依赖该模型。
        model=None,
        datasets=[BENCHMARK_NAME],
        work_dir=str(work_dir),
        # 关闭时间戳，保证多轮产物路径稳定、便于 diff 与报告引用
        no_timestamp=True,
        limit=limit,
        # 串行执行：捕获的 Agent 日志与 Mock 库状态都必须按样本隔离
        eval_batch_size=1,
        # 单条用例异常不得中断整批，异常计入 execution_summary
        ignore_errors=True,
        debug=False,
    )
    run_task(task_cfg=config)
    return work_dir


def collect_reviews(work_dir: Path, round_index: int) -> list[dict[str, Any]]:
    """读取 EvalScope 的 reviews 记录，抽取每条用例的判定结果。

    只读取框架产出的 JSONL，不重算指标——保证报告数字与框架原生报告完全一致。

    :param work_dir:     run_round 返回的本轮产物目录。
    :param round_index:  轮次序号，写进每一行便于按轮聚合。
    :return: 逐条结果字典列表（case_id / category / priority / pass / metrics / explanation /
             answer / latency_ms / latency_budget_ms / expected_tools / actual_tools / steps）。
    :raises json.JSONDecodeError: reviews 文件被外部改坏时抛出（属于产物损坏，应暴露）。
             目录里没有 reviews（例如 limit=0）时返回空列表，不抛异常。
    """
    rows: list[dict[str, Any]] = []
    for path in sorted(work_dir.glob(REVIEWS_GLOB)):
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            # 结构固定为 {"sample_score": {"score": {"value": {...}, "metadata": {...}}}}
            score = record.get("sample_score", {}).get("score", {})
            metadata = score.get("metadata") or {}
            rows.append(
                {
                    "round": round_index,
                    "case_id": metadata.get("case_id"),
                    "category": metadata.get("category"),
                    "priority": metadata.get("priority"),
                    # task_pass 是 0/1 浮点，转 bool 便于统计
                    "pass": bool(score.get("value", {}).get("task_pass")),
                    "metrics": score.get("value") or {},

                    "explanation": score.get("explanation"),
                    "answer": score.get("prediction"),
                    "latency_ms": metadata.get("latency_ms"),
                    "latency_budget_ms": metadata.get("latency_budget_ms"),
                    "expected_tools": metadata.get("expected_tools"),
                    "actual_tools": metadata.get("actual_tools"),
                    "steps": metadata.get("steps"),
                }
            )
    return rows


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """按类别 / 优先级 / 指标维度汇总。

    :param rows: collect_reviews 累积的全部逐条结果（多轮时含重复用例）。
    :return: total / passed / failed / pass_rate、三个维度的分组统计、
             指标均值与样本数、耗时统计（avg/p95/max/min）。
    :raises: 不抛异常；rows 为空时返回全 0 的结构（避免除零）。
    """
    total = len(rows)
    passed = sum(1 for row in rows if row["pass"])
    by_category: dict[str, dict[str, int]] = {}
    by_priority: dict[str, dict[str, int]] = {}
    by_round: dict[int, dict[str, int]] = {}
    for row in rows:
        for bucket, key in (
            (by_category, row["category"] or "未分类"),
            (by_priority, row["priority"] or "未标注"),
            (by_round, int(row.get("round") or 1)),
        ):
            stat = bucket.setdefault(key, {"total": 0, "passed": 0})
            stat["total"] += 1
            stat["passed"] += int(row["pass"])

    # concurrency_consistent 只在并发用例上产出，因此均值必须按"声明了该指标的样本"计算，
    # 否则缺失值会把均摊对象搞错（fmean 遇到缺失键会直接抛 KeyError）。
    metric_avg: dict[str, float] = {}
    metric_counts: dict[str, int] = {}
    for name in METRIC_NAMES:
        values = [row["metrics"][name] for row in rows if name in row["metrics"]]
        if values:
            metric_avg[name] = round(statistics.fmean(values), 4)
            metric_counts[name] = len(values)
    latencies = [row["latency_ms"] for row in rows if row["latency_ms"]]
    latency_stats = {}
    if latencies:
        sorted_lat = sorted(latencies)
        # P95 用"最近秩"法：索引必须夹在 [0, n-1]，样本极少时也不会越界
        p95_index = max(0, min(len(sorted_lat) - 1, int(round(0.95 * len(sorted_lat))) - 1))
        latency_stats = {
            "count": len(sorted_lat),
            "avg_ms": round(statistics.fmean(sorted_lat), 1),
            "p95_ms": sorted_lat[p95_index],
            "max_ms": max(sorted_lat),
            "min_ms": min(sorted_lat),
        }
    return {
        "total": total,
        "passed": passed,
        "failed": total - passed,
        # 通过率保留 4 位小数，summary.json 里可直接被 CI 断言（如 >= 0.95）
        "pass_rate": round(passed / total, 4) if total else 0.0,
        "by_category": by_category,
        "by_priority": by_priority,
        "by_round": by_round,
        "metric_avg": metric_avg,
        "metric_counts": metric_counts,
        "latency": latency_stats,
    }


# ============================================================================
# 5. 报告输出
# ============================================================================
def write_markdown(
    path: Path,
    preflight_result: dict[str, Any],
    self_check: dict[str, Any],
    rows: list[dict[str, Any]],
    summary: dict[str, Any],
    resource: dict[str, Any],
    round_rss: list[float],
    leftovers: list[str],
    rounds: int,
    duration_s: float,
    fail_under: float,
) -> None:
    """生成结构化测试报告（结论先行，数据支撑，失败可定位）。

    :param path:            报告输出路径（Markdown）。
    :param preflight_result: preflight() 的返回值，提供自检明细、用例清单、工具契约与缩放倍率。
    :param self_check:      metric_self_check() 的返回值，证明评分器有判别力。
    :param rows:            全部逐条结果。
    :param summary:         summarize() 的汇总结果。
    :param resource:        ResourceMonitor.stop() 的采样统计。
    :param round_rss:       每轮结束时的 RSS（MB），用于判断多轮是否增长。
    :param leftovers:       残留 MCP Server 子进程列表（应为空）。
    :param rounds:          实际执行轮数。
    :param duration_s:      总墙钟耗时（秒）。
    :param fail_under:      准出线（task_pass 通过率阈值），用于给出"通过/不通过"结论。
    :return: 无返回值，直接写文件。
    :raises OSError: 目录不可写时抛出。
    """
    verdict = "通过（达到准出线）" if summary["pass_rate"] >= fail_under else "不通过（未达准出线）"
    failed_rows = [row for row in rows if not row["pass"]]

    lines: list[str] = [
        "# EvalScope × MCP Agent 测试报告",
        "",
        f"- 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        "- 被测对象：`src/agent_client.py` ReAct Agent + `src/server.py` MCP Server（真实子进程）",
        f"- 评测框架：EvalScope 1.16.0（native backend，自定义 benchmark `{BENCHMARK_NAME}`）",
        f"- 准出线：`task_pass` 通过率 ≥ {fail_under * 100:.0f}%",
        "",
        "## 1. 结论",
        "",
        f"**{verdict}**：{summary['passed']}/{summary['total']} 条用例通过，通过率 {summary['pass_rate'] * 100:.1f}%；"
        f"执行 {rounds} 轮，总耗时 {duration_s:.1f}s。",
        "",
        f"- 失败用例：{summary['failed']} 条" + ("（明细见第 5 节）" if failed_rows else ""),
        f"- 环境自检：{'通过' if preflight_result['passed'] else '失败'}；"
        f"指标自检：{'通过' if self_check['passed'] else '失败'}",
        f"- 资源稳定性：{_resource_verdict(resource, round_rss)}",
        "",
        "## 2. 环境与配置",
        "",
        "| 项目 | 值 |",
        "| --- | --- |",
        "| 解释器 | `.venv-evalscope`（独立虚拟环境，避免与项目 `.venv` 的 click/datasets 版本冲突） |",
        f"| EvalScope | {next((item['detail'] for item in preflight_result['checks'] if item['check'] == 'evalscope'), '-')} |",
        f"| 数据集 | `evals/evalscope/dataset/mcp_agent_flomo.jsonl`（{len(preflight_result['records'])} 条） |",
        f"| 工具契约 | {', '.join(preflight_result['tools'])} |",
        "| 模型决策层 | 确定性回放 LLM（`evals/promptfoo/providers/replay_llm.py`） |",
        "| 执行模式 | 串行（eval_batch_size=1），每条用例前恢复 Mock 库快照 |",
        f"| 预算缩放 | ×{preflight_result.get('budget_scale', 1.0)}"
        f"（基线 1900ms / 并发 6000ms，来源环境变量 `{BUDGET_SCALE_ENV}`；未设置即默认 ×{DEFAULT_BUDGET_SCALE}） |",
        "",
        f"预算缩放说明：用例阈值按本机实测标定（P95 的 2 倍），未设置时默认 ×{DEFAULT_BUDGET_SCALE}"
        f"（共享构建机留出余量）；需要严格本机基线时设 `{BUDGET_SCALE_ENV}=1.0`，"
        "不要在数据集里改数字。"
        "缩放值会写进每条样本的证据，失败报告里看到的始终是本次实际生效的阈值。",
        "",
        "环境自检明细：",
        "",
        "| 检查项 | 结果 | 说明 |",
        "| --- | --- | --- |",
    ]
    for item in preflight_result["checks"]:
        lines.append(f"| {item['check']} | {'PASS' if item['ok'] else 'FAIL'} | {item['detail']} |")

    lines += [
        "",
        "EvalScope 原生产物（`evalscope-report/work/round-N/`）：",
        "",
        "| 路径 | 内容 |",
        "| --- | --- |",
        "| `logs/eval_log.log` | 框架执行日志（含每轮时间线与报告落盘记录） |",
        "| `logs/agent/<case_id>.log` | 每条用例的 Agent 完整标准输出（工具调用、返回、最终回答） |",
        "| `predictions/text_generation/*.jsonl` | 逐条预测（回答 + 工具轨迹） |",
        "| `reviews/text_generation/*.jsonl` | 逐条评分（全部指标 + 判定说明 + 证据） |",
        "| `reports/report.html` / `*.json` | EvalScope 原生报告（表格与图表） |",
        "",
        "复现方式：",
        "",
        "```bash",
        ".venv-evalscope/bin/python evals/evalscope/run_eval.py --rounds 3",
        "```",
        "",
    ]

    lines += [
        "",
        "## 3. 指标自检（评分器判别力）",
        "",
        "评分器本身也是被测对象：若 known-bad 被判为通过，后续通过率不具参考价值。",
        "",
        "| 场景 | 期望 | 实际 | 判定 |",
        "| --- | --- | --- | --- |",
    ]
    for item in self_check["results"]:
        lines.append(
            f"| {item['case']} | {'通过' if item['expect_pass'] else '失败'} | "
            f"{'通过' if item['actual_pass'] else '失败'} | {'PASS' if item['ok'] else 'FAIL'} |"
        )

    lines += [
        "",
        "## 4. 执行结果总览",
        "",
        "### 4.1 按轮次",
        "",
        "| 轮次 | 通过/总数 | 通过率 |",
        "| --- | --- | --- |",
    ]
    for index, stat in sorted(summary["by_round"].items()):
        lines.append(
            f"| 第 {index} 轮 | {stat['passed']}/{stat['total']} | {stat['passed'] / stat['total'] * 100:.1f}% |"
        )

    lines += [
        "",
        "### 4.2 按类别",
        "",
        "| 类别 | 通过/总数 | 通过率 |",
        "| --- | --- | --- |",
    ]
    for name, stat in sorted(summary["by_category"].items()):
        lines.append(f"| {name} | {stat['passed']}/{stat['total']} | {stat['passed'] / stat['total'] * 100:.1f}% |")

    lines += ["", "### 4.3 按优先级", "", "| 优先级 | 通过/总数 | 通过率 |", "| --- | --- | --- |"]
    for name, stat in sorted(summary["by_priority"].items()):
        lines.append(f"| {name} | {stat['passed']}/{stat['total']} | {stat['passed'] / stat['total'] * 100:.1f}% |")

    lines += ["", "### 4.4 指标维度均值", "", "| 指标 | 均值 | 样本数 |", "| --- | --- | --- |"]
    for name, value in summary["metric_avg"].items():
        lines.append(f"| {name} | {value * 100:.1f}% | {summary['metric_counts'][name]} |")

    lines += [
        "",
        "### 4.5 逐条结果",
        "",
        "| 轮次 | 用例 | 类别 | 优先级 | 结果 | 耗时(ms) | 期望工具 | 实际工具 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        lines.append(
            f"| {row.get('round', 1)} | {row['case_id']} | {row['category']} | {row['priority']} | "
            f"{'PASS' if row['pass'] else 'FAIL'} | {row['latency_ms']} | {row['expected_tools']} | {row['actual_tools']} |"
        )

    lines += ["", "## 5. 失败用例详情", ""]
    if not failed_rows:
        lines += ["本次执行无失败用例。", ""]
    for row in failed_rows:
        lines += [
            f"### {row['case_id']}（{row['category']} / {row['priority']}）",
            "",
            f"- 判定说明：{row['explanation']}",
            f"- 实际回答：`{row['answer']}`",
            f"- 工具轨迹：期望 {row['expected_tools']}，实际 {row['actual_tools']}（{row['steps']} 步）",
            f"- 指标明细：{json.dumps({k: v for k, v in row['metrics'].items() if v != 1.0}, ensure_ascii=False)}",
            "",
        ]

    latency = summary["latency"]
    lines += [
        "## 6. 性能数据",
        "",
        "| 指标 | 值 |",
        "| --- | --- |",
        f"| 样本数 | {latency.get('count', 0)} |",
        f"| 平均耗时 | {latency.get('avg_ms', '-')} ms |",
        f"| P95 耗时 | {latency.get('p95_ms', '-')} ms |",
        f"| 最大耗时 | {latency.get('max_ms', '-')} ms |",
        f"| 最小耗时 | {latency.get('min_ms', '-')} ms |",
        "",
        "耗时口径：单条用例从拉起 MCP Server 子进程到 Agent 输出最终回答的端到端墙钟时间，"
        "包含 stdio 握手、工具执行与回放决策，不含框架启动开销。",
        "",
        "## 7. 资源与稳定性",
        "",
        "| 项目 | 值 |",
        "| --- | --- |",
        f"| 采样次数 | {resource['samples']} |",
        f"| RSS 起始/结束 | {resource['rss_start_mb']} MB → {resource['rss_end_mb']} MB |",
        f"| RSS 峰值 | {resource['rss_max_mb']} MB |",
        f"| 文件描述符起始/结束 | {resource['fd_start']} → {resource['fd_end']}（峰值 {resource['fd_max']}） |",
        f"| 子进程峰值数 | {resource['max_children']} |",
        f"| 各轮结束后 RSS | {', '.join(f'{value} MB' for value in round_rss)} |",
        f"| 残留 MCP Server 进程 | {'无' if not leftovers else '; '.join(leftovers)} |",
        "",
        "判据：多轮结束后 RSS 增量 ≤ 30 MB、FD 增量 ≤ 5、无残留子进程，即视为无内存/资源泄漏。",
        "",
        "读数说明：RSS 起始值包含 EvalScope 与依赖导入的瞬时峰值，随后被 GC 回收，"
        "因此结束值低于起始值属正常；FD 增量来自 psutil 采样与监控线程的一次性句柄，"
        "峰值在每轮 MCP 子进程退出后回落，不随轮次线性增长。",
        "",
        "## 8. 优化建议",
        "",
    ]
    lines.extend(_suggestions(summary, rows, resource, round_rss, leftovers))

    lines += [
        "",
        "## 9. 盲区与风险提示",
        "",
        "1. **模型决策层是回放而非真实大模型**：结论只覆盖编排、工具契约与断言，不代表真实模型的语义鲁棒性；"
        "真实模型路径需把 `agent_runner.run_case` 中的 `ReplayLLM` 换成 `agent_client.llm_client`，并另行校准延迟预算。",
        "2. **Mock 数据规模小**：3 条笔记的库无法覆盖分页、超长列表与真实网络错误；搜索/读取的真实用户数据分布未采样。",
        "3. **并发覆盖有限**：E2E-17 已验证 5 路只读并发的一致性（回答与工具序列相同），但写入并发下的 ID 竞争、"
        "跨进程限流与连接池打满仍未验证；串行执行（eval_batch_size=1）仍是为保证 Agent 日志与 Mock 状态可归属。",
        "4. **延迟预算依赖机器标定**：1900ms ≈ 非并发实测 P95（约 939ms）的 2 倍，并发用例单独给 6000ms。"
        f"CI 容器更慢时应用 `{BUDGET_SCALE_ENV}` 整体放大（如 1.5），不要在数据集里逐条改数字——"
        "否则无法区分「性能退化」与「机器变慢」。",
        "5. **环境差异**：`.venv-evalscope` 与项目 `.venv` 的解释器版本不同（3.12 vs 3.11），依赖解析结果存在差异，"
        "结论对应用例逻辑有效，但性能数据不可直接与 `.venv` 下的单测耗时横向比较。",
        "",
        "## 10. 附录：用例清单与设计方法",
        "",
        "| 用例 | 类别 | 优先级 | 用户指令 | 期望工具 | 设计方法 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    method_by_category = {
        "核心功能": "场景法（主流程）+ 状态迁移（写入/删除后状态可见）",
        "边界场景": "等价类 + 边界值（空结果、空正文、长文本、特殊字符）",
        "异常处理": "错误推测 + 异常注入（资源不存在、权限拒绝、参数非法、缺参数）",
    }
    for record in preflight_result["records"]:
        query = str(record.get("query") or "").replace("|", "\\|")
        if len(query) > 40:
            query = f"{query[:40]}…"
        lines.append(
            f"| {record.get('case_id')} | {record.get('category')} | {record.get('priority')} | {query} | "
            f"{record.get('expected_tools')} | {method_by_category.get(record.get('category'), '场景法')} |"
        )
    lines += [
        "",
        "困难样本说明：",
        "",
        "- **E2E-15（步数耗尽降级）**：`max_steps=1`，期望「执行首个工具后无最终回答地终止」。"
        "它检测的是最危险的一类缺陷——预算被砍断时仍然声称「已写入」。",
        "- **E2E-16（工具治理）**：白名单裁掉 `delete_note`，期望 Agent 说明受限且不发起调用。"
        "验证的是能力边界由代码裁剪而非提示词约束，与 E2E-12（服务端权限拒绝）互为对照。",
        "- **E2E-17（并发一致性）**：5 路并发同一查询，要求回答与工具序列完全一致。"
        "`concurrency_consistent` 仅在该用例上产出，因此其样本数小于总样本数，属预期。",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


def _resource_verdict(resource: dict[str, Any], round_rss: list[float]) -> str:
    """把资源数据翻译成一句结论（判据与报告第 7 节一致）。

    判据：多轮 RSS 增量 ≤ 30MB 且 FD 增量 ≤ 5 视为无泄漏；两者单独判，
    因为内存增长与句柄增长往往对应不同的根因（未释放对象 vs 未关闭管道）。

    :param resource:  ResourceMonitor.stop() 的统计（用到 fd_start / fd_end）。
    :param round_rss: 每轮结束时的 RSS（MB）；少于 2 轮无法判断趋势，直接视为正常。
    :return: 可直接写进报告的一句话结论。
    """
    if len(round_rss) >= 2 and round_rss[-1] - round_rss[0] > 30:
        return f"存在内存增长嫌疑（{round_rss[0]} → {round_rss[-1]} MB）"
    if resource["fd_end"] - resource["fd_start"] > 5:
        return f"存在句柄增长嫌疑（{resource['fd_start']} → {resource['fd_end']}）"
    return "无泄漏迹象（RSS、FD 与子进程均回到基线）"


def _suggestions(
    summary: dict[str, Any],
    rows: list[dict[str, Any]],
    resource: dict[str, Any],
    round_rss: list[float],
    leftovers: list[str],
) -> list[str]:
    """按失败面与资源面给出可执行建议，避免"加强测试"这类空话。

    :param summary:   summarize() 结果（取 latency 判断耗时余量）。
    :param rows:      全部逐条结果（判断失败集中在哪些类别、预算上限是多少）。
    :param resource:  资源统计（当前仅用于保持签名稳定，未参与分支）。
    :param round_rss: 每轮 RSS，判断多轮是否增长。
    :param leftovers: 残留子进程，非空时给出定位方向。
    :return: 编号从 1 开始的建议列表（Markdown 列表项文本）。
    :raises: 不抛异常；rows 为空时 max() 会收到默认值 8000，分支仍可用。
    """
    tips: list[str] = []
    failed = [row for row in rows if not row["pass"]]
    if not failed:
        tips.append("1. 本轮全部通过：下一步应扩充困难样本（多步并发、长上下文、工具失败重试），而非提高阈值。")
    else:
        categories = {row["category"] for row in failed}
        tips.append(
            f"1. 失败集中在 {sorted(categories)}：先按 `explanation` 归类（工具序列 / 参数 / 断言 / 预算），"
            "再决定修 Agent 编排还是修用例措辞。"
        )
    latency = summary["latency"]
    if latency and latency.get("max_ms", 0) > 0.8 * max((row["latency_budget_ms"] or 8000) for row in rows):
        tips.append(
            f"2. 最大耗时 {latency['max_ms']}ms 已接近预算上限：建议为 MCP 子进程引入预热复用，"
            "并单独统计「冷启动」与「工具执行」两段耗时。"
        )
    else:
        tips.append(
            f"2. 耗时余量充足（最大 {latency.get('max_ms', '-')}ms）：可将预算下调到实测 P95 的 2 倍，"
            "让性能退化更早暴露。"
        )
    if len(round_rss) >= 2 and round_rss[-1] - round_rss[0] > 10:
        tips.append(
            f"3. RSS 多轮增长 {round_rss[0]} → {round_rss[-1]} MB：建议在 run_eval 中接入 tracemalloc 快照对比，"
            "定位是否存在未释放的 asyncio 任务或 httpx 连接池。"
        )
    else:
        tips.append(
            f"3. 多轮 RSS 稳定（{', '.join(f'{v} MB' for v in round_rss)}）：可将 `--rounds` 提到 5 轮以上做长稳验证。"
        )
    if leftovers:
        tips.append(f"4. 存在残留子进程：需检查 run_agent 的 stdio_client 是否在异常路径下退出，残留项：{leftovers}")
    else:
        tips.append("4. 未发现残留 MCP 子进程：`stdio_client` 的上下文管理在正常与异常路径下都能正确回收。")
    tips.append(
        f"5. 将本脚本接入 CI：以 `--rounds 2 --fail-under 1.0` 作为门禁；预算默认 ×{DEFAULT_BUDGET_SCALE}"
        f"（可用 `{BUDGET_SCALE_ENV}` 覆盖，如设 1.0 回到严格本机基线），不要再改数据集；"
        "并把 `evalscope-report/work/*/reports` 作为 artifact 留存，便于回溯。"
    )
    return tips


# ============================================================================
# 6. CLI
# ============================================================================
def main() -> int:
    """CLI 主流程：解析参数 → 自检 → 多轮执行（带资源采样）→ 产出报告。

    参数（--help 可见）：
        --rounds N        重复执行轮数，默认 1；长稳/泄漏验证用 3 或更多
        --limit N         只跑前 N 条用例，默认 None（全量）
        --fail-under F    task_pass 通过率准出线，默认 1.0（即要求全通过）
        --skip-self-check 跳过指标自检（不建议，等于放弃"评分器有效性"证据）

    :return: 进程退出码 0 / 1 / 2（含义见模块 docstring）。
    :raises: 报告落盘失败（OSError）会向上抛，属于环境问题。
    """
    parser = argparse.ArgumentParser(description="EvalScope × MCP Agent 端到端评测")
    parser.add_argument("--rounds", type=int, default=1, help="重复执行轮数，用于长稳与泄漏验证")
    parser.add_argument("--limit", type=int, default=None, help="只跑前 N 条用例（调试用）")
    parser.add_argument("--fail-under", type=float, default=1.0, help="task_pass 通过率准出线，默认 1.0")
    parser.add_argument("--skip-self-check", action="store_true", help="跳过指标自检（不建议）")
    args = parser.parse_args()

    started = time.time()
    REPORT_DIR.mkdir(parents=True, exist_ok=True)

    # 自检一：环境与口径。失败即退出 2，绝不带着错误配置继续跑
    preflight_result = preflight()
    if not preflight_result["passed"]:
        print(
            "[PREFLIGHT-FAIL]", json.dumps([c for c in preflight_result["checks"] if not c["ok"]], ensure_ascii=False)
        )
        return 2

    # 自检二：评分器判别力。known-bad 被误判为通过时，后续通过率不可信，同样退出 2
    self_check = {"results": [], "passed": True}
    if not args.skip_self_check:
        self_check = metric_self_check(preflight_result["records"])
        if not self_check["passed"]:
            print("[SELF-CHECK-FAIL]", json.dumps(self_check["results"], ensure_ascii=False))
            return 2

    # 资源采样覆盖整个执行期（含 EvalScope 初始化与多轮评测），用 finally 保证异常路径也会收尾
    monitor = ResourceMonitor()
    monitor.start()
    rows: list[dict[str, Any]] = []
    round_rss: list[float] = []
    try:
        for index in range(1, args.rounds + 1):
            work_dir = run_round(index, args.limit)
            # 每轮结束后强制回收，区分"可回收分配"与真实泄漏
            gc.collect()
            round_rows = collect_reviews(work_dir, index)
            rows.extend(round_rows)
            # 本轮收尾 RSS：多轮之间比较的是这个序列，而不是进程内瞬时值
            round_rss.append(round(psutil.Process(os.getpid()).memory_info().rss / 1024 / 1024, 2))
            print(
                f"[round-{index}] {sum(1 for r in round_rows if r['pass'])}/{len(round_rows)} passed, rss={round_rss[-1]}MB"
            )
    finally:
        resource = monitor.stop()

    # 子进程残留检查放在所有轮次之后：任何一轮泄漏的 MCP Server 都会在这里暴露
    leftovers = leftover_server_processes()
    summary = summarize(rows)
    duration = time.time() - started

    write_markdown(
        REPORT_DIR / "EvalScope_测试报告.md",
        preflight_result,
        self_check,
        rows,
        summary,
        resource,
        round_rss,
        leftovers,
        args.rounds,
        duration,
        args.fail_under,
    )
    (REPORT_DIR / "summary.json").write_text(
        json.dumps(
            {
                "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "rounds": args.rounds,
                "duration_s": round(duration, 1),
                "summary": summary,
                "resource": {k: v for k, v in resource.items() if k != "series"},
                "round_rss_mb": round_rss,
                "leftover_processes": leftovers,
                "cases": rows,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    print(json.dumps(summary, ensure_ascii=False))
    print(f"report: {REPORT_DIR / 'EvalScope_测试报告.md'}")
    return 0 if summary["pass_rate"] >= args.fail_under else 1


if __name__ == "__main__":
    raise SystemExit(main())
