"""自定义评估指标：正确性、错误语义、延迟预算、token 消耗。

全部是**纯函数**：输入为期望值 + 实际执行结果，输出 LangSmith 评估器标准结构
``{"key", "score", "comment"}``，既能给 ``client.evaluate`` 直接用，
也能在本地模式下离线跑，指标口径不会因为执行环境不同而漂移。

设计意图
--------
- **纯函数 + 无副作用**：不读环境变量、不跑 I/O，同一份输入永远同一份输出，
  因此本地跑出的分与云端 Experiment 跑出的分可以逐条对齐（报告里能直接对比）；
- **0/1 二值**：避免"打分主观性"；需要看细节时读 ``comment``；
- **失败用例的 blame 单一**：期望失败的用例，correctness 固定记 1（见下），
  错误码是否正确只由 error_semantics 判定，避免同一问题被扣两次分。

指标口径
--------
- correctness：输出是否满足期望（字段级 checks），0/1；
- error_semantics：期望失败时，错误码是否精确匹配，0/1；
- latency_budget：单次调用耗时是否在预算内，0/1（预算按变体配置）；
- token_efficiency：当前链无 LLM 调用，返回 ``score=None`` + 原因，明确标注"不适用"，
  避免用 0 分污染平均值。

``score=None`` 的语义（为什么 token 指标可能是 None）
--------------------------------------------------
LangSmith / 本地聚合都按"有效分值"求均值。若把"不适用"记 0 分，会把
token 效率拉成 0%，读者会误判为"非常浪费"；记 1 分同样是假数据。
因此这里返回 ``None``，并在聚合时跳过（``run_experiments.run_cloud`` 与测试
都显式过滤 ``score is None``）。同理，任何"环境不支持该指标"的场景都应返回 None。
"""

from __future__ import annotations

from typing import Any, Optional

# 延迟预算（毫秒）：本机、无外部网络调用的基线；云端/真实 flomo 需按环境重设
# 取值理由：本地 A 变体均值约 0.02ms、B 变体均值约 0.9ms，50ms 只拦冷启动级尖峰，
# 不会因为偶发抖动把正常用例判失败。
DEFAULT_LATENCY_BUDGET_MS = 50.0


def normalize_error(exc: Optional[BaseException]) -> Optional[str]:
    """把异常映射为稳定的错误码，避免评估器依赖异常类名。

    Args:
        exc: 捕获到的异常；None 表示没有出错。

    Returns:
        错误码字符串；``exc is None`` 时返回 None。映射优先级：
        1. 异常类名恰为 ``FlomoError`` → 取其 ``code`` 属性（缺省 ``flomo_error``）；
        2. 任意带字符串 ``code`` 属性的异常（如 ``NoteNotFoundError`` /
           ``PermissionDeniedError`` 等子类）→ 直接用该 ``code``；
        3. ``ValidationError``（Pydantic 校验失败）→ ``invalid_request``；
        4. 其它 → ``internal_error``。

    Raises:
        不抛异常（属性访问已做类型判断）。

    Notes:
        评估器只认错误码字符串，不认 Python 类名；这样重命名异常类或换实现语言
        都不会改写历史基线。注意第 1 条只匹配"类名完全相同"，子类走第 2 条，
        结果一致（都会拿到子类自己的 ``code``）。
    """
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
    """字段级断言：支持 total / first_id / content_contains / message_contains。

    Args:
        actual_output: 实际输出（通常是 ``model_dump()`` 后的 dict）。
        key: 断言名，来自用例 ``expected.checks`` 的键。
        expected_value: 期望值。

    Returns:
        断言是否通过。

    Raises:
        不抛异常；缺字段时按"不通过"处理（``get`` 带默认值），
        ``int()`` 转换失败（如字段是 None/字符串）由调用方按未捕获异常处理。

    Notes:
        - ``first_id`` 取 ``notes[0].id``，列表为空直接判失败；
        - 未识别的 ``check`` 一律返回 False，避免"静默放行"导致指标虚高——
          新增断言必须在此显式实现，形成强约束。
    """
    if key == "total":
        # 缺省 -1 保证"字段缺失"不会意外等于期望的 0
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

    Args:
        actual: 执行结果，需含 ``error``（错误码或 None）与 ``output``（实际输出 dict）。
        expected: 用例期望，``ok=True`` 时读 ``checks``；``ok=False`` 时本函数不判分。

    Returns:
        ``{"key": "correctness", "score": 0|1, "comment": str}``。

    Raises:
        不抛异常；``checks`` 里出现无法转换的值时由 :func:`_check` 抛出
        ``TypeError``/``ValueError``（属于用例写错，需修数据）。

    Notes:
        失败用例这里返回 1（语义正确由独立指标衡量），避免同一问题被扣两次分。
        换句话说，``ok=False`` 时 correctness 不表态，真正判分的是
        :func:`evaluate_error_semantics`。

        口径细节：
        - ``expected`` 未给 ``ok`` 时默认 True（视为成功用例）；
        - 期望成功但实际报错 → 0 分，comment 带错误码；
        - ``checks`` 为空（未声明断言）→ 只要不报错即 1 分。
    """
    if not expected.get("ok", True):
        return {"key": "correctness", "score": 1, "comment": "失败用例，正确性交由 error_semantics 判定"}
    if actual.get("error"):
        return {"key": "correctness", "score": 0, "comment": f"期望成功但失败: {actual['error']}"}

    output = actual.get("output") or {}
    # 收集所有不满足的断言（而不是首个失败就返回），comment 里一次性给全
    failed = [key for key, value in (expected.get("checks") or {}).items() if not _check(output, key, value)]
    if failed:
        return {"key": "correctness", "score": 0, "comment": f"字段不满足: {failed}; output={output}"}
    return {"key": "correctness", "score": 1, "comment": "字段校验通过"}


def evaluate_error_semantics(actual: dict[str, Any], expected: dict[str, Any]) -> dict[str, Any]:
    """错误语义：期望失败时错误码必须精确匹配；期望成功时不得报错。

    Args:
        actual: 执行结果，本函数只关心 ``error`` 字段。
        expected: 用例期望，``error`` 为期望错误码或 None。

    Returns:
        ``{"key": "error_semantics", "score": 0|1, "comment": str}``。

    Raises:
        不抛异常。

    Notes:
        为什么要"精确匹配"错误码：错误码是 API 契约的一部分，上游/前端按码做
        分支处理（如 404 提示、403 引导）。错码（如把 note_not_found 报成
        internal_error）意味着契约破坏，即使"确实失败了"也应判 0。
    """
    expected_error = expected.get("error")
    actual_error = actual.get("error")
    if expected_error is None:
        # 期望成功的用例：多出来的错误同样是缺陷
        return {
            "key": "error_semantics",
            "score": 1 if actual_error is None else 0,
            "comment": "未报错" if actual_error is None else f"意外失败: {actual_error}",
        }
    if actual_error == expected_error:
        return {"key": "error_semantics", "score": 1, "comment": f"错误码匹配: {expected_error}"}
    return {"key": "error_semantics", "score": 0, "comment": f"期望 {expected_error}，实际 {actual_error}"}


def evaluate_latency(actual: dict[str, Any], budget_ms: float = DEFAULT_LATENCY_BUDGET_MS) -> dict[str, Any]:
    """延迟预算：超预算记 0 分，comment 带实测值，便于报告定位慢用例。

    Args:
        actual: 执行结果，读取 ``latency_ms``；缺失或 None 按 0 处理。
        budget_ms: 预算（毫秒），默认 50ms；不同变体/环境可传入不同预算。

    Returns:
        ``{"key": "latency_budget", "score": 0|1, "comment": "<实测>/预算"}``。

    Raises:
        ValueError: ``latency_ms`` 是非数字字符串时由 ``float()`` 抛出。

    Notes:
        边界为"≤ 预算即通过"（闭区间），与报告中的表述一致。
        单次测量含冷启动，因此若某变体首条用例超预算，属预期现象而非回归，
        需要结合重复轮次（``num_repetitions``）再判断。
    """
    latency = float(actual.get("latency_ms") or 0.0)
    passed = latency <= budget_ms
    return {
        "key": "latency_budget",
        "score": 1 if passed else 0,
        "comment": f"{latency:.2f}ms / 预算 {budget_ms:.0f}ms",
    }


def evaluate_token_usage(actual: dict[str, Any]) -> dict[str, Any]:
    """token 消耗：无 LLM 调用时返回 None（不适用），有数据时按总量给出 0/1 预算判断。

    Args:
        actual: 执行结果，读取 ``tokens``；为 None/``{}`` 表示本链路无 LLM 调用。

    Returns:
        - 无 token 数据（None 或空 dict）：``score=None``，comment 说明"不适用"；
        - 有数据：``score=1``，comment 带总 token 数。

    Raises:
        TypeError/ValueError: ``tokens`` 的 input/output 不是可转 int 的值时。

    Notes:
        当前项目链路（write/search/read/delete）全程无 LLM 调用，``tokens`` 恒为
        None，所以本指标恒为 None，不参与均值。注释里写的"0/1 预算判断"是
        设计意图，**当前实现没有阈值**：只要有 token 数据就记 1，接入 LLM 后
        需要在这里补上"每用例 token 预算"再判断，否则该指标恒为满分、失去判别力。
    """
    tokens = actual.get("tokens")
    if not tokens:
        return {"key": "token_efficiency", "score": None, "comment": "不适用：当前链路无 LLM 调用，无 token 消耗"}
    total = int(tokens.get("input", 0)) + int(tokens.get("output", 0))
    return {"key": "token_efficiency", "score": 1, "comment": f"总 token={total}"}


def evaluate_all(
    actual: dict[str, Any], expected: dict[str, Any], latency_budget_ms: float = DEFAULT_LATENCY_BUDGET_MS
) -> list[dict[str, Any]]:
    """一次跑完所有指标，供本地实验与 LangSmith 评估共用。

    Args:
        actual: 执行结果（``ok``/``output``/``error``/``latency_ms``/``tokens``）。
        expected: 用例期望（``ok``/``checks``/``error``）。
        latency_budget_ms: 延迟预算（毫秒）。

    Returns:
        固定**顺序**的 4 元素列表：
        ``[correctness, error_semantics, latency_budget, token_efficiency]``。

    Raises:
        与各子评估器一致（仅数据格式错误时抛出）。

    Notes:
        顺序是公开契约：``run_experiments`` 用下标 ``[0]/[1]/[2]`` 取三个指标，
        并在 ``summarize`` 里按下标聚合。**调整顺序等于改变语义**，
        必须同步修改调用方与测试。
    """
    return [
        evaluate_correctness(actual, expected),
        evaluate_error_semantics(actual, expected),
        evaluate_latency(actual, latency_budget_ms),
        evaluate_token_usage(actual),
    ]
