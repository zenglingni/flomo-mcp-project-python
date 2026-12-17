"""DeepEval 自定义指标：对协议行为做确定性判定（零 LLM 调用）。

为什么不用 DeepEval 内置指标
---------------------------
内置指标（AnswerRelevancy / Faithfulness / ToolCorrectness…）都面向"自然语言回答质量"，
对"事件 id 是否连续""重试次数是否等于上限""404 是否触发重登"这类协议事实无法判定，
用 LLM 去判还引入不确定性与外部依赖（本项目 DeepSeek 额度受限时无法跑）。

因此这里按 DeepEval 的 `BaseMetric` 约定实现 6 个确定性指标：
它们直接解析执行器给出的结构化证据，做**独立复核**——
不直接相信 `passed` 字段，而是自己按规则重算，避免执行器一有 bug 就全盘放行。

指标与需求维度的对应
--------------------
| 指标 | 覆盖维度 |
| --- | --- |
| ConnectionLifecycleMetric | 连接建立与断开 |
| StreamIntegrityMetric | 流式数据传输完整性 |
| MultiplexMetric | 多路复用能力 |
| ErrorHandlingMetric | 异常场景处理（含边界） |
| RetryPolicyMetric | 超时与重试机制 |
| PerformanceMetric | 并发性能（延迟/吞吐/错误率） |

判定粒度说明：每条场景只由它所属类别的指标评审，其它指标返回"不适用"并记 1.0，
否则一条场景会被 6 个指标各判一次，通过率失去意义。
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Tuple

from deepeval.metrics import BaseMetric
from deepeval.test_case import LLMTestCase


class _TransportMetric(BaseMetric):
    """协议类指标的公共骨架。

    子类只需声明 `category` 并实现 `_verify`。
    不适用时返回 1.0 而不是 0.0：这是"没有可判的内容"，不是"判定失败"。
    """

    category: str = ""

    def __init__(self) -> None:
        self.threshold = 1.0
        self.include_reason = True
        self.async_mode = False
        self.strict_mode = False
        self.verbose_mode = False
        super().__init__()

    def measure(self, test_case: LLMTestCase, *args, **kwargs) -> float:
        try:
            payload = json.loads(test_case.actual_output or "{}")
        except json.JSONDecodeError:
            return self._record(0.0, "实际输出不是合法 JSON，无法复核协议证据")

        if payload.get("category") != self.category:
            return self._record(1.0, f"不适用：该场景属于 {payload.get('category')} 类别")

        try:
            ok, reason = self._verify(payload)
        except Exception as exc:  # noqa: BLE001 - 证据结构异常应判失败而不是让整批报错
            return self._record(0.0, f"复核时证据结构异常：{type(exc).__name__}: {exc}")

        return self._record(1.0 if ok else 0.0, reason)

    async def a_measure(self, test_case: LLMTestCase, *args, **kwargs) -> float:
        return self.measure(test_case)

    def _record(self, score: float, reason: str) -> float:
        self.score = score
        self.reason = reason
        self.success = score >= self.threshold
        return score

    def _verify(self, payload: Dict[str, Any]) -> Tuple[bool, str]:
        raise NotImplementedError


class ConnectionLifecycleMetric(_TransportMetric):
    """连接生命周期：握手产物、关闭语义、未握手防护、幂等关闭。"""

    category = "connection"

    @property
    def __name__(self) -> str:
        return "Connection Lifecycle"

    def _verify(self, payload: Dict[str, Any]) -> Tuple[bool, str]:
        scenario_id = payload.get("scenario_id")
        extra = payload.get("extra") or {}
        states = extra.get("states") or []

        if scenario_id == "CONN-01":
            ok = states[-1:] == ["connected"] and bool(extra.get("tools"))
            return ok, f"最终状态={states[-1:]}, 工具={extra.get('tools')}"

        if scenario_id == "CONN-02":
            # 关闭必须产生"服务端会话已销毁"的可观测后果，否则只是本地改了状态
            ok = states == ["connected", "closed"] and extra.get("post_close_status") == 404
            return ok, f"状态序列={states}, 关闭后调用={extra.get('post_close_status')}"

        if scenario_id == "CONN-03":
            ok = extra.get("raised") == "RuntimeError" and extra.get("requests") == 0
            return ok, f"异常={extra.get('raised')}, 网络请求={extra.get('requests')}"

        if scenario_id == "CONN-04":
            ok = not extra.get("errors") and states[-1:] == ["closed"]
            return ok, f"重复关闭异常={extra.get('errors')}, 状态={states[-1:]}"

        return False, f"未定义的连接场景：{scenario_id}"


class StreamIntegrityMetric(_TransportMetric):
    """流式完整性：进度块齐全、事件 id 连续（续传前提）、越界参数不启动流。"""

    category = "streaming"

    @property
    def __name__(self) -> str:
        return "Stream Integrity"

    @staticmethod
    def _contiguous(event_ids: List[int]) -> bool:
        """事件 id 必须严格连续递增。

        空洞意味着有事件被丢弃，客户端据此续传时会漏数据；
        重复则说明 ID 分配不是单调的，续传会重复投递。
        """
        return all(b == a + 1 for a, b in zip(event_ids, event_ids[1:]))

    def _verify(self, payload: Dict[str, Any]) -> Tuple[bool, str]:
        scenario_id = payload.get("scenario_id")
        extra = payload.get("extra") or {}

        if scenario_id == "STREAM-01":
            ok = (
                extra.get("steps") == [1, 2, 3]
                and extra.get("final_steps") == 3
                and self._contiguous(extra.get("event_ids") or [])
            )
            return ok, f"进度={extra.get('steps')}, 事件id={extra.get('event_ids')}"

        if scenario_id == "STREAM-02":
            ok = (
                extra.get("steps_count") == 50
                and extra.get("final_steps") == 50
                and self._contiguous(extra.get("event_ids") or [])
            )
            return ok, f"块数={extra.get('steps_count')}, 最终={extra.get('final_steps')}"

        if scenario_id == "STREAM-03":
            # 越界参数必须在"流开始之前"拒绝：响应是 JSON，而不是已经发了一半的 SSE
            ok = extra.get("codes") == [-32602, -32602] and all(
                "json" in item for item in (extra.get("content_types") or [])
            )
            return ok, f"错误码={extra.get('codes')}, 响应类型={extra.get('content_types')}"

        return False, f"未定义的流式场景：{scenario_id}"


class MultiplexMetric(_TransportMetric):
    """多路复用：会话隔离与请求 id 匹配，均要求零错误、结果与输入一一对应。"""

    category = "multiplex"

    @property
    def __name__(self) -> str:
        return "Multiplex Isolation"

    def _verify(self, payload: Dict[str, Any]) -> Tuple[bool, str]:
        scenario_id = payload.get("scenario_id")
        extra = payload.get("extra") or {}
        results = extra.get("results") or []
        errors = extra.get("errors") or []
        expected_prefix = "mux-" if scenario_id == "MUX-01" else "same-"

        if not results or errors:
            return False, f"结果={len(results)} 条, 错误={errors}"

        # 每个结果必须唯一对应一个输入：重复说明响应被串写到了别的请求上
        unique = len(set(results)) == len(results) == 5
        prefixed = all(str(item).startswith(expected_prefix) for item in results)

        if scenario_id == "MUX-01":
            ok = unique and prefixed and bool(extra.get("sessions_unique"))
            return ok, f"唯一={unique}, 会话唯一={extra.get('sessions_unique')}, 前缀正确={prefixed}"

        if scenario_id == "MUX-02":
            return unique and prefixed, f"唯一={unique}, 前缀正确={prefixed}, 错误={errors}"

        return False, f"未定义的复用场景：{scenario_id}"


class ErrorHandlingMetric(_TransportMetric):
    """异常处理：错误码必须落在协议规定的档位上，且失败方式对客户端可解释。"""

    category = "error"

    @property
    def __name__(self) -> str:
        return "Error Handling"

    def _verify(self, payload: Dict[str, Any]) -> Tuple[bool, str]:
        scenario_id = payload.get("scenario_id")
        extra = payload.get("extra") or {}

        if scenario_id == "ERR-01":
            ok = extra.get("status") == 400 and extra.get("code") == -32700
            return ok, f"HTTP={extra.get('status')}, 错误码={extra.get('code')}"

        if scenario_id in {"ERR-02", "ERR-03", "ERR-04"}:
            expected = {"ERR-02": -32601, "ERR-03": -32602, "ERR-04": -32602}[scenario_id]
            ok = extra.get("code") == expected
            return ok, f"错误码={extra.get('code')}（期望 {expected}）"

        if scenario_id == "ERR-05":
            ok = extra.get("status") == 406
            return ok, f"HTTP={extra.get('status')}（期望 406）"

        if scenario_id == "ERR-06":
            ok = (
                extra.get("batch_size") == 2 and extra.get("stream_code") == -32600 and extra.get("empty_status") == 400
            )
            return (
                ok,
                f"批量={extra.get('batch_size')}, 流式码={extra.get('stream_code')}, 空批量={extra.get('empty_status')}",
            )

        if scenario_id == "ERR-07":
            ok = extra.get("no_session") == 400 and extra.get("fake") == 404
            return ok, f"无会话={extra.get('no_session')}, 伪造会话={extra.get('fake')}"

        if scenario_id == "ERR-08":
            # 非法续传头应被降级处理：建流成功且不回放任何历史（因为没有可信断点）
            ok = extra.get("status") == 200 and extra.get("replayed") == []
            return ok, f"建流={extra.get('status')}, 回放={extra.get('replayed')}"

        if scenario_id == "ERR-09":
            raised = str(extra.get("raised") or "")
            ok = "SSE" in raised and (extra.get("notifications") or 0) >= 2
            return ok, f"异常={raised}, 收集通知={extra.get('notifications')}"

        return False, f"未定义的异常场景：{scenario_id}"


class RetryPolicyMetric(_TransportMetric):
    """重试策略：该重试的重试到上限，不该重试的一次都不多做，会话失效要能自愈。"""

    category = "retry"

    @property
    def __name__(self) -> str:
        return "Retry Policy"

    def _verify(self, payload: Dict[str, Any]) -> Tuple[bool, str]:
        scenario_id = payload.get("scenario_id")
        extra = payload.get("extra") or {}

        if scenario_id == "RETRY-01":
            ok = (
                extra.get("raised") == "TransportError"
                and extra.get("retries") == extra.get("max_retries")
                and (extra.get("states") or [])[-1:] == ["new"]
            )
            return ok, f"重试={extra.get('retries')}/{extra.get('max_retries')}, 状态={extra.get('states')}"

        if scenario_id == "RETRY-02":
            # 增量至少 3 次请求才说明"失败 → 重新握手 → 重放"三步都发生了
            ok = bool(extra.get("session_changed")) and (extra.get("requests_delta") or 0) >= 3
            return ok, f"会话更换={extra.get('session_changed')}, 请求增量={extra.get('requests_delta')}"

        if scenario_id == "RETRY-03":
            ok = extra.get("retries") == 1 and extra.get("result") == {"ok": True} and not extra.get("error")
            return ok, f"重试={extra.get('retries')}, 结果={extra.get('result')}"

        if scenario_id == "RETRY-04":
            # 400 属于确定性错误：必须只打一次、且错误码可解释
            ok = extra.get("retries") == 0 and extra.get("hits") == 1 and extra.get("code") == -32600
            return ok, f"重试={extra.get('retries')}, 请求次数={extra.get('hits')}, 码={extra.get('code')}"

        return False, f"未定义的重试场景：{scenario_id}"


class PerformanceMetric(_TransportMetric):
    """并发性能：零错误 + 吞吐下限 + 单请求延迟上限。

    阈值来源：本机 10 路并发实测吞吐约 40-60 req/s、单请求 20-200ms。
    下限取 5 req/s、上限取 3000ms，给慢速 CI 容器留足余量，
    使指标只对"数量级退化"报警，不对正常抖动误报。
    """

    category = "performance"

    def __init__(self, min_throughput: float = 5.0, max_worst_ms: float = 3000.0) -> None:
        super().__init__()
        self.min_throughput = min_throughput
        self.max_worst_ms = max_worst_ms

    @property
    def __name__(self) -> str:
        return "Performance Budget"

    def _verify(self, payload: Dict[str, Any]) -> Tuple[bool, str]:
        extra = payload.get("extra") or {}
        latencies = extra.get("latencies_ms") or []
        throughput = float(extra.get("throughput_rps") or 0.0)
        worst = float(extra.get("worst_ms") or 0.0)
        errors = extra.get("errors") or []

        ok = not errors and len(latencies) == 10 and throughput >= self.min_throughput and worst <= self.max_worst_ms
        return (
            ok,
            f"吞吐={throughput:.1f} req/s（下限 {self.min_throughput}）, 最慢={worst:.0f}ms（上限 {self.max_worst_ms:.0f}）",
        )


def build_metrics() -> List[BaseMetric]:
    """构造全部指标。

    顺序固定：报告里的列顺序与之一致，便于跨次对比。
    """
    return [
        ConnectionLifecycleMetric(),
        StreamIntegrityMetric(),
        MultiplexMetric(),
        ErrorHandlingMetric(),
        RetryPolicyMetric(),
        PerformanceMetric(),
    ]


# ============================================================================
# 判别力自检
# ============================================================================
def _case(scenario_id: str, category: str, extra: Dict[str, Any]) -> LLMTestCase:
    """构造合成用例，仅用于自检指标是否能识别坏结果。"""
    payload = {"scenario_id": scenario_id, "category": category, "passed": True, "detail": "", "extra": extra}
    return LLMTestCase(input=scenario_id, actual_output=json.dumps(payload, ensure_ascii=False))


def self_check() -> List[Dict[str, Any]]:
    """用 known-good / known-bad 验证"指标真的有判别力"。

    只验证通过率而不验证指标本身，是测试体系最常见的自欺：
    指标若恒返回 1.0，全部场景都会"通过"。这里对每个指标注入一个坏样本，
    要求它必须判 0；同时给一个好样本，要求必须判 1。
    """
    checks: List[Dict[str, Any]] = []

    def run(metric: BaseMetric, case: LLMTestCase, expect: float, label: str) -> None:
        score = metric.measure(case)
        checks.append(
            {
                "metric": metric.__name__,
                "case": label,
                "expected": expect,
                "actual": score,
                "ok": score == expect,
                "reason": metric.reason,
            }
        )

    connection = ConnectionLifecycleMetric()
    run(connection, _case("CONN-01", "connection", {"states": ["connected"], "tools": ["echo"]}), 1.0, "合法握手")
    run(
        connection,
        _case("CONN-02", "connection", {"states": ["connected"], "post_close_status": 200}),
        0.0,
        "关闭未生效",
    )

    streaming = StreamIntegrityMetric()
    run(
        streaming,
        _case("STREAM-01", "streaming", {"steps": [1, 2, 3], "final_steps": 3, "event_ids": [1, 3, 4]}),
        0.0,
        "事件 id 有空洞",
    )
    run(
        streaming,
        _case("STREAM-01", "streaming", {"steps": [1, 2, 3], "final_steps": 3, "event_ids": [1, 2, 3, 4]}),
        1.0,
        "事件 id 连续",
    )

    multiplex = MultiplexMetric()
    run(
        multiplex,
        _case("MUX-01", "multiplex", {"results": ["mux-0", "mux-0"], "errors": [], "sessions_unique": True}),
        0.0,
        "响应重复（串写）",
    )

    error = ErrorHandlingMetric()
    run(error, _case("ERR-02", "error", {"code": -32603}), 0.0, "错误码档位不对")

    retry = RetryPolicyMetric()
    run(retry, _case("RETRY-04", "retry", {"retries": 3, "hits": 4, "code": -32600}), 0.0, "4xx 被重试")

    perf = PerformanceMetric()
    run(
        perf,
        _case(
            "PERF-01", "performance", {"latencies_ms": [1] * 10, "throughput_rps": 1.0, "worst_ms": 10.0, "errors": []}
        ),
        0.0,
        "吞吐低于下限",
    )

    return checks
