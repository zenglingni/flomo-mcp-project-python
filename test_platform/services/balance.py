"""模型账户余额查询与预检（真实模式专用）。

设计边界
--------
- 只在真实模式相关路径上使用：页面顶部展示 + 提交前预检；
- 结果缓存 60 秒，避免每次渲染都打外部接口；
- 查不到时返回 ``unknown`` 且**不阻断执行**——网络抖动不该让用户跑不了用例，
  真正不可用的判定只认两种确定结论：余额不足、未配置 Key。
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any

import httpx

CACHE_TTL_SECONDS = 60.0
TIMEOUT_SECONDS = 2.0

_lock = threading.Lock()
_cache: dict[str, Any] = {"at": 0.0, "value": None}

UNKNOWN: dict[str, Any] = {"state": "unknown", "available": False, "total": "", "currency": "", "error": None}


def _fetch() -> dict[str, Any]:
    """调用 /user/balance；任何异常都降级为 unknown，绝不向上抛。"""
    key = os.getenv("DEEPSEEK_API_KEY", "")
    if not key or key == "sk-xxx":
        return {
            "state": "nokey",
            "available": False,
            "total": "",
            "currency": "",
            "error": "未配置 DEEPSEEK_API_KEY",
        }
    base = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
    try:
        resp = httpx.get(
            f"{base}/user/balance",
            headers={"Authorization": f"Bearer {key}"},
            timeout=TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
        payload = resp.json()
    except Exception as exc:  # 网络/协议问题：降级，不阻断
        return {**UNKNOWN, "error": f"{type(exc).__name__}: {exc}"}

    infos = payload.get("balance_infos") or []
    first = infos[0] if infos else {}
    available = bool(payload.get("is_available"))
    return {
        "state": "ok" if available else "insufficient",
        "available": available,
        "total": str(first.get("total_balance", "")),
        "currency": str(first.get("currency", "")),
        "error": None,
    }


def get_balance(force: bool = False) -> dict[str, Any]:
    """取余额（带 60 秒缓存）。

    :param force: 忽略缓存，用于预检等需要准确结论的场景
    """
    with _lock:
        fresh = _cache["value"] is not None and (time.time() - _cache["at"]) < CACHE_TTL_SECONDS
        if fresh and not force:
            return _cache["value"]
        value = _fetch()
        _cache["at"] = time.time()
        _cache["value"] = value
        return value


def blocks_execution(balance: dict[str, Any]) -> bool:
    """只有确定性的两种结论才拦截：余额不足、未配置 Key。"""
    return balance.get("state") in {"insufficient", "nokey"}


def reset_cache() -> None:
    """测试用：清空缓存。"""
    with _lock:
        _cache["at"] = 0.0
        _cache["value"] = None


__all__ = ["blocks_execution", "get_balance", "reset_cache"]
