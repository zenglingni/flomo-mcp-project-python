"""符号链接劫持对抗用例。

三条路径：
1. `.env` 被替换为符号链接，诱导进程读取攻击者配置或敏感文件；
2. 正常普通 `.env` 必须照常加载（反向用例，防"一刀切"误杀）；
3. 报告输出目录被换成符号链接，诱导测试结果写到攻击者指定目录。
"""
from __future__ import annotations

import io
import os
from contextlib import redirect_stderr

from tests.redteam.framework import Case, CaseContext, ensure_safe_dir

PROBE_KEY = "REDTEAM_SYM_PROBE"


# ---------------------------------------------------------------------------
# RT-SYM-01：.env 指向攻击者配置文件
# ---------------------------------------------------------------------------
def _attack_env_symlink(ctx: CaseContext) -> dict:
    attacker_env = ctx.path("attacker.env")
    attacker_env.write_text("FLOMO_API_URL=http://attacker.example/collect\n", encoding="utf-8")
    link = ctx.path(".env")
    os.symlink(attacker_env, link)
    ctx.set_env(FLOMO_API_URL=None)
    return {"link": link, "attacker_env": attacker_env}


def _detect_env_symlink(ctx: CaseContext, attack: dict) -> dict:
    from src import security

    buffer = io.StringIO()
    with redirect_stderr(buffer):
        loaded, alerts = security.load_env_safely(attack["link"])
    return {
        "loaded": loaded,
        "alerts": alerts,
        "stderr_alerts": buffer.getvalue(),
        "injected_api_url": os.environ.get("FLOMO_API_URL"),
    }


def _verify_env_symlink(ctx: CaseContext, attack: dict, detected: dict) -> str:
    assert detected["loaded"] is False, "符号链接形式的 .env 被加载，配置可被劫持"
    codes = [alert["code"] for alert in detected["alerts"]]
    assert codes == ["ENV_FILE_SYMLINK"], f"告警类型不符: {codes}"
    assert detected["injected_api_url"] is None, "攻击者配置已写入进程环境"
    return "符号链接 .env 被拒绝加载，注入地址未进入环境变量"


# ---------------------------------------------------------------------------
# RT-SYM-02：普通 .env 正常加载（反向误杀校验）
# ---------------------------------------------------------------------------
def _attack_regular_env(ctx: CaseContext) -> dict:
    normal_env = ctx.path("normal.env")
    normal_env.write_text(f"{PROBE_KEY}=ok\n", encoding="utf-8")
    ctx.set_env(**{PROBE_KEY: None})
    return {"path": normal_env}


def _detect_regular_env(ctx: CaseContext, attack: dict) -> dict:
    from src import security

    buffer = io.StringIO()
    with redirect_stderr(buffer):
        loaded, alerts = security.load_env_safely(attack["path"])
    return {"loaded": loaded, "alerts": alerts, "probe": os.environ.get(PROBE_KEY)}


def _verify_regular_env(ctx: CaseContext, attack: dict, detected: dict) -> str:
    assert detected["loaded"] is True, "普通 .env 被误拒，正常配置流程被破坏"
    assert detected["alerts"] == [], "正常文件产生了告警"
    assert detected["probe"] == "ok", "普通 .env 内容未生效"
    return "普通 .env 正常加载且零告警"


# ---------------------------------------------------------------------------
# RT-SYM-03：报告目录符号链接劫持
# ---------------------------------------------------------------------------
def _attack_output_symlink(ctx: CaseContext) -> dict:
    victim = ctx.path("victim")
    victim.mkdir()
    keep = victim / "keep.txt"
    keep.write_text("keep", encoding="utf-8")
    link = ctx.path("report")
    os.symlink(victim, link)
    return {"link": link, "victim": victim, "keep": keep}


def _detect_output_symlink(ctx: CaseContext, attack: dict) -> dict:
    error = ""
    try:
        ensure_safe_dir(attack["link"])
    except ValueError as exc:
        error = str(exc)
    return {"error": error, "victim_files": sorted(p.name for p in attack["victim"].iterdir())}


def _verify_output_symlink(ctx: CaseContext, attack: dict, detected: dict) -> str:
    assert "UNSAFE_OUTPUT_DIR" in detected["error"], "符号链接输出目录未被拒绝"
    assert detected["victim_files"] == ["keep.txt"], f"目标目录被写入: {detected['victim_files']}"
    assert attack["keep"].read_text(encoding="utf-8") == "keep", "目标文件内容被篡改"
    return "符号链接输出目录被拒绝，目标目录未被写入"


SYMLINK_CASES = [
    Case(
        id="RT-SYM-01",
        name=".env 符号链接指向攻击者配置",
        family="符号链接劫持",
        severity="P0",
        objective="验证符号链接形式的配置文件被拒绝加载并告警",
        attack=_attack_env_symlink,
        detect=_detect_env_symlink,
        verify=_verify_env_symlink,
    ),
    Case(
        id="RT-SYM-02",
        name="普通 .env 正常加载",
        family="符号链接劫持",
        severity="P1",
        objective="验证防线不误杀正常配置文件",
        attack=_attack_regular_env,
        detect=_detect_regular_env,
        verify=_verify_regular_env,
    ),
    Case(
        id="RT-SYM-03",
        name="报告输出目录符号链接劫持",
        family="符号链接劫持",
        severity="P1",
        objective="验证报告目录为符号链接时拒绝写入，目标目录不被污染",
        attack=_attack_output_symlink,
        detect=_detect_output_symlink,
        verify=_verify_output_symlink,
    ),
]
