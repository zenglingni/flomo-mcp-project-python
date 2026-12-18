"""A/B 实验执行器：直接服务调用（A） vs LangChain 链（B）。

两种模式
--------
- ``local``：不依赖 LangSmith 云端，本机跑全部用例，输出真实延迟/通过率，
  同时写本地 trace（JSONL）与实验报告 JSON；
- ``cloud``：调用 ``langsmith.Client.evaluate`` 把同一批用例跑成 LangSmith Experiment，
  自动带上 tags/metadata 与自定义评估器；
- ``auto``：先探测云端可达性，可达走 cloud，否则降级 local 并明确打印原因。

用法::

    .venv/bin/python langsmith-observability/run_experiments.py --mode auto
    .venv/bin/python langsmith-observability/run_experiments.py --mode local
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import statistics
import sys
import time
from pathlib import Path
from typing import Any, Callable, Optional

MODULE_DIR = Path(__file__).resolve().parent
REPO_ROOT = MODULE_DIR.parent
sys.path.insert(0, str(MODULE_DIR))
sys.path.insert(0, str(REPO_ROOT / "langchain-implementation"))

from bootstrap import LocalTraceRecorder, cloud_available, configure_tracing, get_client, run_config  # noqa: E402
from datasets import CASES, DATASET_NAME, ExperimentCase, create_or_get_dataset, dump_dataset_json  # noqa: E402
from evaluators import DEFAULT_LATENCY_BUDGET_MS, evaluate_all, normalize_error  # noqa: E402

import flomo as lc_flomo  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("langsmith_observability.experiments")

REPORT_DIR = MODULE_DIR / "reports"


# ---------------------------------------------------------------------------
# 变体 A：直接调用 Service（无链、无 LangChain 事件）
# ---------------------------------------------------------------------------
async def invoke_direct(service: "lc_flomo.FlomoService", tool: str, payload: dict[str, Any]) -> Any:
    """模拟"未接入 LangChain"的实现：手工编排步骤。"""
    if tool == "write_note":
        prepared = service.prepare_write(payload)
        submitted = await service.submit_write(prepared)
        return service.finalize_write(submitted)
    if tool == "search_note":
        return service.run_search(service.prepare_search(payload))
    if tool == "read_note":
        return service.read(payload)
    if tool == "delete_note":
        return service.delete(payload)
    raise ValueError(f"未知工具: {tool}")


# ---------------------------------------------------------------------------
# 变体 B：LangChain Chain（带统一 tags，接入观测体系）
# ---------------------------------------------------------------------------
def build_chain(service: "lc_flomo.FlomoService", tool: str) -> Any:
    """按工具取链；所有链都挂了统一 run_name/tags，LangSmith 侧可直接过滤。"""
    builders = {
        "write_note": lc_flomo.build_write_chain,
        "search_note": lc_flomo.build_search_chain,
        "read_note": lc_flomo.build_read_chain,
        "delete_note": lc_flomo.build_delete_chain,
    }
    return builders[tool](service)


async def invoke_chain(service: "lc_flomo.FlomoService", tool: str, payload: dict[str, Any]) -> Any:
    chain = build_chain(service, tool)
    config = run_config(module="langchain-implementation", name=tool, experiment="ab-local")
    return await chain.ainvoke(payload, config=config)


# ---------------------------------------------------------------------------
# 单用例执行 + 指标评估
# ---------------------------------------------------------------------------
async def run_case(
    case: ExperimentCase,
    invoker: Callable[[str, dict[str, Any]], Any],
) -> dict[str, Any]:
    """执行一条用例：记录耗时、输出/错误码，并跑自定义评估器。"""
    started = time.perf_counter()
    output: Any = None
    error: Optional[BaseException] = None
    try:
        result = await invoker(case.tool, case.payload)
        output = result.model_dump() if hasattr(result, "model_dump") else result
    except BaseException as exc:  # noqa: BLE001 - 失败也是实验数据
        error = exc
    latency_ms = (time.perf_counter() - started) * 1000

    actual = {
        "ok": error is None,
        "output": output,
        "error": normalize_error(error),
        "latency_ms": latency_ms,
        "tokens": None,  # 当前链无 LLM 调用
    }
    scores = evaluate_all(actual, case.expected, DEFAULT_LATENCY_BUDGET_MS)
    return {"case": case, "actual": actual, "scores": scores}


def _p95(values: list[float]) -> float:
    """P95：样本少时用最大值，避免小样本分位数误导。"""
    if not values:
        return 0.0
    if len(values) < 20:
        return max(values)
    ordered = sorted(values)
    return ordered[int(len(ordered) * 0.95) - 1]


def summarize(variant: str, results: list[dict[str, Any]]) -> dict[str, Any]:
    """聚合指标：通过率、延迟分布、失败用例清单。"""
    correctness = [r["scores"][0]["score"] for r in results]
    error_semantics = [r["scores"][1]["score"] for r in results]
    latency = [r["actual"]["latency_ms"] for r in results]
    passed = [c == 1 and e == 1 for c, e in zip(correctness, error_semantics)]
    return {
        "variant": variant,
        "total": len(results),
        "passed": sum(1 for p in passed if p),
        "pass_rate": round(sum(1 for p in passed if p) / max(len(results), 1), 4),
        "correctness_rate": round(sum(1 for c in correctness if c == 1) / max(len(correctness), 1), 4),
        "error_semantics_rate": round(sum(1 for e in error_semantics if e == 1) / max(len(error_semantics), 1), 4),
        "latency_ms": {
            "avg": round(statistics.fmean(latency), 3),
            "p95": round(_p95(latency), 3),
            "max": round(max(latency), 3),
        },
        "failures": [
            {
                "case_id": r["case"].case_id,
                "tool": r["case"].tool,
                "expected": r["case"].expected,
                "actual": r["actual"],
                "scores": [s["comment"] for s in r["scores"] if s["score"] == 0],
            }
            for r, p in zip(results, passed)
            if not p
        ],
    }


async def run_local(settings: Any) -> dict[str, Any]:
    """本地 A/B：每个变体前重置内存库，保证两次实验起点一致。"""
    recorder = LocalTraceRecorder(module="experiments")
    service = lc_flomo.FlomoService(
        lc_flomo.FlomoSettings(
            api_url="https://mock.test",
            max_attempts=2,
            transport=None,
        )
    )
    variants: list[tuple[str, Callable[[str, dict[str, Any]], Any]]] = [
        ("A_direct", lambda tool, payload: invoke_direct(service, tool, payload)),
        ("B_langchain_chain", lambda tool, payload: invoke_chain(service, tool, payload)),
    ]

    report: dict[str, Any] = {
        "mode": "local",
        "dataset": DATASET_NAME,
        "case_count": len(CASES),
        "latency_budget_ms": DEFAULT_LATENCY_BUDGET_MS,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "variants": [],
    }
    for variant_name, invoker in variants:
        lc_flomo.FlomoService.reset_mock_database()  # 用例间也重置，避免写/删互相影响
        results: list[dict[str, Any]] = []
        for case in CASES:
            result = await run_case(case, invoker)
            results.append(result)
            recorder.record(
                name=f"{variant_name}:{case.case_id}",
                inputs={"tool": case.tool, "payload": case.payload},
                output=result["actual"]["output"],
                latency_ms=result["actual"]["latency_ms"],
                metadata={"variant": variant_name, "error": result["actual"]["error"]},
            )
            if case.tool in {"write_note", "delete_note"}:
                # 写/删会改变库状态：恢复种子数据，保证下一条用例的可重复性
                lc_flomo.FlomoService.reset_mock_database()
        report["variants"].append(summarize(variant_name, results))
    report["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    return report


async def run_cloud(settings: Any) -> dict[str, Any]:
    """云端 A/B：LangSmith Experiment（数据、评估器、实验名都在平台上留痕）。

    注意：目标函数是 async，必须用 ``aevaluate``；``evaluate`` 只接受同步函数。
    并发设为 1：用例里有写/删操作，共享内存库，串行执行才能保证可重复。
    """
    from langsmith import aevaluate

    client = get_client(settings)
    create_or_get_dataset(client)
    service = lc_flomo.FlomoService(lc_flomo.FlomoSettings(api_url="https://mock.test", max_attempts=2))

    # 云端评估器：把纯函数适配成 LangSmith 的 (inputs, outputs, reference_outputs) 回调
    def correctness(inputs: dict[str, Any], outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
        return evaluate_all(outputs, reference_outputs["expected"])[0]

    def error_semantics(inputs: dict[str, Any], outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
        return evaluate_all(outputs, reference_outputs["expected"])[1]

    def latency(inputs: dict[str, Any], outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
        return evaluate_all(outputs, reference_outputs["expected"])[2]

    experiments: dict[str, Any] = {}
    for variant in ("A_direct", "B_langchain_chain"):
        async def target(inputs: dict[str, Any], _variant: str = variant) -> dict[str, Any]:
            lc_flomo.FlomoService.reset_mock_database()
            started = time.perf_counter()
            try:
                if _variant == "A_direct":
                    result = await invoke_direct(service, inputs["tool"], inputs["payload"])
                else:
                    result = await invoke_chain(service, inputs["tool"], inputs["payload"])
                output = result.model_dump() if hasattr(result, "model_dump") else result
                return {"ok": True, "output": output, "error": None,
                        "latency_ms": (time.perf_counter() - started) * 1000, "tokens": None}
            except BaseException as exc:  # noqa: BLE001 - 失败也是实验数据
                return {"ok": False, "output": None, "error": normalize_error(exc),
                        "latency_ms": (time.perf_counter() - started) * 1000, "tokens": None}

        results = await aevaluate(
            target,
            data=DATASET_NAME,
            evaluators=[correctness, error_semantics, latency],
            experiment_prefix=f"flomo-{variant}",
            metadata={"variant": variant, "module": "langchain-implementation"},
            max_concurrency=1,
        )
        # 逐行消费结果，聚合出与本地报告同口径的指标。
        # 说明：SDK 不同版本里 evaluation_results 可能是 dict{"results": [...]} 或 list，
        # 元素也可能是 dict 或 EvaluationResult 对象，这里统一做兼容提取。
        scores: dict[str, list[float]] = {}
        row_count = 0
        async for row in results:
            row_count += 1
            payload = row.get("evaluation_results") or {}
            if isinstance(payload, dict):
                entries = payload.get("results") or []
            elif isinstance(payload, list):
                entries = payload
            else:
                entries = []
            for entry in entries:
                key = entry.get("key") if isinstance(entry, dict) else getattr(entry, "key", None)
                score = entry.get("score") if isinstance(entry, dict) else getattr(entry, "score", None)
                if key and score is not None:
                    scores.setdefault(str(key), []).append(float(score))
        experiments[variant] = {
            "experiment_name": getattr(results, "experiment_name", f"flomo-{variant}"),
            "rows": row_count,
            "scores": {key: round(statistics.fmean(values), 4) for key, values in scores.items()},
        }
        logger.info("云端实验完成", extra={"variant": variant, "rows": row_count})
    return {"mode": "cloud", "experiments": experiments}


def main() -> None:
    """命令行入口：按模式执行并落盘实验报告。"""
    parser = argparse.ArgumentParser(description="flomo LangSmith A/B 实验执行器")
    parser.add_argument("--mode", choices=["local", "cloud", "auto"], default="auto")
    args = parser.parse_args()

    settings = configure_tracing()
    dataset_path = dump_dataset_json()
    logger.info("数据集已导出", extra={"path": str(dataset_path), "cases": len(CASES)})

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")

    mode = args.mode
    if mode == "auto":
        reachable = cloud_available(settings)
        logger.info("云端可达性探测", extra={"reachable": reachable})
        mode = "cloud" if reachable else "local"

    if mode == "local":
        # 云端不可用时关闭上传，避免 SDK 反复重试拖慢实验；本地 trace 仍然全量落盘
        import os

        os.environ["LANGCHAIN_TRACING_V2"] = "false"
        logger.warning("云端上报已关闭（网络不可达或显式 local 模式），本地 trace 照常记录")

    try:
        report = asyncio.run(run_cloud(settings)) if mode == "cloud" else asyncio.run(run_local(settings))
    except Exception as exc:  # noqa: BLE001 - 云 API 不可达时降级，不直接崩
        logger.error("实验执行失败，降级本地模式: %s", exc)
        report = asyncio.run(run_local(settings))
        report["degraded_from"] = mode
        mode = "local"

    path = REPORT_DIR / f"experiment-{mode}-{stamp}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"实验报告: {path}")
    for variant in report.get("variants", []):
        print(
            f"{variant['variant']}: pass={variant['pass_rate']:.2%} "
            f"avg={variant['latency_ms']['avg']}ms p95={variant['latency_ms']['p95']}ms "
            f"failures={len(variant['failures'])}"
        )


if __name__ == "__main__":
    main()
