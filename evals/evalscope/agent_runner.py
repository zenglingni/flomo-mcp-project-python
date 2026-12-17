"""EvalScope 评测的单用例运行时：真实执行 MCP Agent 一次并回收可判定证据。

为什么不在适配器里直接调用工具：
    EvalScope 的适配器只负责"把一条样本跑成一次预测"，而本项目真正被测的对象是
    「LLM 决策 → MCP stdio 握手 → 工具调用 → 结果反哺 → 最终作答」这条完整链路。
    因此这里复用 src.agent_client.run_agent，只把"模型决策"这一层替换为确定性回放 LLM，
    其余四层（协议、工具、服务端、编排）全部真实执行，保证结论可复现、可归因。

诚实边界：
    回放模式下衡量的是 Agent 编排正确性与工具契约，不是真实大模型的语义理解能力。
    需要评估真实模型时，把这里的 ReplayLLM 换成 agent_client.llm_client 即可，
    用例与断言无需改动。
"""

from __future__ import annotations

import asyncio
import io
import json
import time
from contextlib import redirect_stdout
from copy import deepcopy
from typing import Any

from evals.promptfoo.providers.replay_llm import ReplayLLM
from src import agent_client
from src.flomo import FlomoClient

INITIAL_DATABASE = deepcopy(FlomoClient._mock_database)
"""导入时冻结一份 Mock 库快照。

FlomoClient 的 Mock 库是类级共享的，删除类用例会真实移除数据。
每条用例执行前用这份快照原地恢复，避免「E2E-05 删除 ID 2」污染后续「按 ID 读取」的判定，
这是同一批次内结果可复现的前提。
"""


def reset_state() -> None:
    """把 Mock 库恢复到初始快照，保证用例之间彼此独立。"""
    FlomoClient._mock_database[:] = deepcopy(INITIAL_DATABASE)


async def _gather_runs(
    query: str,
    max_steps: int,
    allowed_tools: set[str] | None,
    concurrent_times: int,
    failures: list[list[str]],
) -> tuple[list[str | None], list[list[dict[str, Any]]]]:
    """在同一个事件循环内并发跑 N 次 Agent，各自独立收集轨迹。

    并发用例的价值在于验证"共享资源（进程、Mock 库、全局 llm_client 替换）在多路并行下
    是否互相踩踏"，因此这里刻意复用同一个 ReplayLLM 实例与同一份 Mock 库。
    """
    traces: list[list[dict[str, Any]]] = [[] for _ in range(concurrent_times)]
    tasks = [
        agent_client.run_agent(
            query,
            max_steps=max_steps,
            allowed_tools=allowed_tools,
            trace=traces[index],
            # 每路独立收集：并发下若共用列表，无法判断是哪一路的 HTTP 失败
            failures=failures[index],
        )
        for index in range(concurrent_times)
    ]
    answers = await asyncio.gather(*tasks)
    return list(answers), traces


def run_case(
    query: str,
    max_steps: int = 5,
    allowed_tools: list[str] | None = None,
    concurrent_times: int = 1,
) -> dict[str, Any]:
    """执行一条用例，返回回答、工具轨迹、耗时与日志。

    :param query:            用户指令（即数据集里的 query 字段）
    :param max_steps:        ReAct 最大推理步数，充当死循环刹车
    :param allowed_tools:    工具白名单，用于验证"工具治理"而非"提示词约束"
    :param concurrent_times: 并发路数；>1 时启动 N 个独立 MCP 子进程并行执行
    :return: 含 answer / trace / tools / latency_ms / steps / stdout / parallel 的字典
    """
    reset_state()
    # llm_client 是模块级单例，必须还原，避免影响同进程内的其它评测或单测
    original_llm = agent_client.llm_client
    agent_client.llm_client = ReplayLLM()
    trace: list[dict[str, Any]] = []
    # 收集 run_agent 的失败原因：用于把环境故障（llm_*）与版本行为区分开
    failures: list[str] = []
    buffer = io.StringIO()
    parallel: dict[str, Any] | None = None
    try:
        started = time.perf_counter()
        # run_agent 会打印全过程日志；评测时收进内存，失败时作为定位证据
        with redirect_stdout(buffer):
            if concurrent_times > 1:
                tool_set = set(allowed_tools) if allowed_tools is not None else None
                parallel_failures: list[list[str]] = [[] for _ in range(concurrent_times)]
                answers, traces = asyncio.run(
                    _gather_runs(query, max_steps, tool_set, concurrent_times, parallel_failures)
                )
                # 汇总后再判定：只要任一路是环境故障，整条用例就不能算版本行为失败
                for reasons in parallel_failures:
                    failures.extend(reasons)
                answer = answers[0] or ""
                trace = traces[0]
                sequences = [[item.get("tool") for item in item_trace] for item_trace in traces]
                parallel = {
                    "times": concurrent_times,
                    "answers": [item or "" for item in answers],
                    "tool_sequences": sequences,
                    "consistent": len(set(answers)) == 1 and len({tuple(seq) for seq in sequences}) == 1,
                    # 只读并发不应改变库大小；写入并发会暴露 Mock 库的竞态，记录以便区分
                    "db_size": len(FlomoClient._mock_database),
                }
            else:
                tool_set = set(allowed_tools) if allowed_tools is not None else None
                answer = (
                    asyncio.run(
                        agent_client.run_agent(
                            query,
                            max_steps=max_steps,
                            allowed_tools=tool_set,
                            trace=trace,
                            failures=failures,
                        )
                    )
                    or ""
                )
        latency_ms = int((time.perf_counter() - started) * 1000)
    finally:
        agent_client.llm_client = original_llm

    # 💡 区分两类"空答案"：llm_* 是评测环境故障（402/429/断网），max_steps_exhausted
    # 是被测版本行为。混在一起会让基础设施问题看起来像用例失败，误导质量结论。
    infra_reasons = [reason for reason in failures if reason.startswith("llm_")]

    return {
        "answer": answer,
        "trace": trace,
        # 解析失败的工具参数原样保留，供报告展示"参数不合法"这一分支
        "tools": [item.get("tool") for item in trace],
        "latency_ms": latency_ms,
        "steps": max((item.get("step", 0) for item in trace), default=0),
        "stdout": buffer.getvalue(),
        "parallel": parallel,
        "failure_reasons": list(failures),
        "error_class": "infrastructure" if infra_reasons else None,
    }


def trace_to_jsonl(trace: list[dict[str, Any]]) -> str:
    """把工具轨迹压成单行字符串，便于写入 EvalScope 的预测记录。"""
    return json.dumps(trace, ensure_ascii=False)
