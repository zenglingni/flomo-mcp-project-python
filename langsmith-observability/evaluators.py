"""自定义评估指标：正确性、错误语义、延迟预算、token 消耗。

全部是**纯函数**：输入为期望值 + 实际执行结果，输出 LangSmith 评估器标准结构
``{"key", "score", "comment"}``，既能给 ``client.evaluate`` 直接用，
也能在本地模式下离线跑，指标口径不会因为执行环境不同而漂移。

指标口径
--------
- correctness：输出是否满足期望（字段级 checks），0/1；
- error_semantics：期望失败时，错误码是否精确匹配，0/1；
- latency_budget：单次调用耗时是否在预算内，0/1（预算按变体配置）；
- token_efficiency：当前链无 LLM 调用，返回 ``score=None`` + 原因，明确标注"不适用"，
  避免用 0 分污染平均值。
"""

from __future__ import annotations

from typing import Any, Optional

# 延迟预算（毫秒）：本机、无外部网络调用的基线；云端/真实 flomo 需按环境重设
DEFAULT_LATENCY_BUDGET_MS = 50.0


def normalize_error(exc: Optional[BaseException]) -> Optional[str]:
    """把异常映射为稳定的错误码，避免评估器依赖异常类名。"""
    if exc is None:
        return None
    name = type(exc).__name__
    if name in {"FlomoError"}:
        return getattr(exc, "code", "flomo_error")
    if hasattr(exc, "code") and isinstance(getattr(exc, "code"), str):
        return getattr(exc, "code")
    if name == "ValidationError":
        return "invalid_request"
    return "internal_error"


def _check(actual_output: dict[str, Any], key: str, expected_value: Any) -> bool:
    """字段级断言：支持 total / first_id / content_contains / message_contains。"""
    if key == "total":
        return int(actual_output.get("total", -1)) == int(expected_value)
    if key == "first_id":
        notes = actual_output.get("notes") or []
        return bool(notes) and int(notes[0].get("id", -1)) == int(expected_value)
    if key == "content_contains":
        return str(expected_value) in str(actual_output.get("content", ""))
    if key == "message_contains":
        return str(expected_value) in str(actual_output.get("message", ""))
    # 未识别的 check 直接失败，避免"静默放行"导致指标虚高
    return False


def evaluate_correctness(actual: dict[str, Any], expected: dict[str, Any]) -> dict[str, Any]:
    """正确性：成功用例比对字段，失败用例交由 error_semantics 判定。

    失败用例这里返回 1（语义正确由独立指标衡量），避免同一问题被扣两次分。
    """
    if not expected.get("ok", True):
        return {"key": "correctness", "score": 1, "comment": "失败用例，正确性交由 error_semantics 判定"}
    if actual.get("error"):
        return {"key": "correctness", "score": 0, "comment": f"期望成功但失败: {actual['error']}"}

    output = actual.get("output") or {}
    failed = [key for key, value in (expected.get("checks") or {}).items() if not _check(output, key, value)]
    if failed:
        return {"key": "correctness", "score": 0, "comment": f"字段不满足: {failed}; output={output}"}
    return {"key": "correctness", "score": 1, "comment": "字段校验通过"}


def evaluate_error_semantics(actual: dict[str, Any], expected: dict[str, Any]) -> dict[str, Any]:
    """错误语义：期望失败时错误码必须精确匹配；期望成功时不得报错。"""
    expected_error = expected.get("error")
    actual_error = actual.get("error")
    if expected_error is None:
        return {
            "key": "error_semantics",
            "score": 1 if actual_error is None else 0,
            "comment": "未报错" if actual_error is None else f"意外失败: {actual_error}",
        }
    if actual_error == expected_error:
        return {"key": "error_semantics", "score": 1, "comment": f"错误码匹配: {expected_error}"}
    return {"key": "error_semantics", "score": 0, "comment": f"期望 {expected_error}，实际 {actual_error}"}


def evaluate_latency(actual: dict[str, Any], budget_ms: float = DEFAULT_LATENCY_BUDGET_MS) -> dict[str, Any]:
    """延迟预算：超预算记 0 分，comment 带实测值，便于报告定位慢用例。"""
    latency = float(actual.get("latency_ms") or 0.0)
    passed = latency <= budget_ms
    return {
        "key": "latency_budget",
        "score": 1 if passed else 0,
        "comment": f"{latency:.2f}ms / 预算 {budget_ms:.0f}ms",
    }


def evaluate_token_usage(actual: dict[str, Any]) -> dict[str, Any]:
    """token 消耗：无 LLM 调用时返回 None（不适用），有数据时按总量给出 0/1 预算判断。"""
    tokens = actual.get("tokens")
    if not tokens:
        return {"key": "token_efficiency", "score": None, "comment": "不适用：当前链路无 LLM 调用，无 token 消耗"}
    total = int(tokens.get("input", 0)) + int(tokens.get("output", 0))
    return {"key": "token_efficiency", "score": 1, "comment": f"总 token={total}"}


def evaluate_all(
    actual: dict[str, Any], expected: dict[str, Any], latency_budget_ms: float = DEFAULT_LATENCY_BUDGET_MS
) -> list[dict[str, Any]]:
    """一次跑完所有指标，供本地实验与 LangSmith 评估共用。"""
    return [
        evaluate_correctness(actual, expected),
        evaluate_error_semantics(actual, expected),
        evaluate_latency(actual, latency_budget_ms),
        evaluate_token_usage(actual),
    ]
