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
            expected_tools=[
                ToolCall(name=name, input_parameters=_expected_params(self.case, name))
                for name in self.case.expected_tools
            ],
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
    """每个用例前恢复 Mock 库，避免删除类用例污染后续用例。"""
    FlomoClient._mock_database[:] = deepcopy(INITIAL_DATABASE)


def run_case(case: EvalCase) -> AgentRun:
    reset_state()
    original_llm = agent_client.llm_client
    agent_client.llm_client = ReplayLLM()
    trace: list[dict[str, Any]] = []
    try:
        buffer = io.StringIO()
        started = time.perf_counter()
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
