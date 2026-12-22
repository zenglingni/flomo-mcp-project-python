"""执行器：单 worker 串行队列 + 子进程拉起 + NDJSON 事件落库。

并发模型
--------
同一时刻只允许一个执行任务（``is_busy`` 由队列与运行标志共同表达）。
这不是性能妥协，而是正确性要求：子进程虽然隔离了状态，但 Mock 库与
MCP 子进程的端口/句柄仍是共享资源，串行最省心也最易排障。

职责边界
--------
- 父进程是 `test_runs` / `run_results` 的唯一写者；
- 事件解析与落库拆成纯函数 ``handle_event``，便于不启进程也能测；
- 真实拉起逻辑收在 ``_spawn_events``，测试可 monkeypatch 它。
"""
from __future__ import annotations

import json
import os
import queue
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from typing import Any

from test_platform import db
from test_platform.config import CASE_TIMEOUT, ROOT, RUN_TIMEOUT, WATCHDOG_INTERVAL
from test_platform.services import runs as run_service


def handle_event(conn: sqlite3.Connection, run_id: int, event: dict[str, Any], counters: dict[str, Any]) -> None:
    """把一条协议事件写入数据库。

    :param counters: 跨事件累计的计数与错误信息（由调用方持有）
    """
    kind = event.get("t")
    if kind == "start":
        conn.execute("UPDATE test_runs SET total = ? WHERE id = ?", (event.get("total", 0), run_id))
    elif kind == "case":
        case_id = event.get("case_id", "")
        if event.get("status") == "running":
            conn.execute(
                "UPDATE run_results SET status='running' WHERE run_id=? AND case_id=?", (run_id, case_id)
            )
        else:
            success = 1 if event.get("status") == "passed" else 0
            conn.execute(
                """UPDATE run_results
                   SET status=?, success=?, latency_ms=?, steps=?, answer=?, tool_trace=?, stdout=?
                   WHERE run_id=? AND case_id=?""",
                (
                    "passed" if success else "failed",
                    success,
                    int(event.get("latency_ms") or 0),
                    int(event.get("steps") or 0),
                    event.get("answer"),
                    json.dumps(event.get("trace") or [], ensure_ascii=False),
                    event.get("stdout") or "",
                    run_id,
                    case_id,
                ),
            )
            counters["passed" if success else "failed"] += 1
    elif kind == "end":
        counters["passed"] = int(event.get("passed", counters["passed"]))
        counters["failed"] = int(event.get("failed", counters["failed"]))
        counters["finished"] = True
    elif kind == "fatal":
        counters["error"] = str(event.get("message") or "执行环境异常")
        # 环境级故障：已判"未通过"的行其实是没跑成，改成"异常"，避免误读成用例写错
        conn.execute("UPDATE run_results SET status='error' WHERE run_id=? AND status='failed'", (run_id,))
    conn.commit()


class Runner:
    """串行执行器。"""

    def __init__(
        self,
        db_path: str,
        *,
        python: str | None = None,
        case_timeout: float = CASE_TIMEOUT,
        run_timeout: float = RUN_TIMEOUT,
        start: bool = True,
    ):
        self.db_path = str(db_path)
        self.python = python or sys.executable
        self.case_timeout = case_timeout
        self.run_timeout = run_timeout
        self._queue: queue.Queue[int] = queue.Queue()
        self._busy = False
        self._thread: threading.Thread | None = None
        if start:
            self.start()

    # ---------------------------------------------------------------- 对外接口
    def start(self) -> None:
        """启动消费线程（幂等）。"""
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name="run-worker", daemon=True)
        self._thread.start()

    def is_busy(self) -> bool:
        return self._busy or not self._queue.empty()

    def submit(self, run_id: int) -> bool:
        """提交一次执行；已有任务在执行时返回 False（路由层据此返回 409）。"""
        if self.is_busy():
            return False
        self._busy = True
        self._queue.put(run_id)
        return True

    # ---------------------------------------------------------------- 内部实现
    def _loop(self) -> None:
        while True:
            run_id = self._queue.get()
            try:
                self.run_once(run_id)
            except Exception as exc:  # 执行器自身异常也必须落库，不能静默
                self._mark_error(run_id, f"执行器异常：{type(exc).__name__}: {exc}")
            finally:
                self._busy = False
                self._queue.task_done()

    def run_once(self, run_id: int) -> None:
        """执行一次 run（同步，供线程与测试共同调用）。"""
        conn = db.connect(self.db_path)
        counters: dict[str, Any] = {"passed": 0, "failed": 0, "finished": False, "error": None}
        try:
            run_service.touch_started(conn, run_id)
            # 执行模式在建 run 时定好，执行器只负责按它拉起子进程
            mode = conn.execute("SELECT mode FROM test_runs WHERE id = ?", (run_id,)).fetchone()["mode"]
            try:
                for event in self._spawn_events(run_id, mode):
                    handle_event(conn, run_id, event, counters)
            except (TimeoutError, RuntimeError) as exc:
                # 超时/环境不可用属于整批失败：立刻把未完成行标异常，并写入可读原因
                counters["error"] = str(exc)

            error = counters["error"]
            if not counters["finished"] and not error:
                error = "执行未正常结束，请查看原始日志"
            if error:
                conn.execute(
                    "UPDATE run_results SET status='error' WHERE run_id=? AND status IN ('waiting','running')",
                    (run_id,),
                )
            run_service.finish_run(
                conn, run_id, passed=counters["passed"], failed=counters["failed"], error=error
            )
        finally:
            conn.close()

    def _mark_error(self, run_id: int, message: str) -> None:
        conn = db.connect(self.db_path)
        try:
            conn.execute(
                "UPDATE run_results SET status='error' WHERE run_id=? AND status IN ('waiting','running')",
                (run_id,),
            )
            run_service.finish_run(conn, run_id, passed=0, failed=0, error=message)
        finally:
            conn.close()

    def _child_env(self, mode: str = "offline") -> dict[str, str]:
        """子进程环境：净化劫持向量 + 固定 mock 地址。

        real 模式需要模型凭据：在净化结果之上**只额外回填**三个变量（不扩大其它变量）；
        offline 仍然把 Key 挡在子进程之外——这是"最小权限"的默认值。
        """
        from src.security import sanitize_subprocess_env

        env, _alerts = sanitize_subprocess_env(os.environ)
        env["FLOMO_API_URL"] = "https://mock.test"
        env["PYTHONUNBUFFERED"] = "1"
        if mode == "real":
            for name in ("DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL", "DEEPSEEK_MODEL"):
                value = os.environ.get(name)
                if value:
                    env[name] = value
        return env

    def _kill(self, proc: subprocess.Popen) -> None:
        try:  # POSIX：杀整个进程组，否则 MCP 子进程会变成孤儿
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except Exception:  # pragma: no cover - Windows / 进程已退出
            proc.kill()

    def _spawn_events(self, run_id: int, mode: str = "offline") -> Iterator[dict[str, Any]]:
        """拉起子进程并把协议行转成事件。

        :param mode: offline 走回放决策，real 走真实模型决策
        :raises TimeoutError: 单条或整批超时（进程已被杀）
        :raises RuntimeError: 子进程以环境错误码退出
        """
        cmd = [
            self.python,
            "-m",
            "test_platform.worker",
            "--run-id",
            str(run_id),
            "--db",
            self.db_path,
            "--mode",
            mode,
        ]
        proc = subprocess.Popen(
            cmd,
            cwd=str(ROOT),
            env=self._child_env(mode),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        started = time.monotonic()
        last = {"at": started, "killed": False}
        stderr_lines: list[str] = []

        def drain() -> None:
            if proc.stderr is None:
                return
            for line in proc.stderr:
                stderr_lines.append(line)

        def guard() -> None:
            while proc.poll() is None:
                idle = time.monotonic() - last["at"]
                if idle > self.case_timeout or time.monotonic() - started > self.run_timeout:
                    last["killed"] = True
                    self._kill(proc)
                    return
                time.sleep(WATCHDOG_INTERVAL)

        threading.Thread(target=drain, daemon=True).start()
        threading.Thread(target=guard, daemon=True).start()

        if proc.stdout is not None:
            for raw in proc.stdout:
                last["at"] = time.monotonic()
                line = raw.strip()
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    continue
        proc.wait(timeout=10)

        if last["killed"]:
            raise TimeoutError(f"执行超时：单条上限 {self.case_timeout:.0f} 秒")
        if proc.returncode == 2:
            tail = "".join(stderr_lines[-5:]).strip() or "子进程未输出原因"
            raise RuntimeError(f"执行环境不可用：{tail}")


__all__ = ["Runner", "handle_event"]
