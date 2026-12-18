"""执行 Agent 用例并转换为 DeepEval 的 LLMTestCase。

在评测链路中的位置
------------------
本模块是链路中最"重"的一环，负责把一条 ``EvalCase`` 变成一次真实运行：

    cases.EvalCase
      → reset_state()                 恢复 Mock 库快照，消除用例间污染
      → ReplayLLM 接管 llm_client     固定"模型决策"这一层
      → agent_client.run_agent(...)   真实 MCP 子进程 + stdio 握手 + 工具执行
      → AgentRun.to_test_case()       产出 LLMTestCase 交给 evaluate_cases

Agent 决策层使用确定性回放 LLM，MCP 子进程与工具执行是真实链路，
因此同一份用例重复执行应得到完全一致的回答与工具轨迹（可复现性的基础）。

设计边界
--------
- 为什么用回放 LLM：Agent 链路里唯一不稳定的是外部模型（额度、网络、采样）。
  把这一层换成规则化回放后，协议、工具、服务端、编排四层仍然真实执行，
  失败就一定是链路问题而不是"今天模型心情不好"。
- 为什么冻结 Mock 库快照：见 ``INITIAL_DATABASE`` 的注释。
- 本模块只做执行与数据整形，不做判分；阈值、指标、门禁全部在后续模块。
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

from deepeval_test.cases import EvalCase
from evals.promptfoo.providers.replay_llm import ReplayLLM
from src import agent_client
from src.flomo import FlomoClient

INITIAL_DATABASE = deepcopy(FlomoClient._mock_database)
"""导入时冻结一份初始数据。

FlomoClient 的 Mock 库是类级共享的，删除类用例会真实移除数据；
每个用例前用这份快照原地恢复，保证「DE-01 搜索」不会因为
「DE-07 删除 ID 2」而结果变化，这是可复现性的前提。

注意：快照在 **import 时** 生成。若同进程内先跑过其它会改库的测试，
本模块导入看到的就不是出厂数据。因此单测/CI 应保证导入顺序，
或在导入前确认 Mock 库未被改动（当前 9 条单测不修改库，符合该前提）。
"""


@dataclass
class AgentRun:
    """一次 Agent 执行的完整记录（输入侧证据 + 判分所需的测试用例字段）。

    :param case: 本次运行的用例（提供期望输出与期望工具）
    :param answer: Agent 的最终回答；`run_agent` 返回空值时被替换为
        ``[NO_FINAL_ANSWER]`` 占位符，保证 LLMTestCase.actual_output 非空便于判分
    :param tool_trace: 工具调用轨迹，元素形如
        ``{"step", "tool", "arguments"(JSON 字符串), "ok", "result"}``，
        由 ``agent_client.run_agent`` 按执行顺序追加
    :param latency_ms: 端到端耗时（毫秒），含 MCP 子进程冷启动
    :param steps: 观测到的最大 step 编号；轨迹为空时为 0
    :param stdout: run_agent 打印的全部日志（重定向收集），失败时作为定位证据
    """

    case: EvalCase
    answer: str
    tool_trace: list[dict[str, Any]] = field(default_factory=list)
    latency_ms: int = 0
    steps: int = 0
    stdout: str = ""

    @property
    def tool_names(self) -> list[str]:
        """按调用顺序返回工具名列表（只取名字，忽略参数）。

        :return: 例如 ``["search_note", "write_note"]``；未调用工具时为空列表
        """
        return [item["tool"] for item in self.tool_trace]

    def to_test_case(self) -> LLMTestCase:
        """把运行记录转换成 DeepEval 的单轮测试用例。

        :return: 填好 input / actual_output / expected_output / 工具轨迹的 LLMTestCase
        """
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
            # （LatencyBudgetMetric 也按秒读取，单位写错会让预算判定整体失真）
            completion_time=self.latency_ms / 1000,
            metadata={
                "case_id": self.case.id,
                "category": self.case.category,
                "steps": self.steps,
            },
        )


def _to_tool_call(item: dict[str, Any]) -> ToolCall:
    """把轨迹里的一条记录转成 DeepEval 的 ToolCall。

    :param item: 轨迹字典；``arguments`` 是 OpenAI 风格的工具参数 JSON 字符串
    :return: ToolCall 实例
    :raises KeyError: 轨迹缺少 ``tool`` 字段（说明 run_agent 的 trace 结构变了，
        属于上游契约破坏，应尽早暴露而不是静默跳过）

    边界：``arguments`` 为空或不是合法 JSON 时不抛异常，
    而是把原文塞进 ``{"_raw": ...}``，让参数不一致体现为"判失败"而不是"评测崩溃"。
    """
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

    :param case: 用例；读取其 ``input`` 文本做解析
    :param tool_name: 期望工具名（``search_note`` / ``read_note`` / ``delete_note`` / ``write_note``）
    :return: 形如 ``{"keyword": ...}`` / ``{"id": int}`` / ``{"content": ...}`` 的参数字典；
        无法解析时返回 ``{}``
    """
    text = case.input
    if tool_name == "search_note":
        # 取首个「」内的文本作为关键词；没有引号则不约束参数
        keyword = text.split("「", 1)[-1].split("」", 1)[0] if "「" in text else ""
        return {"keyword": keyword} if keyword else {}
    if tool_name == "read_note" or tool_name == "delete_note":
        # 拼接所有数字字符再转 int：本数据集的 ID 均为单个数字，暂不处理多段数字
        digits = "".join(ch for ch in text if ch.isdigit())
        return {"id": int(digits)} if digits else {}
    if tool_name == "write_note":
        # 多步用例里写入内容在第二个「」中
        # （split 后取最后一段，因此单步写入用例同样成立）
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

    :param case: 待执行用例；其 ``max_steps`` 会作为 ReAct 循环上限传入
    :return: AgentRun（回答、工具轨迹、耗时、步数、被重定向的 stdout）
    :raises Exception: ``run_agent`` 未被捕获的任何异常都会向上抛出（finally 仍会还原
        ``llm_client``），因为"评测自己也崩了"必须显式失败而不是记成一条低分用例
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
        # （asyncio.run 每次新建事件循环，因此用例之间不会共享连接状态）
        with redirect_stdout(buffer):
            answer = asyncio.run(agent_client.run_agent(case.input, max_steps=case.max_steps, trace=trace))
        # 耗时覆盖子进程启动 + 握手 + 工具执行 + 收尾，天然包含冷启动开销
        latency_ms = int((time.perf_counter() - started) * 1000)
    finally:
        # 即使 run_agent 抛异常也要还原全局客户端，否则后续用例会继续用回放 LLM
        agent_client.llm_client = original_llm

    return AgentRun(
        case=case,
        # 兜底占位：run_agent 在 LLM 故障或跑满步数时返回 None，空字符串会让
        # GEval 无法区分"回答为空"与"没有回答"，这里显式标注
        answer=answer if answer else "[NO_FINAL_ANSWER]",
        tool_trace=trace,
        latency_ms=latency_ms,
        # 取轨迹里的最大 step 编号；没有任何工具调用时 steps=0
        steps=max((item.get("step", 0) for item in trace), default=0),
        stdout=buffer.getvalue(),
    )
