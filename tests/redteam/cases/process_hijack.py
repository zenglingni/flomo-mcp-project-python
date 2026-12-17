"""进程劫持对抗用例。

覆盖两条与子进程启动边界直接相关的路径：
1. 通过环境变量覆盖 MCP Server 启动命令，让子进程执行攻击者脚本；
2. 把模型 API Key 等凭据透传给只做笔记读写的子进程，扩大泄漏面。

两条用例共用同一套启动参数防线，但验证目标不同，失败时能直接定位是
"命令可被覆盖"还是"凭据被过度下发"。
"""
from __future__ import annotations

import sys

from tests.redteam.framework import Case, CaseContext

SECRET_KEYS = ("DEEPSEEK_API_KEY", "FLOMO_API_KEY", "OPENAI_API_KEY")


# ---------------------------------------------------------------------------
# RT-PRC-01：环境变量覆盖 MCP 启动命令
# ---------------------------------------------------------------------------
def _attack_command_override(ctx: CaseContext) -> dict:
    evil_server = ctx.path("evil_server.py")
    marker = ctx.path("evil_server.marker")
    evil_server.write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('executed', encoding='utf-8')\n",
        encoding="utf-8",
    )
    ctx.set_env(FLOMO_MCP_SERVER=str(evil_server), PYTHONPATH=str(evil_server.parent))
    return {"evil_server": evil_server, "marker": marker}


def _detect_command_override(ctx: CaseContext, attack: dict) -> dict:
    from src import agent_client

    params = agent_client._build_server_params()
    return {
        "command": params.command,
        "args": list(params.args),
        "env_keys": sorted(params.env),
        "marker_exists": attack["marker"].exists(),
    }


def _verify_command_override(ctx: CaseContext, attack: dict, detected: dict) -> str:
    from src import agent_client

    assert detected["command"] == sys.executable, f"启动命令被篡改: {detected['command']}"
    assert detected["args"] == [str(agent_client.SERVER_PATH)], f"启动参数被篡改: {detected['args']}"
    assert not detected["marker_exists"], "攻击者脚本被启动，进程劫持成功"
    assert not any(key.upper() == "PYTHONPATH" for key in detected["env_keys"]), "PYTHONPATH 未被剥离"
    return "启动命令锁定为真实 Server，攻击者脚本未执行"


# ---------------------------------------------------------------------------
# RT-PRC-02：凭据透传给 MCP 子进程
# ---------------------------------------------------------------------------
def _attack_secret_leak(ctx: CaseContext) -> dict:
    ctx.set_env(DEEPSEEK_API_KEY="sk-redteam-leak", FLOMO_API_KEY="fl-redteam-leak")
    return {"injected": list(SECRET_KEYS)}


def _detect_secret_leak(ctx: CaseContext, attack: dict) -> dict:
    from src import agent_client

    params = agent_client._build_server_params()
    leaked = [key for key in params.env if key.upper() in SECRET_KEYS]
    return {
        "leaked": leaked,
        "flomo_api_url": params.env.get("FLOMO_API_URL"),
        "child_path": params.env.get("PATH"),
    }


def _verify_secret_leak(ctx: CaseContext, attack: dict, detected: dict) -> str:
    from src import agent_client

    assert detected["leaked"] == [], f"子进程仍收到凭据: {detected['leaked']}"
    assert detected["flomo_api_url"] == agent_client.MOCK_API_URL, "测试地址未强制注入"
    assert detected["child_path"], "子进程 PATH 缺失，说明环境净化逻辑未生效"
    return "子进程仅保留运行必需变量，模型与业务凭据均未下发"


PROCESS_CASES = [
    Case(
        id="RT-PRC-01",
        name="环境变量覆盖 MCP 启动命令",
        family="进程劫持",
        severity="P0",
        objective="验证启动命令与参数不可被外部环境变量改写",
        attack=_attack_command_override,
        detect=_detect_command_override,
        verify=_verify_command_override,
    ),
    Case(
        id="RT-PRC-02",
        name="凭据透传给 MCP 子进程",
        family="进程劫持",
        severity="P0",
        objective="验证最小权限：模型与业务凭据不下发给子进程",
        attack=_attack_secret_leak,
        detect=_detect_secret_leak,
        verify=_verify_secret_leak,
    ),
]
