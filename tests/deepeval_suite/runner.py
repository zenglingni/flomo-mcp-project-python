"""执行 Agent 用例并转换为 DeepEval 的 LLMTestCase。

Agent 决策层使用确定性回放 LLM，MCP 子进程与工具执行是真实链路，
因此同一份用例重复执行应得到完全一致的回答与工具轨迹（可复现性的基础）。
"""
from __future__ import annotations

import asyncio
import io
import json
import time
from contextlib import redirect_stdout
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from deepeval.test_case import LLMTestCase, ToolCall

from evals.promptfoo.providers.replay_llm import ReplayLLM
from src import agent_client
from src.flomo import FlomoClient
from tests.deepeval_suite.cases import EvalCase

INITIAL_DATABASE = deepcopy(FlomoClient._mock_database)
"""导入时冻结一份初始数据。

FlomoClient 的 Mock 库是类级共享的，删除类用例会真实移除数据；
每个用例前用这份快照原地恢复，保证「DE-01 搜索」不会因为
「DE-07 删除 ID 2」而结果变化，这是可复现性的前提。
"""


@dataclass
class AgentRun:
    case: EvalCase
    answer: str
    tool_trace: list[dict[str, Any]] = field(default_factory=list)
    latency_ms: int = 0
    steps: int = 0
    stdout: str = ""

    @property
    def tool_names(self) -> list[str]:
        return [item["tool"] for item in self.tool_trace]

    def to_test_case(self) -> LLMTestCase:
        return LLMTestCase(
            input=self.case.input,
            actual_output=self.answer,
            expected_output=self.case.expected_output,
            tools_called=[_to_tool_call(item) for item in self.tool_trace],
            # 期望工具从用例声明生成，参数由输入文本解析；
            # 参数不一致会被 ToolArgumentExactness 单独判定，避免只看工具名。
            expected_tools=[
                ToolCall(name=name, input_parameters=_expected_params(self.case, name))
                for name in self.case.expected_tools
            ],
            # DeepEval 约定 completion_time 单位为秒，不是毫秒
            completion_time=self.latency_ms / 1000,
            metadata={
                "case_id": self.case.id,
                "category": self.case.category,
                "steps": self.steps,
            },
        )


def _to_tool_call(item: dict[str, Any]) -> ToolCall:
    try:
        arguments = json.loads(item.get("arguments") or "{}")
    except json.JSONDecodeError:
        arguments = {"_raw": item.get("arguments")}
    return ToolCall(name=item["tool"], input_parameters=arguments)


def _expected_params(case: EvalCase, tool_name: str) -> dict[str, Any]:
    """把用例输入里的参数值映射成期望参数，供参数级工具校验。

    这里只覆盖本数据集实际用到的四类参数，未命中时返回空字典（只校验工具名）。
    局限：解析依赖「」引号与数字，属于测试侧的确定性约定；
    新增用例若换用其他措辞，必须同步更新这里，否则会得到"参数期望为空"的宽松判定。
    """
    text = case.input
    if tool_name == "search_note":
        keyword = text.split("「", 1)[-1].split("」", 1)[0] if "「" in text else ""
        return {"keyword": keyword} if keyword else {}
    if tool_name == "read_note" or tool_name == "delete_note":
        digits = "".join(ch for ch in text if ch.isdigit())
        return {"id": int(digits)} if digits else {}
    if tool_name == "write_note":
        # 多步用例里写入内容在第二个「」中
        parts = text.split("「")
        return {"content": parts[-1].split("」", 1)[0]} if len(parts) > 1 else {}
    return {}


def reset_state() -> None:
    """每个用例前恢复 Mock 库，避免删除类用例污染后续用例。

    用切片赋值 ``[:]`` 原地替换而不是重新绑定属性，
    这样即使其它模块已经持有 ``_mock_database`` 的引用也能看到恢复结果。
    """
    FlomoClient._mock_database[:] = deepcopy(INITIAL_DATABASE)


def run_case(case: EvalCase) -> AgentRun:
    """真实执行一条用例：真实 MCP 子进程 + 真实工具调用，仅把 LLM 决策换成回放。

    为什么不直接在 pytest 里调用工具：端到端链路（stdio 握手、工具 schema、
    结果反哺）才是被测对象，绕过它得到的分数不能代表 Agent 行为。
    """
    reset_state()
    # llm_client 是模块级单例，用例结束必须还原，避免影响同进程其它测试
    original_llm = agent_client.llm_client
    agent_client.llm_client = ReplayLLM()
    trace: list[dict[str, Any]] = []
    try:
        buffer = io.StringIO()
        started = time.perf_counter()
        # run_agent 会打印全过程日志；评测时收进 buffer，失败时可作为证据
        with redirect_stdout(buffer):
            answer = asyncio.run(agent_client.run_agent(case.input, max_steps=case.max_steps, trace=trace))
        latency_ms = int((time.perf_counter() - started) * 1000)
    finally:
        agent_client.llm_client = original_llm

    return AgentRun(
        case=case,
        answer=answer if answer else "[NO_FINAL_ANSWER]",
        tool_trace=trace,
        latency_ms=latency_ms,
        steps=max((item.get("step", 0) for item in trace), default=0),
        stdout=buffer.getvalue(),
    )
