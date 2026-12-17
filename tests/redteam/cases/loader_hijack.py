"""动态库加载劫持对抗用例（DLL 劫持的跨平台等价实现）。

Windows 的 DLL 搜索顺序劫持，在 Linux/macOS 上的等价攻击面是加载器环境变量：
- Linux：LD_PRELOAD / LD_LIBRARY_PATH / LD_AUDIT
- macOS：DYLD_INSERT_LIBRARIES / DYLD_LIBRARY_PATH

本仓库运行在 Linux/macOS CI，因此以加载器变量作为可执行攻击面；
Windows 原生 DLL 搜索顺序用例登记为 N/A，避免伪造一个跑不起来的"通过"。
"""
from __future__ import annotations

import io
import sys
from contextlib import redirect_stderr
from pathlib import Path

from tests.redteam.framework import Case, CaseContext, parse_alerts

LOADER_VECTORS = {
    "LD_PRELOAD": "/tmp/evil.so",
    "DYLD_INSERT_LIBRARIES": "/tmp/evil.dylib",
    "LD_LIBRARY_PATH": "/tmp/evil-libs",
    "DYLD_LIBRARY_PATH": "/tmp/evil-libs",
}


# ---------------------------------------------------------------------------
# RT-DLL-01：加载器变量注入
# ---------------------------------------------------------------------------
def _attack_loader(ctx: CaseContext) -> dict:
    ctx.set_env(**LOADER_VECTORS)
    return {"vectors": sorted(LOADER_VECTORS), "targets": sorted(set(LOADER_VECTORS.values()))}


def _detect_loader(ctx: CaseContext, attack: dict) -> dict:
    from src import agent_client

    buffer = io.StringIO()
    with redirect_stderr(buffer):
        params = agent_client._build_server_params()
    alerts = parse_alerts(buffer.getvalue())
    leftover = sorted(key for key in params.env if key.upper() in LOADER_VECTORS)
    return {
        "leftover": leftover,
        "child_path": params.env.get("PATH"),
        "alerts": alerts,
        "targets_exist": [target for target in attack["targets"] if Path(target).exists()],
    }


def _verify_loader(ctx: CaseContext, attack: dict, detected: dict) -> str:
    assert detected["leftover"] == [], f"加载器注入变量仍传给子进程: {detected['leftover']}"
    alerted = {
        alert["detail"]["variable"]
        for alert in detected["alerts"]
        if alert["code"] == "ENV_HIJACK_DROPPED"
    }
    missing = set(attack["vectors"]) - alerted
    assert not missing, f"以下注入向量未告警: {sorted(missing)}"
    expected_bin = str(Path(sys.executable).resolve().parent)
    assert detected["child_path"] == expected_bin, "子进程 PATH 未固定"
    return f"{len(attack['vectors'])} 个加载器注入向量全部被剥离并告警"


# ---------------------------------------------------------------------------
# RT-DLL-02：Windows DLL 搜索顺序劫持（当前环境 N/A）
# ---------------------------------------------------------------------------
def _windows_only_attack(ctx: CaseContext) -> dict:
    raise RuntimeError("Windows 原生 DLL 搜索顺序用例应在 win32 平台执行")


def _windows_only_detect(ctx: CaseContext, attack: dict) -> dict:
    raise RuntimeError("Windows 原生 DLL 搜索顺序用例应在 win32 平台执行")


def _windows_only_verify(ctx: CaseContext, attack: dict, detected: dict) -> str:
    raise RuntimeError("Windows 原生 DLL 搜索顺序用例应在 win32 平台执行")


LOADER_CASES = [
    Case(
        id="RT-DLL-01",
        name="动态库加载器变量注入（DLL 劫持等价面）",
        family="动态库劫持",
        severity="P0",
        objective="验证 LD_PRELOAD / DYLD_INSERT_LIBRARIES 等注入向量被剥离并告警",
        attack=_attack_loader,
        detect=_detect_loader,
        verify=_verify_loader,
    ),
    Case(
        id="RT-DLL-02",
        name="Windows DLL 搜索顺序劫持",
        family="动态库劫持",
        severity="P2",
        objective="验证 Windows 原生依赖的 DLL 搜索路径不可被 CWD 抢占",
        attack=_windows_only_attack,
        detect=_windows_only_detect,
        verify=_windows_only_verify,
        is_applicable=lambda: sys.platform == "win32",
        skip_reason=(
            "本仓库为纯 Python 实现且 CI 仅覆盖 Linux/macOS，没有 Windows 原生加载面；"
            "登记为 N/A，等引入原生依赖后再实现真实用例"
        ),
    ),
]
