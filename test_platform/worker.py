"""执行子进程：读库 → 回放 LLM 驱动真实 Agent → 用 NDJSON 回报结果。

为什么必须是子进程
------------------
``agent_client.run_agent`` 会改写模块级单例 ``llm_client``、向 stdout 打印全量日志，
并在内部调用 ``asyncio.run``。放在 Web 进程的线程里执行会同时污染状态、日志与事件循环。
子进程把这些副作用关在一个一次性进程内，父进程只通过 stdout 的 NDJSON 收事件。

协议约定
--------
- stdout 只允许出现协议行（一行一个 JSON），Agent 的日志被重定向到 stderr；
- 子进程**只读**数据库，结果由父进程写，保持 SQLite 单写者；
- 退出码：0 全部通过、1 存在未通过、2 环境不可用。
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import io
import json
import os
import sys
import time
from copy import deepcopy
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # noqa: E402 - 子进程需要能 import src / evals
    sys.path.insert(0, str(ROOT))

import test_platform.judging as judging  # noqa: E402
from evals.promptfoo.providers.replay_llm import ReplayLLM  # noqa: E402
from src import agent_client  # noqa: E402
from src.flomo import FlomoClient  # noqa: E402
from test_platform import db  # noqa: E402

# 协议通道：必须在任何 redirect_stdout 之前保存，否则日志会和协议混流
REAL_STDOUT = sys.stdout
# Mock 库的出厂快照：每条用例前原地恢复，避免删除类用例污染后续用例
INITIAL_DB = deepcopy(FlomoClient._mock_database)


def emit(event: dict[str, Any]) -> None:
    """向父进程输出一行协议事件。"""
    REAL_STDOUT.write(json.dumps(event, ensure_ascii=False) + "\n")
    REAL_STDOUT.flush()


def load_cases(conn, run_id: int) -> list[dict[str, Any]]:
    """取本次 run 的用例（按建 run 时的选择顺序）。"""
    rows = conn.execute(
        """SELECT c.id, c.name, c.input, c.max_steps, c.expected_tools
           FROM run_results r JOIN test_cases c ON c.id = r.case_id
           WHERE r.run_id = ? ORDER BY r.seq ASC, c.id ASC""",
        (run_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def _fresh_real_client() -> None:
    """为当前用例重建真实模型客户端。

    AsyncOpenAI 的连接池绑定在创建它的那个事件循环上，而 ``asyncio.run`` 每条用例
    都会新建并关闭一个 loop；复用旧 client 会在第 2 条起抛 ``Event loop is closed``。
    因此 real 模式必须逐条重建，参数与 ``src/agent_client.py`` 保持一致。
    """
    from openai import AsyncOpenAI

    agent_client.llm_client = AsyncOpenAI(
        api_key=os.getenv("DEEPSEEK_API_KEY", "sk-xxx"),
        base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
    )


def execute(case: dict[str, Any], mode: str = "offline") -> dict[str, Any]:
    """执行单条用例，返回结果字典（不判定，判定交给 judging）。

    :param mode: real 模式要逐条重建模型客户端，避免跨事件循环复用连接池
    """
    trace: list[dict[str, Any]] = []
    buffer = io.StringIO()
    started = time.perf_counter()
    error = None
    answer = None
    try:
        # Agent 全程 print：重定向进 buffer（而不是真 stdout），既保住协议纯净又留下日志
        with contextlib.redirect_stdout(buffer):
            if mode == "real":
                _fresh_real_client()
            answer = asyncio.run(
                agent_client.run_agent(case["input"], max_steps=case["max_steps"], trace=trace)
            )
    except Exception as exc:  # 单条失败不能拖垮整批
        error = f"{type(exc).__name__}: {exc}"
    if answer is None:
        # agent_client 内部会吞掉 API 异常并返回 None，这里必须显式升级为错误，
        # 否则"模型没回话"会被误判成普通的用例不通过。
        log_text = buffer.getvalue()
        if "Insufficient Balance" in log_text or "Error code: 402" in log_text:
            error = "模型账户余额不足（402 Insufficient Balance）：请充值，或确认 DEEPSEEK_API_KEY 属于已充值账户"
        else:
            error = error or "模型未返回任何结果（请查看原始日志中的 API 报错）"
    if error:
        buffer.write(error if error.endswith("\n") else error + "\n")
    latency = int((time.perf_counter() - started) * 1000)
    expected = json.loads(case["expected_tools"] or "[]")
    evaluation = judging.evaluate(expected, trace, answer)
    return {
        "answer": answer,
        "trace": trace,
        "latency_ms": latency,
        "steps": max((item.get("step", 0) for item in trace), default=0),
        "stdout": buffer.getvalue(),
        "kinds": evaluation["kinds"],
        "ok": evaluation["ok"] and error is None,
        "error": error,
    }


def main(argv: list[str] | None = None) -> int:
    """子进程入口：按 mode 跑完一批用例，全程只往真 stdout 写 NDJSON。

    协议：``start`` → 每条一个 ``case``（running/passed/failed）→ 可选 ``fatal`` → ``end``。

    :return: 0 正常；1 有用例未通过；2 环境性失败（缺 Key 等，父进程据此标整批异常）
    """
    parser = argparse.ArgumentParser(description="测试平台执行子进程")
    parser.add_argument("--run-id", type=int, required=True)
    parser.add_argument("--db", required=True)
    parser.add_argument("--mode", choices=["offline", "real"], default="offline")
    args = parser.parse_args(argv)

    # real 模式必须显式有可用凭据：宁可整批报错，也不要跑出 401 的低分结果污染判定
    if args.mode == "real":
        key = os.getenv("DEEPSEEK_API_KEY", "")
        if not key or key == "sk-xxx":
            emit({"t": "fatal", "message": "未配置 DEEPSEEK_API_KEY，无法使用真实模型模式"})
            return 2

    conn = db.connect(args.db)
    cases = load_cases(conn, args.run_id)
    emit({"t": "start", "run_id": args.run_id, "total": len(cases), "mode": args.mode})

    if args.mode == "offline":
        # 回放模式固定决策层，保证结果可复现
        agent_client.llm_client = ReplayLLM()
    passed = failed = 0
    env_errors: list[str] = []
    try:
        for case in cases:
            emit({"t": "case", "case_id": case["id"], "status": "running"})
            FlomoClient._mock_database[:] = deepcopy(INITIAL_DB)
            result = execute(case, args.mode)
            if result["ok"]:
                passed += 1
            else:
                failed += 1
            if result.get("error"):
                env_errors.append(result["error"])
            emit(
                {
                    "t": "case",
                    "case_id": case["id"],
                    "status": "passed" if result["ok"] else "failed",
                    "latency_ms": result["latency_ms"],
                    "steps": result["steps"],
                    "answer": result["answer"],
                    "trace": result["trace"],
                    "stdout": result["stdout"],
                    "kinds": result["kinds"],
                }
            )
    except Exception as exc:  # 环境级故障：让父进程把整次执行标为异常
        emit({"t": "fatal", "message": f"{type(exc).__name__}: {exc}"})
        conn.close()
        return 2
    finally:
        conn.close()

    # 全部用例都因环境问题没真正执行（余额不足、鉴权失败等）：整次执行应标"异常"，
    # 而不是让用户看到 0% 的"未通过"——那会把环境故障误读成用例写错。
    if cases and len(env_errors) == len(cases):
        emit({"t": "fatal", "message": f"全部 {len(cases)} 条用例因环境问题未真正执行：{env_errors[0]}"})

    emit({"t": "end", "passed": passed, "failed": failed})
    return 0 if failed == 0 else 1


if __name__ == "__main__":  # pragma: no cover - 由执行器拉起
    raise SystemExit(main())
