"""M2 端到端：真实子进程 + 真实 MCP 调用（较慢，默认不跑）。

运行方式：``pytest test_platform/tests -q -m slow``
不放进默认套件的理由：每条用例都会拉起 MCP 子进程，约 1 秒；
默认套件应保持秒级反馈，真实链路由提交前或 CI 的慢速阶段覆盖。
"""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from test_platform.app import create_app


@pytest.mark.slow
def test_real_subprocess_run_one_case(db_path):
    app = create_app(db_path, start_executor=True)
    with TestClient(app) as client:
        resp = client.post("/runs", data={"case_ids": "DE-01"}, follow_redirects=False)
        assert resp.status_code == 303
        run_id = int(resp.headers["location"].rsplit("/", 1)[-1])

        body: dict = {}
        for _ in range(60):
            body = client.get(f"/api/runs/{run_id}").json()
            if body["status"] not in {"queued", "running"}:
                break
            time.sleep(1)

        assert body["status"] == "passed", f"执行未通过：{body}"
        assert body["passed"] == 1
        assert body["error"] is None

        detail = client.get(f"/runs/{run_id}").text
        # 工具轨迹必须真实回传，证明链路不是空跑
        assert "search_note" in detail
        assert "通过率" in detail
