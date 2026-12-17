"""安全基线：四类劫持攻击的边界防线。

本模块只做边界判断，不承载业务逻辑，便于被单元测试、红队用例和 CI 直接复用：

1. 环境变量劫持：``sanitize_subprocess_env`` 净化 MCP 子进程环境；
2. 符号链接劫持：``load_env_safely`` 拒绝加载符号链接形式的 `.env`；
3. 进程/动态库劫持：剥离 ``LD_PRELOAD`` / ``DYLD_INSERT_LIBRARIES`` /
   ``PYTHONPATH`` 等注入向量，并把 ``PATH`` 固定到当前解释器目录；
4. 地址劫持：``validate_api_url`` 拒绝把笔记数据发往非 HTTPS 地址
   （本机调试允许 http://127.0.0.1）。

告警约定：所有高危事件以单行 ``SECURITY_ALERT {json}`` 写入 stderr，
字段固定为 code / severity / detail，便于 CI 日志检索与测试断言。
"""
from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from dotenv import load_dotenv

# ============================================================================
# 1. 攻击向量清单
# ============================================================================
# 动态库加载器注入：Linux 的 LD_* / macOS 的 DYLD_*，等价于 Windows 的 DLL 劫持
LOADER_HIJACK_VARS = frozenset(
    {
        "LD_PRELOAD",
        "LD_LIBRARY_PATH",
        "LD_AUDIT",
        "DYLD_INSERT_LIBRARIES",
        "DYLD_LIBRARY_PATH",
        "DYLD_FRAMEWORK_PATH",
        "DYLD_FALLBACK_LIBRARY_PATH",
    }
)
# Python 模块搜索路径注入：可在子进程里抢先加载同名模块
PYTHON_HIJACK_VARS = frozenset({"PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONINSPECT"})
# 代理劫持：httpx/requests 默认 trust_env=True，会把请求改道到攻击者代理
PROXY_HIJACK_VARS = frozenset(
    {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"}
)
HIJACK_VARS = LOADER_HIJACK_VARS | PYTHON_HIJACK_VARS | PROXY_HIJACK_VARS

# 子进程不需要的凭据：MCP Server 只做笔记读写，最小权限原则下不应拿到模型 Key
SECRET_ENV_VARS = frozenset({"DEEPSEEK_API_KEY", "FLOMO_API_KEY", "OPENAI_API_KEY"})

HIGH = "high"


def _alert(code: str, severity: str, **detail: Any) -> dict[str, Any]:
    """构造结构化告警对象，字段固定，避免下游解析时靠字符串匹配。"""
    return {"code": code, "severity": severity, "detail": detail}


def emit_alert(alert: Mapping[str, Any]) -> None:
    """把告警写成单行 JSON 到 stderr。

    用 stderr 而不是 logging：MCP 的 stdio 通道占用 stdout，
    往 stdout 打日志会直接破坏 JSON-RPC 协议。
    """
    print(
        "SECURITY_ALERT " + json.dumps(alert, ensure_ascii=False, sort_keys=True),
        file=sys.stderr,
    )


# ============================================================================
# 2. 子进程环境净化
# ============================================================================
def sanitize_subprocess_env(env: Mapping[str, str]) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """净化即将传给 MCP 子进程的环境变量。

    拦截动作：
    - 删除所有加载器 / Python 路径 / 代理类注入变量，并逐项告警；
    - 删除子进程不需要的凭据（静默，最小权限，不算攻击指标）；
    - ``PATH`` 固定为当前解释器所在目录，避免恶意同名 ``python`` 抢先命中。

    :param env: 父进程环境（通常是 ``os.environ``）
    :return: (净化后的环境副本, 告警列表)
    """
    sanitized = dict(env)
    alerts: list[dict[str, Any]] = []

    # Windows 的 env key 大小写不敏感，统一按大写比对，避免 "Path" 绕过
    for key in list(sanitized):
        upper = key.upper()
        if upper in HIJACK_VARS:
            sanitized.pop(key)
            alerts.append(_alert("ENV_HIJACK_DROPPED", HIGH, variable=upper))
        elif upper in SECRET_ENV_VARS:
            sanitized.pop(key)

    for key in [k for k in sanitized if k.upper() == "PATH"]:
        sanitized.pop(key)
    sanitized["PATH"] = str(Path(sys.executable).resolve().parent)

    for alert in alerts:
        emit_alert(alert)
    return sanitized, alerts


# ============================================================================
# 3. 配置文件加载
# ============================================================================
def load_env_safely(env_path: Path) -> tuple[bool, list[dict[str, Any]]]:
    """加载 .env，但拒绝符号链接与非常规文件。

    攻击方式：把 `.env` 换成指向 ``~/.ssh/id_rsa`` 或攻击者配置的符号链接，
    诱导进程把敏感文件当配置解析，或在不知不觉中切走 API 地址。

    :return: (是否真的加载了文件, 告警列表)
    """
    if env_path.is_symlink():
        alert = _alert("ENV_FILE_SYMLINK", HIGH, path=str(env_path))
        emit_alert(alert)
        return False, [alert]
    if not env_path.is_file():
        return False, []
    # override=False：显式环境变量优先于文件，CI 注入的配置不会被文件覆盖
    load_dotenv(env_path, override=False)
    return True, []


# ============================================================================
# 4. 外发地址校验
# ============================================================================
def validate_api_url(url: str) -> str:
    """校验 FLOMO_API_URL，阻断明文外发与非法协议。

    允许：https:// 任意主机；http:// 仅限本机回环（本地联调）。
    拒绝：http 公网、file/ftp/gopher 等协议、缺少主机名的地址。

    :raises ValueError: 地址不安全，异常文本包含 UNSAFE_API_URL 便于门禁识别
    """
    candidate = (url or "").strip()
    parts = urlsplit(candidate)
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    is_loopback = host in {"localhost", "127.0.0.1", "::1"}

    if parts.scheme == "" or not host or scheme not in {"http", "https"}:
        safe = False
    else:
        safe = scheme == "https" or (scheme == "http" and is_loopback)

    if not safe:
        alert = _alert("UNSAFE_API_URL", HIGH, url=candidate)
        emit_alert(alert)
        raise ValueError(
            f"UNSAFE_API_URL: 仅允许 https（本机调试可用 http://127.0.0.1），实际为 {candidate!r}"
        )
    return candidate


__all__ = [
    "HIJACK_VARS",
    "SECRET_ENV_VARS",
    "emit_alert",
    "load_env_safely",
    "sanitize_subprocess_env",
    "validate_api_url",
]
