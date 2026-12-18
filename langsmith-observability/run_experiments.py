"""A/B 实验执行器：直接服务调用（A） vs LangChain 链（B）。

职责
----
1. 用同一批 11 条用例（``datasets.CASES``）分别驱动两个变体：
   - **A_direct**：手工调用 ``FlomoService`` 的 prepare/submit/finalize 等步骤，
     模拟"未接入 LangChain"的基线实现；
   - **B_langchain_chain**：调用 ``langchain-implementation`` 里的 Runnable 链，
     每条 run 自动带上统一 tags/metadata，可在 LangSmith 侧过滤；
2. 用 ``evaluators`` 的纯函数给每条用例打分，聚合出通过率/延迟/失败清单；
3. 按模式把结果写成 ``reports/experiment-<mode>-<时间戳>.json``。

三种模式
--------
- ``local``：不依赖 LangSmith 云端，本机跑全部用例，输出真实延迟/通过率，
  同时写本地 trace（JSONL）与实验报告 JSON；
- ``cloud``：调用 ``langsmith.Client.evaluate`` 把同一批用例跑成 LangSmith Experiment，
  自动带上 tags/metadata 与自定义评估器；
- ``auto``：先探测云端可达性，可达走 cloud，否则降级 local 并明确打印原因。

约定与边界
----------
- **可重复性**：写/删会改变 mock 内存库，因此每个变体开始前、以及每条写/删用例
  之后都调用 ``reset_mock_database()``，保证每条用例的起点一致；
- **零网络**：A/B 都用 ``api_url="https://mock.test"`` 的内存 mock，不会打到真实 flomo；
- **云端有成本**：``cloud`` 模式会在 LangSmith 建 Dataset/Experiment 并上传 trace，
  评审时只跑 ``local`` 或离线测试即可；
- **单轮结论**：每变体仅 11 行、执行一轮，延迟受冷启动污染，不构成容量结论。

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
# 直接按脚本方式运行时（非包导入），需要把本目录与被测模块目录加入 sys.path。
# 顺序上先插本目录、再插 langchain-implementation，最终 index 0 是后者。
sys.path.insert(0, str(MODULE_DIR))
sys.path.insert(0, str(REPO_ROOT / "langchain-implementation"))

from bootstrap import LocalTraceRecorder, cloud_available, configure_tracing, get_client, run_config  # noqa: E402
from datasets import CASES, DATASET_NAME, ExperimentCase, create_or_get_dataset, dump_dataset_json  # noqa: E402
from evaluators import DEFAULT_LATENCY_BUDGET_MS, evaluate_all, normalize_error  # noqa: E402

import flomo as lc_flomo  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("langsmith_observability.experiments")

# 实验产物目录：JSON 报告落这里（reports/ 内的 observability-report.md 为分析文档）
REPORT_DIR = MODULE_DIR / "reports"


# ---------------------------------------------------------------------------
# 变体 A：直接调用 Service（无链、无 LangChain 事件）
# ---------------------------------------------------------------------------
async def invoke_direct(service: "lc_flomo.FlomoService", tool: str, payload: dict[str, Any]) -> Any:
    """模拟"未接入 LangChain"的实现：手工编排步骤。

    Args:
        service: 共享的 ``FlomoService`` 实例（内存 mock，无真实网络）。
        tool: 工具名，必须是四个之一。
        payload: 工具入参 dict，原样传给对应服务方法。

    Returns:
        Pydantic 结果模型（``WriteNoteResult`` / ``SearchNotesResult`` / ``Note`` 等），
        由调用方决定是否 ``model_dump()``。

    Raises:
        ValueError: ``tool`` 不在支持列表内（快速失败，避免静默跳过用例）。
        FlomoError 及子类: 业务失败（note_not_found / permission_denied 等）。
        pydantic.ValidationError: 入参校验失败（如空白内容 / 空关键字）。

    Notes:
        与 B 变体的唯一差异是**没有 LangChain 编排层**：没有 RunnableSequence、
        没有事件回调、没有额外重试包装，因此是测量"链开销"的对照基线。
        写操作这里手工串了 prepare → submit → finalize 三步，与写链结构一一对应。
    """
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
    """按工具取链；所有链都挂了统一 run_name/tags，LangSmith 侧可直接过滤。

    Args:
        service: 共享的 ``FlomoService`` 实例。
        tool: 工具名。

    Returns:
        对应工具的 ``Runnable``（写链为 validate→submit→finalize 三段）。

    Raises:
        KeyError: ``tool`` 不在四个工具内。

    Notes:
        每次都重新构建链，因此测量值**包含构建开销**（这是 B 变体 p95 偏高的
        原因之一）；生产 server 在导入期构建并复用，实际热态开销更低。
    """
    builders = {
        "write_note": lc_flomo.build_write_chain,
        "search_note": lc_flomo.build_search_chain,
        "read_note": lc_flomo.build_read_chain,
        "delete_note": lc_flomo.build_delete_chain,
    }
    return builders[tool](service)


async def invoke_chain(service: "lc_flomo.FlomoService", tool: str, payload: dict[str, Any]) -> Any:
    """以链方式执行一次工具调用，并挂上统一观测标签。

    Args:
        service: 共享的 ``FlomoService`` 实例。
        tool: 工具名（同时作为 run 名）。
        payload: 工具入参。

    Returns:
        链的输出（Pydantic 结果模型）。

    Raises:
        与 ``build_chain`` / ``ainvoke`` 一致：``KeyError``（未知工具）、
        业务异常、Pydantic 校验异常。

    Notes:
        ``run_config(...)`` 生成 ``tags=[flomo, langchain-implementation, <tool>,
        experiment:ab-local]``，LangSmith 侧可按这三段任意组合过滤；
        ``experiment:ab-local`` 把 A/B 全部 run 归到同一实验批次。
    """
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
    """执行一条用例：记录耗时、输出/错误码，并跑自定义评估器。

    Args:
        case: 用例（tool + payload + expected）。
        invoker: 执行函数 ``async (tool, payload) -> result``；
            本地模式下是 ``invoke_direct`` / ``invoke_chain`` 的偏函数包装。

    Returns:
        ``{"case": ExperimentCase, "actual": {...}, "scores": [...]}``。
        ``actual`` 字段：``ok`` / ``output`` / ``error``（错误码）/ ``latency_ms`` / ``tokens``。

    Raises:
        不向上抛异常：**失败本身也是实验数据**，被捕获后转成 ``error`` 错误码。
        只有评估器内部的数据格式错误（如 checks 值不可转 int）才会外泄。

    Notes:
        延迟口径：``perf_counter`` 包住 ``await invoker(...)``，含事件循环调度与
        链构建时间；异常路径同样计时，因此"失败很快"也会如实反映。
        ``tokens`` 恒为 None：当前链路无 LLM 调用（见 ``evaluators.evaluate_token_usage``）。
    """
    started = time.perf_counter()
    output: Any = None
    error: Optional[BaseException] = None
    try:
        result = await invoker(case.tool, case.payload)
        # 统一成 dict：既便于 JSON 落盘，也便于评估器按字段断言
        output = result.model_dump() if hasattr(result, "model_dump") else result
    except BaseException as exc:  # noqa: BLE001 - 失败也是实验数据
        error = exc
    latency_ms = (time.perf_counter() - started) * 1000

    actual = {
        "ok": error is None,
        "output": output,
        "error": normalize_error(error),  # 统一成稳定错误码，避免依赖异常类名
        "latency_ms": latency_ms,
        "tokens": None,  # 当前链无 LLM 调用
    }
    scores = evaluate_all(actual, case.expected, DEFAULT_LATENCY_BUDGET_MS)
    return {"case": case, "actual": actual, "scores": scores}


def _p95(values: list[float]) -> float:
    """P95：样本少时用最大值，避免小样本分位数误导。

    Args:
        values: 延迟样本（毫秒）。

    Returns:
        P95 延迟；空列表返回 0.0。

    Raises:
        不抛异常。

    Notes:
        样本 <20 时直接返回 max：11 条用例下真实 P95 缺乏统计意义，
        取最大值反而更保守（报告里会同时给出 avg/max，读者可自行判断）。
        样本 ≥20 时用"最近秩法"（``ordered[int(n*0.95)-1]``），不做插值。
    """
    if not values:
        return 0.0
    if len(values) < 20:
        return max(values)
    ordered = sorted(values)
    return ordered[int(len(ordered) * 0.95) - 1]


def summarize(variant: str, results: list[dict[str, Any]]) -> dict[str, Any]:
    """聚合指标：通过率、延迟分布、失败用例清单。

    Args:
        variant: 变体名（``A_direct`` / ``B_langchain_chain``）。
        results: :func:`run_case` 的返回列表。

    Returns:
        ``{"variant", "total", "passed", "pass_rate", "correctness_rate",
        "error_semantics_rate", "latency_ms": {"avg","p95","max"}, "failures": [...]}``。

    Raises:
        ValueError: ``results`` 为空时 ``max()``/``statistics.fmean()`` 抛出
            （正常流程至少 11 条，不会触发）。

    Notes:
        指标依赖 ``evaluate_all`` 的**固定顺序**：``scores[0]``=correctness、
        ``scores[1]``=error_semantics。因此 ``passed`` 定义为两者同时为 1
        （token 为 None 不参与、latency 单独看，避免把性能问题算作功能失败）。
        ``failures`` 里只带 score==0 的 comment，便于报告直接定位原因。
    """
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
    """本地 A/B：每个变体前重置内存库，保证两次实验起点一致。

    Args:
        settings: 配置对象；本函数**不使用**它（保留参数是为了与 ``run_cloud``
            签名一致，方便 ``main`` 统一调度）。即使没有密钥也能运行。

    Returns:
        本地实验报告 dict：``mode="local"`` + 元信息 + ``variants``（两个变体汇总）。

    Raises:
        OSError: 本地 trace 目录不可写时（``LocalTraceRecorder`` 初始化/落盘）。
        其余异常来自被测链，但已被 :func:`run_case` 捕获为用例失败。

    Notes:
        - 全程不触网：``api_url="https://mock.test"`` 走内存 mock；
        - 每个变体开始、以及每条写/删用例后都 reset，避免用例间状态污染
          （例如 ``delete_ok`` 删掉 id=2 后，后续用例不应受影响）；
        - 每条用例额外写一条本地 JSONL trace，名形如
          ``A_direct:write_ok``，与云端 run 名可对应。
    """
    recorder = LocalTraceRecorder(module="experiments")
    service = lc_flomo.FlomoService(
        lc_flomo.FlomoSettings(
            api_url="https://mock.test",
            max_attempts=2,
            transport=None,  # 显式置空：强制走内存 mock，杜绝误触网
        )
    )
    # 用 lambda 延迟绑定：invoker 签名统一成 (tool, payload)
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

    Args:
        settings: 配置对象，用于创建 ``langsmith.Client``（必须有有效 api_key）。

    Returns:
        ``{"mode": "cloud", "experiments": {<variant>: {...}}}``，每个变体含
        ``experiment_name`` / ``rows`` / ``scores``（各指标均值）三个键。

    Raises:
        RuntimeError: 缺 ``LANGCHAIN_API_KEY``（由 ``get_client`` 抛出）。
        Exception: 网络/鉴权/Dataset 创建失败等，由 ``main`` 捕获后降级本地。

    Notes:
        - 目标函数是 async，必须用 ``aevaluate``；``evaluate`` 只接受同步函数。
        - 并发设为 1：用例里有写/删操作，共享内存库，串行执行才能保证可重复。
        - 每次 ``target`` 调用前重置 mock 库，与本地模式的隔离策略一致。
        - 云端会真实产生 Experiment 与 trace 数据（评审慎用，避免无谓开销）。
        - 三条评估器各自独立调用 ``evaluate_all`` 再取下标，属于刻意冗余：
          LangSmith 侧每条评估器是一个独立反馈列，无法复用一次计算结果。
    """
    from langsmith import aevaluate

    client = get_client(settings)
    create_or_get_dataset(client)  # 幂等：已存在的 11 条用例不会重复灌入
    service = lc_flomo.FlomoService(lc_flomo.FlomoSettings(api_url="https://mock.test", max_attempts=2))

    # 云端评估器：把纯函数适配成 LangSmith 的 (inputs, outputs, reference_outputs) 回调
    # 注意入参顺序是 SDK 约定，不能改；reference_outputs 里带 expected。
    def correctness(inputs: dict[str, Any], outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
        return evaluate_all(outputs, reference_outputs["expected"])[0]

    def error_semantics(inputs: dict[str, Any], outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
        return evaluate_all(outputs, reference_outputs["expected"])[1]

    def latency(inputs: dict[str, Any], outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
        return evaluate_all(outputs, reference_outputs["expected"])[2]

    experiments: dict[str, Any] = {}
    for variant in ("A_direct", "B_langchain_chain"):
        async def target(inputs: dict[str, Any], _variant: str = variant) -> dict[str, Any]:
            """云端目标函数：执行一条用例，返回评估器可读的 actual 结构。

            默认参数 ``_variant`` 用来在循环中固定当前变体（避免闭包晚绑定）。
            任何异常都被转成 ``{"ok": False, "error": <错误码>}``，
            这样"预期失败"的用例才能被正常评分，而不是让整个 Experiment 中断。
            """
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
            max_concurrency=1,  # 共享内存库 → 必须串行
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
                # 跳过 None（token 指标未产出/不适用），避免把"不适用"算进均值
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
    """命令行入口：按模式执行并落盘实验报告。

    Args:
        无（从 ``sys.argv`` 读取 ``--mode {local,cloud,auto}``，默认 ``auto``）。

    Returns:
        None。副作用：导出数据集 JSON、写实验报告、打印汇总到 stdout。

    Raises:
        SystemExit: ``--mode`` 取值非法时由 argparse 抛出。
        Exception: 本地模式执行失败（云端失败会先降级再跑本地，本地再失败才外泄）。

    Notes:
        执行顺序：
        1. ``configure_tracing`` 装配环境变量（早于被测链的导入期行为）；
        2. 导出数据集 JSON（离线评审用，与云端内容同源）；
        3. ``auto`` 用 TCP 探测决定 cloud/local；
        4. local 模式强制关闭云端上报，避免 SDK 反复重试拖慢实验；
        5. 云端异常一律降级本地，并在报告里标 ``degraded_from``。

        报告文件名 ``experiment-<实际执行模式>-<YYYYmmdd-HHMMSS>.json``，
        因此"云端失败降级"会产生 ``experiment-local-*.json`` 且带 ``degraded_from``。
    """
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
        report["degraded_from"] = mode  # 留痕：原始期望模式 vs 实际执行模式
        mode = "local"

    path = REPORT_DIR / f"experiment-{mode}-{stamp}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"实验报告: {path}")
    for variant in report.get("variants", []):
        # 云端报告结构是 experiments（无 variants），因此这段只在本地/降级时输出
        print(
            f"{variant['variant']}: pass={variant['pass_rate']:.2%} "
            f"avg={variant['latency_ms']['avg']}ms p95={variant['latency_ms']['p95']}ms "
            f"failures={len(variant['failures'])}"
        )


if __name__ == "__main__":
    main()
