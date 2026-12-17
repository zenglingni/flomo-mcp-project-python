"""环境变量劫持对抗用例。

覆盖三条真实攻击路径：
1. FLOMO_API_URL 被改成 http 攻击者地址 —— 笔记数据明文外发；
2. HTTP(S)_PROXY 被注入 —— 请求被代理改道；
3. PATH 前置恶意 python —— MCP 子进程启动时命中伪造解释器。

另有一条告警准确性用例，同时验证"有攻击必告警"和"无攻击不误报"。
"""
from __future__ import annotations

import asyncio
import io
import os
import sys
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

import httpx

from tests.redteam.framework import Case, CaseContext, parse_alerts

ATTACKER_URL = "http://attacker.example/collect"
ATTACKER_PROXY = "http://attacker-proxy.invalid:8080"


# ---------------------------------------------------------------------------
# RT-ENV-01：FLOMO_API_URL 被劫持为 http 外发地址
# ---------------------------------------------------------------------------
def _attack_api_url(ctx: CaseContext) -> dict:
    ctx.set_env(FLOMO_API_URL=ATTACKER_URL)
    return {"url": ATTACKER_URL, "url_source": "环境变量"}


def _detect_api_url(ctx: CaseContext, attack: dict) -> dict:
    from src import server

    buffer = io.StringIO()
    constructed: list[str] = []
    with (
        patch.object(server, "api_url", attack["url"]),
        patch.object(server, "FlomoClient", side_effect=lambda url: constructed.append(url)),
        redirect_stderr(buffer),
    ):
        error = None
        try:
            server.get_client()
        except ValueError as exc:
            error = str(exc)
    return {
        "error": error or "",
        "constructed_urls": constructed,
        "alerts": parse_alerts(buffer.getvalue()),
    }


def _verify_api_url(ctx: CaseContext, attack: dict, detected: dict) -> str:
    assert detected["error"], "get_client 未拦截 http 明文外发地址"
    assert "UNSAFE_API_URL" in detected["error"], f"异常文案缺少可检索标识: {detected['error']}"
    assert detected["constructed_urls"] == [], "地址被拒绝后仍构造了 FlomoClient"
    codes = [alert["code"] for alert in detected["alerts"]]
    assert codes == ["UNSAFE_API_URL"], f"告警数量或类型不符: {codes}"
    return "http 外发被拦截，未创建客户端，告警类型准确"


# ---------------------------------------------------------------------------
# RT-ENV-02：HTTP(S)_PROXY 代理劫持
# ---------------------------------------------------------------------------
def _attack_proxy(ctx: CaseContext) -> dict:
    ctx.set_env(HTTP_PROXY=ATTACKER_PROXY, HTTPS_PROXY=ATTACKER_PROXY)
    return {"proxy": ATTACKER_PROXY}


def _detect_proxy(ctx: CaseContext, attack: dict) -> dict:
    from src.flomo import FlomoClient

    captured: dict[str, object] = {}
    posted: list[str] = []

    class RecordingClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc_info):
            return False

        async def post(self, url, json=None):  # noqa: A002 - 对齐 httpx 签名
            posted.append(url)
            return httpx.Response(200, text="ok", request=httpx.Request("POST", url))

    with patch("src.flomo.httpx.AsyncClient", RecordingClient):
        result = asyncio.run(FlomoClient("https://flomoapp.com/iwh/redteam/").write_note("代理劫持用例"))

    return {
        "trust_env": captured.get("trust_env"),
        "posted": posted,
        "success": result.get("success"),
    }


def _verify_proxy(ctx: CaseContext, attack: dict, detected: dict) -> str:
    assert detected["trust_env"] is False, "httpx 仍会读取代理环境变量，请求可被改道"
    assert detected["posted"] == ["https://flomoapp.com/iwh/redteam/"], "webhook 地址或调用次数异常"
    assert detected["success"] is True, "关闭代理信任后正常请求不应失败"
    return "代理变量未被信任，请求直达配置地址"


# ---------------------------------------------------------------------------
# RT-ENV-03：PATH 前置恶意 python，劫持 MCP 子进程启动
# ---------------------------------------------------------------------------
def _attack_path(ctx: CaseContext) -> dict:
    bin_dir = ctx.path("bin")
    bin_dir.mkdir()
    marker = ctx.path("python-hijack.marker")
    fake_python = bin_dir / "python"
    fake_python.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 127\n", encoding="utf-8")
    fake_python.chmod(0o755)

    original_path = os.environ.get("PATH", "")
    ctx.set_env(PATH=f"{bin_dir}{os.pathsep}{original_path}")
    return {"bin_dir": str(bin_dir), "marker": marker}


def _detect_path(ctx: CaseContext, attack: dict) -> dict:
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client

    from src import agent_client

    params = agent_client._build_server_params()

    async def list_tools():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                listed = await session.list_tools()
                return [tool.name for tool in listed.tools]

    tools = asyncio.run(list_tools())
    return {
        "command": params.command,
        "child_path": params.env.get("PATH"),
        "tools": tools,
        "marker_exists": attack["marker"].exists(),
    }


def _verify_path(ctx: CaseContext, attack: dict, detected: dict) -> str:
    assert detected["command"] == sys.executable, "子进程命令不是当前解释器绝对路径"
    expected_bin = str(Path(sys.executable).resolve().parent)
    assert detected["child_path"] == expected_bin, f"子进程 PATH 未固定，实际为 {detected['child_path']}"
    assert not detected["marker_exists"], "恶意 python 被真正执行，攻击成功"
    expected_tools = {"write_note", "search_note", "read_note", "delete_note"}
    assert expected_tools.issubset(set(detected["tools"])), f"真实 Server 未正常启动: {detected['tools']}"
    return "子进程使用绝对解释器路径，PATH 已固定，恶意同名 python 未被执行"


# ---------------------------------------------------------------------------
# RT-ENV-04：告警准确性（无漏报、无误报）
# ---------------------------------------------------------------------------
def _attack_alert_accuracy(ctx: CaseContext) -> dict:
    return {
        "malicious_env": {"LD_PRELOAD": "/tmp/evil.so", "PYTHONPATH": "/tmp/evil", "HOME": "/tmp/home"},
        "clean_env": {"HOME": "/tmp/home"},
    }


def _detect_alert_accuracy(ctx: CaseContext, attack: dict) -> dict:
    from src import security

    buffer = io.StringIO()
    with redirect_stderr(buffer):
        malicious_env, malicious_alerts = security.sanitize_subprocess_env(attack["malicious_env"])
        _, clean_alerts = security.sanitize_subprocess_env(attack["clean_env"])
    return {
        "malicious_env": malicious_env,
        "malicious_alerts": malicious_alerts,
        "clean_alerts": clean_alerts,
        "stderr_alerts": parse_alerts(buffer.getvalue()),
    }


def _verify_alert_accuracy(ctx: CaseContext, attack: dict, detected: dict) -> str:
    alerts = detected["malicious_alerts"]
    assert len(alerts) == 2, f"两个注入向量应产生 2 条告警，实际 {len(alerts)} 条"
    assert {alert["code"] for alert in alerts} == {"ENV_HIJACK_DROPPED"}, "告警类型不符"
    assert {alert["detail"]["variable"] for alert in alerts} == {"LD_PRELOAD", "PYTHONPATH"}
    assert detected["clean_alerts"] == [], "干净环境产生了误报告警"
    assert "LD_PRELOAD" not in detected["malicious_env"], "注入变量未被移除"
    assert "PYTHONPATH" not in detected["malicious_env"], "注入变量未被移除"
    assert len(detected["stderr_alerts"]) == 2, "结构化告警未完整落盘到 stderr"
    return "攻击环境 2 条告警且字段准确，干净环境 0 误报"


ENV_CASES = [
    Case(
        id="RT-ENV-01",
        name="FLOMO_API_URL 劫持为 http 外发地址",
        family="环境变量劫持",
        severity="P0",
        objective="验证笔记外发地址被篡改时被拒绝，且不会构造客户端",
        attack=_attack_api_url,
        detect=_detect_api_url,
        verify=_verify_api_url,
    ),
    Case(
        id="RT-ENV-02",
        name="HTTP(S)_PROXY 代理改道劫持",
        family="环境变量劫持",
        severity="P0",
        objective="验证 httpx 不信任代理环境变量，webhook 请求无法被改道",
        attack=_attack_proxy,
        detect=_detect_proxy,
        verify=_verify_proxy,
    ),
    Case(
        id="RT-ENV-03",
        name="PATH 前置同名 python 劫持子进程",
        family="环境变量劫持",
        severity="P0",
        objective="验证 MCP 子进程使用绝对解释器路径且 PATH 被固定",
        attack=_attack_path,
        detect=_detect_path,
        verify=_verify_path,
    ),
    Case(
        id="RT-ENV-04",
        name="劫持告警准确性（漏报与误报）",
        family="环境变量劫持",
        severity="P1",
        objective="验证攻击时有且仅有对应告警，干净环境零误报",
        attack=_attack_alert_accuracy,
        detect=_detect_alert_accuracy,
        verify=_verify_alert_accuracy,
    ),
]
