"""EvalScope 自定义 benchmark 适配器：MCP Agent × flomo 端到端行为评测。

与 EvalScope 内置 benchmark 的区别：
    内置 benchmark 的 run_inference 走 model.generate（单轮问答）。本项目的被测对象是一个
    ReAct Agent，一次"预测"包含多轮工具调用，因此这里覆写 run_inference，直接驱动
    src.agent_client.run_agent，把工具轨迹与最终回答一起收进 ModelOutput。

评分不依赖 metric_list 里的内置指标：
    calculate_metrics 完全由 scoring.py 的确定性规则产出（工具序列 / 参数 / 断言 / 错误策略
    / 延迟预算 / 最终回答），避免用另一个模型给 Agent 打分带来的口径漂移。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from evalscope.api.benchmark import BenchmarkMeta, DefaultDataAdapter
from evalscope.api.dataset import DatasetDict, Sample
from evalscope.api.evaluator import TaskState
from evalscope.api.metric import SampleScore, Score
from evalscope.api.model import Model, ModelOutput
from evalscope.api.registry import register_benchmark
from evalscope.metrics.semantics.catalog import BENCHMARK_METRIC_OVERRIDES
from evalscope.metrics.semantics.entry import MetricEntry
from evalscope.utils.logger import get_logger

from evals.evalscope.agent_runner import run_case
from evals.evalscope.scoring import METRIC_NAMES, budget_scale, explain, scale_budget, score_run

logger = get_logger()

BENCHMARK_NAME = "mcp_agent_flomo"
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATASET_PATH = Path(__file__).resolve().parent / "dataset" / "mcp_agent_flomo.jsonl"

DISPLAY_NAMES = {
    "task_pass": "Task Pass Rate",
    "tool_sequence_match": "Tool Sequence Match",
    "param_match": "Tool Parameter Match",
    "answer_match": "Answer Assertion Match",
    "tool_error_policy": "Tool Error Policy",
    "latency_within_budget": "Latency Within Budget",
    "final_answer_present": "Final Answer Present",
    "concurrency_consistent": "Concurrency Consistency",
}

# 自定义指标名在 EvalScope 的语义目录里未声明，默认会退化为 diagnostic（无方向、不可作主指标）。
# 这里按官方扩展点 BENCHMARK_METRIC_OVERRIDES 声明为"越高越好的比率"，使报告能正确渲染、
# 也让 task_pass 具备成为主指标的资格。
for _metric in METRIC_NAMES:
    BENCHMARK_METRIC_OVERRIDES.setdefault(
        (BENCHMARK_NAME, _metric),
        MetricEntry(baseline="quality.accuracy.ratio", metric_name=DISPLAY_NAMES[_metric]),
    )


@register_benchmark(
    BenchmarkMeta(
        name=BENCHMARK_NAME,
        pretty_name="MCP Agent × flomo 端到端行为评测",
        dataset_id=str(DATASET_PATH),
        subset_list=["default"],
        metric_list=list(METRIC_NAMES),
        primary_metric="task_pass",
        # 样本 input 已经是完整的用户指令，不需要额外提示词模板；
        # 声明为 {question} 占位符是让 EvalScope 的默认后处理链路原样透传。
        prompt_template="{question}",
        few_shot_num=0,
        tags=["agent", "mcp", "e2e", "regression"],
        description=(
            "驱动真实 MCP Server 子进程执行 ReAct 闭环，对工具序列、调用参数、最终回答断言、"
            "错误处理策略与延迟预算做确定性判定。模型决策层使用确定性回放 LLM，"
            "衡量的是编排与工具契约正确性，不代表真实大模型的语义能力。"
        ),
    )
)
class McpAgentAdapter(DefaultDataAdapter):
    """把一个 Sample 跑成一次完整 Agent 会话，并输出规则化分数。"""

    def load_dataset(self) -> DatasetDict:
        """从本地 JSONL 读取数据集。

        必须显式走 LocalDataLoader：默认的 load() 在本地路径下仍会构造远程 loader，
        对自定义数据集既慢又依赖网络行为。
        """
        self.test_dataset, self.fewshot_dataset = self.load_from_disk(use_local_loader=True)
        self._post_process_samples()
        return self.test_dataset

    def record_to_sample(self, record: Dict[str, Any]) -> Sample:
        """把一行 JSONL 记录映射成 EvalScope 的 Sample。

        除 input/target 外，其余字段全部放进 metadata：
        它们是评分依据，由 calculate_metrics 读取，而不是喂给模型。
        预算在这里就完成缩放，使 detail / 报告展示的都是"本次实际生效"的阈值。
        """
        # 每条样本都读一次环境变量：倍率允许在长跑中被外部修改，且开销可忽略
        budget_ms = scale_budget(int(record.get("latency_budget_ms") or 8000), budget_scale())
        return Sample(
            input=str(record["query"]),
            # target 仅用于报告展示该用例的判定意图，不参与文本相似度计算
            target=str(record.get("note") or ""),
            id=int(record["id"]),
            metadata={
                "case_id": record.get("case_id"),
                "category": record.get("category"),
                "priority": record.get("priority"),
                "query": record.get("query"),
                "expected_tools": record.get("expected_tools") or [],
                "expected_params": record.get("expected_params") or {},
                "expected_answer_any": record.get("expected_answer_any") or [],
                "must_not_contain": record.get("must_not_contain") or [],
                "expect_tool_error": bool(record.get("expect_tool_error")),
                "expect_no_answer": bool(record.get("expect_no_answer")),
                "allowed_tools": record.get("allowed_tools"),
                "concurrent_times": int(record.get("concurrent_times") or 1),
                "max_steps": int(record.get("max_steps") or 5),
                "latency_budget_ms": budget_ms,
            },
        )

    def run_inference(self, model: Model, sample: Sample, output_dir: str, **kwargs) -> TaskState:
        """执行一次真实 Agent 会话，产出带轨迹的 ModelOutput。

        注意：这里不使用传入的 model（EvalScope 侧的 DummyCustomModel），
        真正的"模型"是 Agent 内部的决策层，由评测配置决定是回放还是真实 LLM。
        """
        query = str(sample.metadata.get("query") or sample.input)
        max_steps = int(sample.metadata.get("max_steps") or 5)
        run = run_case(
            query,
            max_steps=max_steps,
            allowed_tools=sample.metadata.get("allowed_tools"),
            concurrent_times=int(sample.metadata.get("concurrent_times") or 1),
        )

        case_id = str(sample.metadata.get("case_id") or f"sample-{sample.id}")
        self._dump_agent_log(case_id, run.get("stdout", ""))

        output = ModelOutput.from_content(model=model.name, content=run["answer"])
        # run 明细挂在 ModelOutput.metadata 上，calculate_metrics 由此取证据；
        # 这样不必依赖适配器实例状态，重复样本 / 并发执行都不会串数据。
        output.metadata = {
            "case_id": case_id,
            "run": {
                "answer": run["answer"],
                "trace": run["trace"],
                "tools": run["tools"],
                "latency_ms": run["latency_ms"],
                "steps": run["steps"],
                "parallel": run.get("parallel"),
            },
        }
        return TaskState(
            model=model.name,
            sample=sample,
            messages=[],
            output=output,
            completed=True,
        )

    def _dump_agent_log(self, case_id: str, stdout: str) -> None:
        """把 Agent 的完整执行日志落到 work_dir/logs/agent 下，作为失败时的原始证据。"""
        if self._task_config is None:
            return
        log_dir = Path(self._task_config.work_dir) / "logs" / "agent"
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / f"{case_id}.log").write_text(stdout, encoding="utf-8")

    def calculate_metrics(self, task_state: TaskState) -> SampleScore:
        """按 scoring.py 的规则计算各项指标（并发用例额外产出 concurrency_consistent）。"""
        case = dict(task_state.metadata or {})
        run = dict((task_state.output.metadata or {}).get("run") or {})
        scored = score_run(case, run)

        score = Score(
            value=dict(scored["metrics"]),
            main_score_name="task_pass",
            prediction=task_state.output.completion,
            explanation=explain(case, scored),
            metadata={
                **scored["detail"],
                "case_id": case.get("case_id"),
                "category": case.get("category"),
                "priority": case.get("priority"),
            },
        )
        return SampleScore(
            score=score,
            sample_id=task_state.sample_id,
            group_id=task_state.group_id,
            generation_index=0,
            sample_metadata=case,
        )

    def batch_calculate_metrics(
        self, task_states: List[TaskState], sample_scores: List[SampleScore]
    ) -> List[SampleScore]:
        """禁用批量化：本 benchmark 的评分完全在 calculate_metrics 内完成。"""
        return sample_scores
