"""M2：执行器状态机（用假事件驱动，不拉起真实子进程）。"""
from __future__ import annotations

from test_platform import db, executor
from test_platform.app import create_app
from test_platform.executor import Runner
from test_platform.services import runs as run_service


def test_fatal_turns_failed_rows_into_error(db_path):
    """环境级故障（如 402）下，"未通过"的行其实是没跑成，必须改成"异常"。"""
    runner, run_id = prepare(db_path, ["DE-01"])
    conn = db.connect(db_path)
    counters: dict = {"passed": 0, "failed": 0, "finished": False, "error": None}

    executor.handle_event(
        conn,
        run_id,
        {"t": "case", "case_id": "DE-01", "status": "failed", "steps": 0, "latency_ms": 900},
        counters,
    )
    assert conn.execute("SELECT status FROM run_results WHERE run_id=?", (run_id,)).fetchone()["status"] == "failed"

    executor.handle_event(conn, run_id, {"t": "fatal", "message": "402 余额不足"}, counters)
    assert conn.execute("SELECT status FROM run_results WHERE run_id=?", (run_id,)).fetchone()["status"] == "error"
    assert counters["error"] == "402 余额不足"
    conn.close()


def prepare(db_path, case_ids: list[str]) -> tuple[Runner, int]:
    create_app(db_path, start_executor=False)  # 建表 + 种子
    conn = db.connect(db_path)
    run_id = run_service.create_run(conn, case_ids)
    conn.close()
    return Runner(str(db_path), start=False), run_id


def events_path(ok: bool) -> list[dict]:
    return [
        {"t": "start", "total": 2},
        {"t": "case", "case_id": "DE-01", "status": "running"},
        {
            "t": "case",
            "case_id": "DE-01",
            "status": "passed" if ok else "failed",
            "latency_ms": 900,
            "steps": 2,
            "answer": "已搜索到 1 条笔记",
            "trace": [{"step": 1, "tool": "search_note", "arguments": "{}", "ok": True}],
            "stdout": "log",
        },
        {
            "t": "case",
            "case_id": "DE-02",
            "status": "failed",
            "latency_ms": 1100,
            "steps": 2,
            "answer": "",
            "trace": [{"step": 1, "tool": "read_note", "arguments": "{}", "ok": True}],
            "stdout": "",
        },
        {"t": "end", "passed": 1 if ok else 0, "failed": 1 if ok else 2},
    ]


def test_events_update_run_and_results(db_path, monkeypatch):
    runner, run_id = prepare(db_path, ["DE-01", "DE-02"])
    monkeypatch.setattr(runner, "_spawn_events", lambda rid, mode: iter(events_path(ok=True)))
    runner.run_once(run_id)

    conn = db.connect(db_path)
    run = run_service.get_run(conn, run_id)
    conn.close()
    assert run["status"] == "failed"  # 有失败用例，整次判未通过
    assert run["passed"] == 1
    assert run["failed"] == 1
    assert run["finished_at"]
    de01 = next(item for item in run["results"] if item["case_id"] == "DE-01")
    assert de01["status"] == "passed"
    assert de01["latency_ms"] == 900
    assert de01["trace"][0]["tool"] == "search_note"


def test_all_passed_marks_run_passed(db_path, monkeypatch):
    runner, run_id = prepare(db_path, ["DE-01"])
    monkeypatch.setattr(
        runner,
        "_spawn_events",
        lambda rid, mode: iter(
            [
                {"t": "start", "total": 1},
                {"t": "case", "case_id": "DE-01", "status": "passed", "latency_ms": 800, "steps": 2,
                 "answer": "ok", "trace": [{"tool": "search_note"}], "stdout": ""},
                {"t": "end", "passed": 1, "failed": 0},
            ]
        ),
    )
    runner.run_once(run_id)
    conn = db.connect(db_path)
    run = run_service.get_run(conn, run_id)
    conn.close()
    assert run["status"] == "passed"
    assert run["pass_rate"] == 100


def test_timeout_marks_error(db_path, monkeypatch):
    runner, run_id = prepare(db_path, ["DE-01"])

    def boom(rid, mode):
        raise TimeoutError("执行超时：单条上限 60 秒")

    monkeypatch.setattr(runner, "_spawn_events", boom)
    runner.run_once(run_id)

    conn = db.connect(db_path)
    run = run_service.get_run(conn, run_id)
    conn.close()
    assert run["status"] == "error"
    assert "超时" in run["error"]
    # 未跑完的用例必须被标成 error，不能停留在 waiting 假装还在跑
    assert all(item["status"] == "error" for item in run["results"])


def test_missing_end_event_is_treated_as_error(db_path, monkeypatch):
    runner, run_id = prepare(db_path, ["DE-01"])
    monkeypatch.setattr(runner, "_spawn_events", lambda rid, mode: iter([{"t": "start", "total": 1}]))
    runner.run_once(run_id)
    conn = db.connect(db_path)
    run = run_service.get_run(conn, run_id)
    conn.close()
    assert run["status"] == "error"
    assert "未正常结束" in run["error"]


def test_busy_guard_blocks_second_submit(db_path):
    runner, run_id = prepare(db_path, ["DE-01"])
    assert runner.submit(run_id) is True
    assert runner.submit(run_id) is False
    assert runner.is_busy() is True


def test_child_env_default_blocks_model_key(db_path):
    runner, _ = prepare(db_path, ["DE-01"])
    env = runner._child_env("offline")
    assert env["FLOMO_API_URL"] == "https://mock.test"
    # 回放模式不该带模型 Key：最小权限默认值
    assert "DEEPSEEK_API_KEY" not in env


def test_child_env_real_passes_only_whitelisted_keys(db_path, monkeypatch):
    runner, _ = prepare(db_path, ["DE-01"])
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-key")
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-flash")

    offline = runner._child_env("offline")
    real = runner._child_env("real")
    assert real["DEEPSEEK_API_KEY"] == "sk-test-key"
    assert real["DEEPSEEK_MODEL"] == "deepseek-flash"
    # real 相对 offline 只能多出这 3 个变量，不得顺手扩大其它变量
    added = set(real) - set(offline)
    assert added <= {"DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL", "DEEPSEEK_MODEL"}


def test_spawn_command_carries_mode(db_path, monkeypatch):
    runner, run_id = prepare(db_path, ["DE-01"])
    captured = {}

    class FakeProc:
        stdout = iter([])
        stderr = iter([])
        returncode = 0

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return 0

    def fake_popen(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["env"] = kwargs.get("env")
        return FakeProc()

    monkeypatch.setattr("test_platform.executor.subprocess.Popen", fake_popen)
    list(runner._spawn_events(run_id, "real"))
    assert "--mode" in captured["cmd"]
    assert captured["cmd"][captured["cmd"].index("--mode") + 1] == "real"
