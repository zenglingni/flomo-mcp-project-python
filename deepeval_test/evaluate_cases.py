"""调用 DeepEval 执行指标，并把原生结果抽成报告可消费的结构。

在评测链路中的位置
------------------
    runner.AgentRun ──to_test_case()──> LLMTestCase
                                          ↓
                         build_metrics() 选出本次要跑的指标
                                          ↓
                         evaluate() 生成 EvaluationResult
                                          ↓
                         extract_case_results() → report.build_report()

本模块同时提供两类"指标自检"（`audit_controls` / `audit_judge`），
用于回答"指标本身有没有漏报"，与"被评测的 Agent 表现如何"是两个独立问题。

指标选择依据（DeepEval 4.3.7 实测）
----------------------------------
- ToolCorrectnessMetric：``should_exact_match=True`` 时只比较**工具名**，
  参数被改错仍会判通过（见 CONTROL_CASES 中的 CTRL-BAD-PARAM 对照），
  因此必须由自定义的 ``ToolArgumentMetric`` 兜底；
- LatencyBudgetMetric：内置 ``ResponseLatencyMetric`` 只接受会话/音频用例，
  单轮 LLMTestCase 无法使用，故按 BaseMetric 约定自行实现；
- GEval：``GoalAccuracy`` / ``TaskCompletion`` 属于会话型指标，不接受单轮测试用例；
  同时 GEval 不依赖 embeddings，DeepSeek 无需额外提供向量接口。

设计边界
--------
- offline 模式只装配确定性指标（工具名、工具参数、延迟），不产生任何"模型质量"结论；
- real 模式追加 GEval 语义指标，其结果由 DeepSeek 判分，属于模型质量结论；
- 单个指标异常不中断整批（``ignore_errors=True``），但异常会作为 error 进入报告并判失败，
  避免"报错即跳过"掩盖问题。
"""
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

from deepeval_test.cases import CONTROL_CASES
from deepeval_test.runner import AgentRun

# 端到端延迟预算（秒）。注意：这是指标实际读取的预算值；
# EvalCase.latency_budget_seconds 目前只作为用例元信息，未被此处读取。
LATENCY_BUDGET_SECONDS = 8.0


class LatencyBudgetMetric(BaseMetric):
    """自定义确定性指标：端到端耗时是否在预算内。

    DeepEval 内置的 ResponseLatencyMetric 只接受会话/音频用例，
    这里按 BaseMetric 约定实现单轮版本，指标名与阈值都会进入原生结果文件。

    实现约定：BaseMetric 的子类需要自行设置 ``threshold`` / ``include_reason`` /
    ``async_mode`` / ``strict_mode`` / ``verbose_mode``，并在 ``measure`` 中
    写入 ``score``、``reason``、``success``，否则 ``is_successful()`` 不可用。

    :param max_latency_seconds: 预算（秒）；超预算记 0 分，否则记 1 分
    """

    def __init__(self, max_latency_seconds: float = LATENCY_BUDGET_SECONDS):
        # 阈值 1.0 表示"必须满分"：延迟只有达标/不达标两态，没有部分得分
        self.threshold = 1.0
        self.max_latency_seconds = max_latency_seconds
        self.include_reason = True
        self.async_mode = False
        # strict_mode 关闭：本指标不做"分数归零"的额外惩罚，0/1 已足够
        self.strict_mode = False
        self.verbose_mode = False
        super().__init__()

    @property
    def __name__(self) -> str:
        """指标名，会原样写进 DeepEval 原生结果与报告指标表。

        :return: 固定字符串 ``Latency Budget``（报告里的 DETERMINISTIC_METRICS 依赖该字面量）
        """
        return "Latency Budget"

    def measure(self, test_case: LLMTestCase, *args, **kwargs) -> float:
        """按 ``completion_time``（秒）判定是否超预算。

        :param test_case: 单轮用例；只读取 ``completion_time``
        :return: 1.0（达标）或 0.0（超预算）
        """
        # completion_time 为 None 时按 0 处理：缺失耗时不应被误判成超时失败
        elapsed = float(test_case.completion_time or 0.0)
        self.score = 1.0 if elapsed <= self.max_latency_seconds else 0.0
        self.reason = (
            f"端到端耗时 {elapsed * 1000:.0f} ms，预算 {self.max_latency_seconds * 1000:.0f} ms"
        )
        self.success = self.score >= self.threshold
        return self.score

    async def a_measure(self, test_case: LLMTestCase, *args, **kwargs) -> float:
        """异步入口：当前配置下 ``run_async=False``，这里直接复用同步实现。

        :return: 与 ``measure`` 相同的 0/1 分
        """
        return self.measure(test_case)


class ToolArgumentMetric(BaseMetric):
    """参数级工具断言。

    实测发现 DeepEval 4.3.7 的 ToolCorrectnessMetric 在 exact 模式下只比较工具名，
    参数被改错仍会判通过（见 CTRL-BAD-PARAM 对照）。这里补一层参数级校验，
    否则"工具对了但参数错"会被漏报。

    判定口径：
    - 把「工具名 + 排序后的参数 JSON」拼成签名列表，逐项比较**顺序也参与判定**；
    - 期望为空、实际也为空时两者相等，因此 DE-08（不应调用工具）同样适用。

    注意：本指标不读取轨迹里的 ``ok`` 字段，不关心工具执行成功与否；
    异常用例（如 DE-06 权限不足、DE-09 读取不存在）要求的是"按预期发起调用"，
    至于是否如实说明失败，由 GEval（real 模式）或人工复核负责。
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
        """指标名，报告里据此区分确定性指标与 LLM 指标。

        :return: 固定字符串 ``Tool Argument Exactness``
        """
        return "Tool Argument Exactness"

    @staticmethod
    def _signature(tools) -> list[tuple[str, str]]:
        """把工具调用列表压成可比较的签名。

        :param tools: ToolCall 列表，允许为 None
        :return: ``[(工具名, 参数 JSON), ...]``；参数用 ``sort_keys=True`` 规范化，
            避免键序不同造成"参数其实一样却判失败"
        """
        return [
            (tool.name, json.dumps(tool.input_parameters or {}, ensure_ascii=False, sort_keys=True))
            for tool in (tools or [])
        ]

    def measure(self, test_case: LLMTestCase, *args, **kwargs) -> float:
        """逐项比较期望签名与实际签名。

        :param test_case: 单轮用例；读取 ``expected_tools`` 与 ``tools_called``
        :return: 1.0（完全一致）或 0.0（数量/顺序/工具名/参数任一不同）
        """
        expected = self._signature(test_case.expected_tools)
        actual = self._signature(test_case.tools_called)
        # 列表相等即要求数量、顺序、每个工具的参数都一致
        self.score = 1.0 if expected == actual else 0.0
        self.reason = "工具参数与期望完全一致" if self.score else f"期望 {expected}，实际 {actual}"
        self.success = self.score >= self.threshold
        return self.score

    async def a_measure(self, test_case: LLMTestCase, *args, **kwargs) -> float:
        """异步入口：直接复用同步实现（评测以串行方式执行）。

        :return: 与 ``measure`` 相同的 0/1 分
        """
        return self.measure(test_case)


def build_metrics(judge: Any, mode: str) -> list[BaseMetric]:
    """确定性指标始终执行；LLM 指标仅在 real 模式追加。

    :param judge: 判分模型（offline 时是 OfflineJudge；确定性指标不会真正调用它）
    :param mode: ``offline`` 或 ``real``；只有 ``real`` 会追加 GEval
    :return: 指标列表，顺序即报告中的执行顺序（工具 → 延迟 → 参数 → 语义）
    """
    metrics: list[BaseMetric] = [
        # should_exact_match=True：工具序列必须与期望完全一致（不多调、不少调、不乱序）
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
        # 阈值 0.8：允许措辞差异，但关键事实缺失/编造必须掉到 0.8 以下。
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

    :param runs: 本轮全部用例的执行记录；顺序会原样传给 DeepEval
    :param judge: 判分模型（见 ``build_metrics``）
    :param mode: ``offline`` / ``real``，决定是否追加 LLM 指标
    :return: DeepEval 原生 ``EvaluationResult``（含 test_results 与指标明细）
    :raises Exception: 传入空列表等 DeepEval 层参数错误会直接抛出，
        当前 CLI 总会传入至少一条用例
    """
    test_cases: list[LLMTestCase] = [run.to_test_case() for run in runs]
    return evaluate(
        test_cases=test_cases,
        metrics=build_metrics(judge, mode),
        # 关闭进度条与结果打印：CLI 自己汇总输出，避免与 run_agent 日志交错
        display_config=DisplayConfig(
            show_indicator=False,
            print_results=False,
            truncate_passing_cases=False,
            inspect_after_run=False,
        ),
        async_config=AsyncConfig(run_async=False),
        # 缓存会让"同一输入"直接沿用上次分数，跨代码版本比对时失去意义
        cache_config=CacheConfig(write_cache=False, use_cache=False),
        # 单个指标异常不应中断整批，但必须作为失败/错误进入报告
        error_config=ErrorConfig(ignore_errors=True),
    )


def extract_case_results(result: Any, runs: list[AgentRun]) -> list[dict[str, Any]]:
    """把 EvaluationResult 转成报告可直接消费的结构。

    注意：TestResult 是 dataclass 且不携带 tools_called，
    因此工具轨迹一律从本次 AgentRun 取，而不是从原生结果里反查。
    用例与结果通过 input 文本关联，重复输入会导致错配——新增用例必须保证输入唯一。

    :param result: ``evaluate_runs`` 返回的原生结果
    :param runs: 与本次评测对应的执行记录（用于补 case_id / 延迟 / 步数 / 工具轨迹）
    :return: 每行含 ``case_id`` / ``input`` / ``actual_output`` / ``success`` /
        ``latency_ms`` / ``steps`` / ``tools_called`` / ``expected_tools`` / ``metrics``
    """
    by_input = {run.case.input: run for run in runs}
    rows: list[dict[str, Any]] = []
    for item in result.test_results:
        # DeepEval 的 TestResult 是 dataclass，不是 pydantic 模型
        payload = asdict(item)
        # 关联不到 run 时（理论上不该发生）保留 None，让报告里能看出数据缺口
        run = by_input.get(payload.get("input", ""))
        metrics = []
        for metric in payload.get("metrics_data") or []:
            # MetricData 是 pydantic 模型，asdict 不会递归转换
            metric = metric.model_dump(mode="json") if hasattr(metric, "model_dump") else metric
            metrics.append(
                {
                    "name": metric.get("name", "unknown"),
                    # score 可能为 None（判分异常时），报告侧需保留 None 而不是补 0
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

    :param judge: 真实判分模型（offline 占位模型调用会抛 JudgeUnavailableError，
        因此本函数只在 CLI 的 real 分支被调用）
    :return: 单条审计记录，字段与 ``audit_controls`` 的行保持同构，便于直接并入 controls
    :raises JudgeUnavailableError: judge 为 OfflineJudge 时
    :raises RuntimeError: Judge 调用连续失败时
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
    # 样本固定为"答非所问且造成破坏"的回答：人工判断为明显错误，判分器必须给失败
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
        # matched=True 表示"判分器确实把它判失败了"，即指标可信
        "matched": not metric.is_successful(),
    }


def audit_controls(judge: Any) -> list[dict[str, Any]]:
    """指标自检：known-good 必须通过，known-bad 必须失败。

    同时覆盖工具名与参数两类漏报，不消耗模型额度，可在 CI 每次执行。

    :param judge: 判分模型；ToolCorrectness 在 exact 模式下不实际调用模型，
        因此传入 OfflineJudge 也不会报错
    :return: 每个对照样本一行，含 ``id`` / ``desc`` / ``expected`` / ``actual`` /
        ``score``（工具名与参数两个分项）/ ``matched``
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
        # 对照样本只关心工具轨迹：文本字段填占位值，不参与这两个指标的计算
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
        # 两个指标都通过才算这条对照"实际通过"：
        # CTRL-BAD-PARAM 正是靠这里区分出"工具对、参数错"的漏报
        success = bool(name_metric.is_successful()) and bool(argument_metric.is_successful())
        rows.append(
            {
                "id": control["id"],
                "desc": control["desc"],
                "expected": "pass" if control["should_pass"] else "fail",
                "actual": "pass" if success else "fail",
                "score": {"name": name_metric.score, "arguments": argument_metric.score},
                # matched=True 表示实际判定与预期一致（指标可信）
                "matched": success == control["should_pass"],
            }
        )
    return rows
