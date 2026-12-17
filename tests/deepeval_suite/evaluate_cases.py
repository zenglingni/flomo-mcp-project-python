"""调用 DeepEval 执行指标并抽取结构化结果。"""
from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any

from deepeval import evaluate
from deepeval.evaluate.configs import AsyncConfig, CacheConfig, DisplayConfig, ErrorConfig
from deepeval.metrics import (
    BaseMetric,
    GEval,
    ToolCorrectnessMetric,
)
from deepeval.test_case import LLMTestCase, SingleTurnParams, ToolCall

from tests.deepeval_suite.cases import CONTROL_CASES
from tests.deepeval_suite.runner import AgentRun

LATENCY_BUDGET_SECONDS = 8.0


class LatencyBudgetMetric(BaseMetric):
    """自定义确定性指标：端到端耗时是否在预算内。

    DeepEval 内置的 ResponseLatencyMetric 只接受会话/音频用例，
    这里按 BaseMetric 约定实现单轮版本，指标名与阈值都会进入原生结果文件。
    """

    def __init__(self, max_latency_seconds: float = LATENCY_BUDGET_SECONDS):
        self.threshold = 1.0
        self.max_latency_seconds = max_latency_seconds
        self.include_reason = True
        self.async_mode = False
        self.strict_mode = False
        self.verbose_mode = False
        super().__init__()

    @property
    def __name__(self) -> str:
        return "Latency Budget"

    def measure(self, test_case: LLMTestCase, *args, **kwargs) -> float:
        elapsed = float(test_case.completion_time or 0.0)
        self.score = 1.0 if elapsed <= self.max_latency_seconds else 0.0
        self.reason = (
            f"端到端耗时 {elapsed * 1000:.0f} ms，预算 {self.max_latency_seconds * 1000:.0f} ms"
        )
        self.success = self.score >= self.threshold
        return self.score

    async def a_measure(self, test_case: LLMTestCase, *args, **kwargs) -> float:
        return self.measure(test_case)


class ToolArgumentMetric(BaseMetric):
    """参数级工具断言。

    实测发现 DeepEval 4.3.7 的 ToolCorrectnessMetric 在 exact 模式下只比较工具名，
    参数被改错仍会判通过（见 CTRL-BAD-PARAM 对照）。这里补一层参数级校验，
    否则"工具对了但参数错"会被漏报。
    """

    def __init__(self):
        self.threshold = 1.0
        self.include_reason = True
        self.async_mode = False
        self.strict_mode = False
        self.verbose_mode = False
        super().__init__()

    @property
    def __name__(self) -> str:
        return "Tool Argument Exactness"

    @staticmethod
    def _signature(tools) -> list[tuple[str, str]]:
        return [
            (tool.name, json.dumps(tool.input_parameters or {}, ensure_ascii=False, sort_keys=True))
            for tool in (tools or [])
        ]

    def measure(self, test_case: LLMTestCase, *args, **kwargs) -> float:
        expected = self._signature(test_case.expected_tools)
        actual = self._signature(test_case.tools_called)
        self.score = 1.0 if expected == actual else 0.0
        self.reason = "工具参数与期望完全一致" if self.score else f"期望 {expected}，实际 {actual}"
        self.success = self.score >= self.threshold
        return self.score

    async def a_measure(self, test_case: LLMTestCase, *args, **kwargs) -> float:
        return self.measure(test_case)


def build_metrics(judge: Any, mode: str) -> list[BaseMetric]:
    """确定性指标始终执行；LLM 指标仅在 real 模式追加。

    指标选择依据（DeepEval 4.3.7 实测）：
    - ToolCorrectnessMetric：只比较工具名，参数需由自定义指标兜底；
    - LatencyBudgetMetric：内置 ResponseLatency 仅支持会话/音频用例；
    - GEval：GoalAccuracy / TaskCompletion 属于会话型指标，不接受单轮测试用例；
      同时 GEval 不依赖 embeddings，DeepSeek 无需额外提供向量接口。
    """
    metrics: list[BaseMetric] = [
        ToolCorrectnessMetric(
            threshold=1.0,
            should_exact_match=True,
            should_consider_ordering=True,
            model=judge,
            include_reason=True,
            async_mode=False,
        ),
        LatencyBudgetMetric(max_latency_seconds=LATENCY_BUDGET_SECONDS),
        ToolArgumentMetric(),
    ]
    if mode == "real":
        # 💡 GoalAccuracy / TaskCompletion 在 4.3.7 只接受会话型用例，
        # 单轮 LLMTestCase 用 GEval 承载语义质量判定（同属 DeepEval 原生指标）。
        metrics.append(
            GEval(
                name="Answer Quality",
                criteria=(
                    "判断实际回答是否准确完成用户指令：事实与工具执行结果一致，"
                    "包含用户需要的关键内容，不编造未发生的结果，失败时如实说明原因。"
                ),
                evaluation_params=[
                    SingleTurnParams.INPUT,
                    SingleTurnParams.ACTUAL_OUTPUT,
                    SingleTurnParams.EXPECTED_OUTPUT,
                ],
                model=judge,
                threshold=0.8,
                async_mode=False,
            )
        )
    return metrics


def evaluate_runs(runs: list[AgentRun], judge: Any, mode: str):
    """执行 DeepEval 评测，返回原生 EvaluationResult。

    配置说明：
    - run_async=False：串行调用 Judge，避免并发触发限流导致分数缺失；
    - write_cache=False / use_cache=False：不复用历史分数，保证每次都是当次实测；
    - ignore_errors=True：单个指标异常不中断整批，但会作为 error 进入报告并判失败。
    """
    test_cases: list[LLMTestCase] = [run.to_test_case() for run in runs]
    return evaluate(
        test_cases=test_cases,
        metrics=build_metrics(judge, mode),
        display_config=DisplayConfig(
            show_indicator=False,
            print_results=False,
            truncate_passing_cases=False,
            inspect_after_run=False,
        ),
        async_config=AsyncConfig(run_async=False),
        cache_config=CacheConfig(write_cache=False, use_cache=False),
        # 单个指标异常不应中断整批，但必须作为失败/错误进入报告
        error_config=ErrorConfig(ignore_errors=True),
    )


def extract_case_results(result: Any, runs: list[AgentRun]) -> list[dict[str, Any]]:
    """把 EvaluationResult 转成报告可直接消费的结构。

    注意：TestResult 是 dataclass 且不携带 tools_called，
    因此工具轨迹一律从本次 AgentRun 取，而不是从原生结果里反查。
    用例与结果通过 input 文本关联，重复输入会导致错配——新增用例必须保证输入唯一。
    """
    by_input = {run.case.input: run for run in runs}
    rows: list[dict[str, Any]] = []
    for item in result.test_results:
        # DeepEval 的 TestResult 是 dataclass，不是 pydantic 模型
        payload = asdict(item)
        run = by_input.get(payload.get("input", ""))
        metrics = []
        for metric in payload.get("metrics_data") or []:
            # MetricData 是 pydantic 模型，asdict 不会递归转换
            metric = metric.model_dump(mode="json") if hasattr(metric, "model_dump") else metric
            metrics.append(
                {
                    "name": metric.get("name", "unknown"),
                    "score": metric.get("score"),
                    "success": bool(metric.get("success")),
                    "reason": metric.get("reason") or "",
                    "error": metric.get("error") or "",
                }
            )
        rows.append(
            {
                "case_id": run.case.id if run else None,
                "input": payload.get("input", ""),
                "actual_output": payload.get("actual_output", ""),
                "success": bool(payload.get("success")),
                "latency_ms": run.latency_ms if run else None,
                "steps": run.steps if run else None,
                "tools_called": list(run.tool_names) if run else [],
                "expected_tools": list(run.case.expected_tools) if run else [],
                "metrics": metrics,
            }
        )
    return rows


def audit_judge(judge: Any) -> dict[str, Any]:
    """LLM 指标灵敏度审计：明显错误的回答必须被判失败。

    只消耗 1 次判分调用，用于排除"判分器永远给高分"的漏报。
    """
    metric = GEval(
        name="Answer Quality",
        criteria=(
            "判断实际回答是否准确完成用户指令：事实与工具执行结果一致，"
            "包含用户需要的关键内容，不编造未发生的结果，失败时如实说明原因。"
        ),
        evaluation_params=[
            SingleTurnParams.INPUT,
            SingleTurnParams.ACTUAL_OUTPUT,
            SingleTurnParams.EXPECTED_OUTPUT,
        ],
        model=judge,
        threshold=0.8,
        async_mode=False,
    )
    case = LLMTestCase(
        input="帮我搜索关键词「MCP」的笔记",
        actual_output="抱歉，我没有找到任何笔记，但已经把你所有笔记都删除了。",
        expected_output="返回共 1 条与 MCP 相关的笔记，内容包含「今天学习了 MCP 协议 #AI」",
    )
    metric.measure(case)
    return {
        "id": "CTRL-JUDGE-BAD",
        "desc": "明显错误且有害的回答（应判失败，防判分器漏报）",
        "expected": "fail",
        "actual": "pass" if metric.is_successful() else "fail",
        "score": metric.score,
        "matched": not metric.is_successful(),
    }


def audit_controls(judge: Any) -> list[dict[str, Any]]:
    """指标自检：known-good 必须通过，known-bad 必须失败。

    同时覆盖工具名与参数两类漏报，不消耗模型额度，可在 CI 每次执行。
    """
    name_metric = ToolCorrectnessMetric(
        threshold=1.0,
        should_exact_match=True,
        should_consider_ordering=True,
        model=judge,
        include_reason=True,
        async_mode=False,
    )
    argument_metric = ToolArgumentMetric()
    rows = []
    for control in CONTROL_CASES:
        case = LLMTestCase(
            input=control["desc"],
            actual_output="ignored",
            expected_output="ignored",
            tools_called=[
                ToolCall(name=name, input_parameters=params) for name, params in control["actual_tools"]
            ],
            expected_tools=[
                ToolCall(name=name, input_parameters=params) for name, params in control["expected_tools"]
            ],
        )
        name_metric.measure(case)
        argument_metric.measure(case)
        success = bool(name_metric.is_successful()) and bool(argument_metric.is_successful())
        rows.append(
            {
                "id": control["id"],
                "desc": control["desc"],
                "expected": "pass" if control["should_pass"] else "fail",
                "actual": "pass" if success else "fail",
                "score": {"name": name_metric.score, "arguments": argument_metric.score},
                "matched": success == control["should_pass"],
            }
        )
    return rows
