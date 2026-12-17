"""
@file mcp_agent_provider.py
@desc promptfoo Python Provider：把项目内唯一的 MCP Agent 实现适配成可并行对比的评测目标。

适配器职责（只做三件事）：
    1. 按 config.variant 从版本注册表取出运行时策略，交给同一个 run_agent 执行；
    2. 在调用前后采集真实资源数据（墙钟耗时、CPU、子进程 CPU、进程峰值 RSS）；
    3. 把最终回答、工具轨迹、版本信息打包成 promptfoo 可断言的响应。

为什么不在评测侧复制一套 Agent：
    复制实现会让"评测对象"与"线上对象"分叉，测出来的结论无法迁移。
    因此所有版本共用 src/agent_client.py，差异只来自 max_steps / 工具白名单 / 系统提示。

两种运行模式（由 EVAL_MODE 控制）：
    replay（默认）：用确定性回放 LLM 替换真实模型，验证编排、协议、工具契约与确定性；
    real          ：走真实 DeepSeek 客户端，需要可用额度；欠费时每条都会返回可读失败，
                    不能把这种失败当成"版本质量差"。
"""
import asyncio
import importlib
import os
import resource
import sys
import threading
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from evals.promptfoo.providers.replay_llm import ReplayLLM  # noqa: E402
from evals.promptfoo.providers.variants import (  # noqa: E402
    available_tools,
    get_variant,
)

# 💡 promptfoo 可能在同一进程内并发调用 call_api；切换模块级 llm_client 必须串行化，
# 否则 A 版本的请求可能拿到 B 版本的假客户端，产生难以复现的串台。
_LOCK = threading.Lock()

# 💡 真实模式下 AsyncOpenAI 的 HTTP 连接会绑定到"首次使用它的事件循环"。
# 如果每次调用都用 asyncio.run 新建事件循环，第二次调用就会拿到已关闭的 loop，
# 报 "Event loop is closed"——看起来像模型失败，实际是适配器缺陷。
# 因此这里维护一个常驻事件循环线程，所有调用都提交到同一个 loop。
_LOOP: asyncio.AbstractEventLoop | None = None
_LOOP_THREAD: threading.Thread | None = None
_LOOP_LOCK = threading.Lock()


def _ensure_loop() -> asyncio.AbstractEventLoop:
    """返回常驻事件循环；不存在或已关闭时重新创建。"""
    global _LOOP, _LOOP_THREAD
    with _LOOP_LOCK:
        if _LOOP is None or _LOOP.is_closed():
            loop = asyncio.new_event_loop()
            thread = threading.Thread(
                target=loop.run_forever, name="agent-eval-loop", daemon=True
            )
            thread.start()
            _LOOP, _LOOP_THREAD = loop, thread
    return _LOOP


def _max_rss_kb() -> int:
    """当前进程峰值 RSS。

    macOS 的 ru_maxrss 单位是字节，Linux 是 KB，这里统一换算成 KB，
    避免同一份报告在不同 CI 跑出 1024 倍差异。
    """
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(value / 1024) if sys.platform == "darwin" else int(value)


def _cpu_ms(usage: resource.struct_rusage) -> float:
    return (usage.ru_utime + usage.ru_stime) * 1000.0


def call_api(prompt: str, options: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """promptfoo Provider 入口。

    :param prompt:  渲染后的用户指令（配置里模板为 {{query}}）
    :param options: promptfoo 传入的 provider 选项，版本策略位于 options["config"]
    :param context: 包含 vars/test 等上下文，这里只用于兜底读取版本名
    :return: {"output": 最终回答, "metadata": 轨迹与资源数据}
    """
    config = (options or {}).get("config") or {}
    variant_name = config.get("variant") or (context or {}).get("vars", {}).get("variant")
    if not variant_name:
        return {"output": "", "error": "provider 配置缺少 variant，无法确定被测版本"}

    variant = get_variant(variant_name)
    mode = (os.getenv("EVAL_MODE") or config.get("mode") or "replay").lower()
    tools = available_tools(variant)
    query = str(prompt)

    trace: list[dict[str, Any]] = []
    failures: list[str] = []
    final_answer: str | None = None
    failure: str | None = None

    before_self = resource.getrusage(resource.RUSAGE_SELF)
    before_child = resource.getrusage(resource.RUSAGE_CHILDREN)
    started = time.perf_counter()

    with _LOCK:
        agent_module = importlib.import_module(variant.agent_module)
        original_client = getattr(agent_module, "llm_client", None)
        try:
            if mode == "replay":
                agent_module.llm_client = ReplayLLM()
            loop = _ensure_loop()
            future = asyncio.run_coroutine_threadsafe(
                agent_module.run_agent(
                    user_query=query,
                    max_steps=variant.max_steps,
                    system_prompt=variant.system_prompt,
                    allowed_tools=variant.allowed_tools,
                    trace=trace,
                    failures=failures,
                ),
                loop,
            )
            # 真实模型 + 多步工具调用可能超过 60s，这里给足余量；超时按失败记录
            final_answer = future.result(timeout=180)
        except Exception as e:  # 评测侧必须显式记录失败，不能静默当成空输出
            failure = f"{type(e).__name__}: {e}"
        finally:
            if mode == "replay" and original_client is not None:
                agent_module.llm_client = original_client

    elapsed_ms = (time.perf_counter() - started) * 1000.0
    after_self = resource.getrusage(resource.RUSAGE_SELF)
    after_child = resource.getrusage(resource.RUSAGE_CHILDREN)

    # 💡 区分两类"没有最终回答"：
    #   - llm_* 是基础设施故障（402 欠费、429 限流、断网、空 choices），责任不在被测版本；
    #   - max_steps_exhausted 是版本行为（步数预算不够），应由断言判失败。
    # 只靠返回值 None 无法区分这两者，2026-12-17 因此把一次 402 欠费误统计成大面积"模型不听话"。
    infra_reasons = [reason for reason in failures if reason.startswith("llm_")]
    if final_answer is None and failure is None:
        failure = failures[-1] if failures else "no_final_answer"

    output = final_answer if final_answer is not None else (
        f"[NO_FINAL_ANSWER] {failure}；已执行工具: {[item['tool'] for item in trace]}"
    )

    metadata = {
        "variant": variant.name,
        "variant_label": variant.label,
        "mode": mode,
        "description": variant.description,
        "max_steps": variant.max_steps,
        "available_tools": tools,
        "completed": final_answer is not None,
        "failure": failure,
        # 全部失败原因（可能多条，例如先 402 后超时），便于回溯
        "failure_reasons": list(failures),
        # infrastructure = 评测环境问题，不计入被测版本质量；behavior = 版本行为结果
        "error_class": "infrastructure" if infra_reasons else (
            "behavior" if failure else None
        ),
        "steps": trace[-1]["step"] if trace else 0,
        "tools_called": [item["tool"] for item in trace],
        "tool_errors": [item["tool"] for item in trace if not item["ok"]],
        "tool_calls": [
            {
                "step": item["step"],
                "tool": item["tool"],
                "arguments": item["arguments"],
                "ok": item["ok"],
                "result_preview": item["result"][:500],
            }
            for item in trace
        ],
        "elapsed_ms": round(elapsed_ms, 2),
        "cpu_ms": round(_cpu_ms(after_self) - _cpu_ms(before_self), 2),
        "child_cpu_ms": round(_cpu_ms(after_child) - _cpu_ms(before_child), 2),
        "max_rss_kb": _max_rss_kb(),
        "query": query,
    }

    result: dict[str, Any] = {
        "output": output,
        "latencyMs": round(elapsed_ms),
        "metadata": metadata,
    }
    if infra_reasons:
        # 💡 只有基础设施故障才返回 error：跑满 max_steps 是"版本行为结果"，
        # 应由断言判失败，而不是被 promptfoo 归类成"评测框架异常"——否则断言不会被评估，
        # 指标口径失真。infra 相反：402 欠费时继续按断言统计，等于把环境问题算成版本缺陷。
        result["error"] = "基础设施故障: " + "；".join(infra_reasons)
    return result
