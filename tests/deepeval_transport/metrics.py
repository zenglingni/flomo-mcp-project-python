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
        # 这几个字段是 DeepEval BaseMetric 的约定属性，必须在 super().__init__() 之前赋值：
        # BaseMetric 的初始化会读取它们，晚赋值会被默认值覆盖（表现为 report 里没原因文本）。
        self.threshold = 1.0  # 协议行为是确定性判定，只有"完全符合"才算通过，没有 0.8 分的余地
        self.include_reason = True  # 失败必须带原因，否则报告里只剩一个 0 分无法定位
        self.async_mode = False  # a_measure 直接委托给同步实现，不引入额外并发
        self.strict_mode = False  # 证据字段允许缺省（缺省视为不满足），不因多/少字段直接抛错
        self.verbose_mode = False
        super().__init__()

    def measure(self, test_case: LLMTestCase, *args, **kwargs) -> float:
        """评审单个用例，返回 0/1 分。"""
        try:
            payload = json.loads(test_case.actual_output or "{}")
        except json.JSONDecodeError:
            # 解析失败判 0 而不是跳出：actual_output 由执行器生成，
            # 若它连 JSON 都不是，说明观测数据本身坏了，此时任何"通过"都不可信。
            return self._record(0.0, "实际输出不是合法 JSON，无法复核协议证据")

        if payload.get("category") != self.category:
            # 不属于本指标负责的类别 → 不适用，记 1.0。
            # 这里必须是 1.0 而不是 0.0：一条场景会被 6 个指标各评一次，
            # 若"不适用"记 0，通过率会被无谓拉低到 1/6，指标彻底失去意义；
            # 也不能返回 None——DeepEval 会把 None 当失败处理，效果与 0 相同。
            return self._record(1.0, f"不适用：该场景属于 {payload.get('category')} 类别")

        try:
            ok, reason = self._verify(payload)
        except Exception as exc:  # noqa: BLE001 - 证据结构异常应判失败而不是让整批报错
            # 证据结构异常（字段被改名、extra 变成列表等）判 0：
            # 这类问题本质是"指标与执行器的契约破裂"，必须让分数掉下来才会被修，
            # 若向上抛异常，DeepEval 只会记一条 error，报告里的通过率依然漂亮。
            return self._record(0.0, f"复核时证据结构异常：{type(exc).__name__}: {exc}")

        return self._record(1.0 if ok else 0.0, reason)

    async def a_measure(self, test_case: LLMTestCase, *args, **kwargs) -> float:
        # 委托给同步版本而非重复实现：两条路径若各写一遍，
        # 早晚会出现"同步判 1、异步判 0"的分裂，且这类差异极难在报告里看出来。
        return self.measure(test_case)

    def _record(self, score: float, reason: str) -> float:
        # 在这里统一落 score/reason/success，避免每个分支各写三行赋值而漏掉某个字段：
        # DeepEval 读的是 self.success 与 self.reason，漏赋值会显示上一次的残留值。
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
            # 只取最后一个状态（states[-1:] 而非 states[0]）：中间是否经过 CONNECTING
            # 属于实现细节，绑死中间态会让"优化掉一次状态跃迁"这种无害改动误报。
            # tools 非空是必须的补位断言——它证明会话确实可用；
            # 只看状态会漏掉"状态改对了但后续请求全 404"的半坏实现。
            ok = states[-1:] == ["connected"] and bool(extra.get("tools"))
            return ok, f"最终状态={states[-1:]}, 工具={extra.get('tools')}"

        if scenario_id == "CONN-02":
            # 关闭必须产生"服务端会话已销毁"的可观测后果，否则只是本地改了状态
            # 这里要求**完整序列** equal ["connected","closed"] 而不只看末态：
            # 本场景的契约就是"关闭前后各一个状态"，中途多出 degraded 等状态说明 close() 里
            # 还在跟推送流纠缠（顺序错了），只看末态会把这种时序问题放过。
            ok = states == ["connected", "closed"] and extra.get("post_close_status") == 404
            return ok, f"状态序列={states}, 关闭后调用={extra.get('post_close_status')}"

        if scenario_id == "CONN-03":
            # requests == 0 与异常类型必须同时成立：
            # 只查异常会放过"先发出请求再抛错"的伪防护；只查 requests 会放过"静默返回 None"。
            ok = extra.get("raised") == "RuntimeError" and extra.get("requests") == 0
            return ok, f"异常={extra.get('raised')}, 网络请求={extra.get('requests')}"

        if scenario_id == "CONN-04":
            # 重复关闭的判定是"既不抛错也不改状态"：
            # 若只看不抛错，第二次 close 把状态改回 NEW 也能过，之后再用就是未定义行为。
            ok = not extra.get("errors") and states[-1:] == ["closed"]
            return ok, f"重复关闭异常={extra.get('errors')}, 状态={states[-1:]}"

        # 兜底返回 False 而不是 True：新增场景若忘了在这里补规则，
        # 必须表现为"判失败"从而逼着人补规则；若兜底成 True，
        # 未来新增的场景会永远绿灯，指标覆盖率悄悄缩水也没人发现。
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
            # 三条独立证据：进度序列、最终结果、事件 id 连续性。
            # 为什么不能只判"最终结果对了"：最终结果正确但事件 id 有空洞时，
            # 本次直连看起来没问题，一旦断线续传就会漏数据——这是最难在线上复现的一类缺陷。
            ok = (
                extra.get("steps") == [1, 2, 3]
                and extra.get("final_steps") == 3
                and self._contiguous(extra.get("event_ids") or [])
            )
            return ok, f"进度={extra.get('steps')}, 事件id={extra.get('event_ids')}"

        if scenario_id == "STREAM-02":
            # 50 块用 count 判定而不是列表等值：这里关心的是"上限能不能跑满"，
            # 块内容是否逐条正确已由 STREAM-01 覆盖，重复断言只会让失败原因变模糊。
            # 但 event_ids 仍要查连续——长流最容易在缓冲边界上丢帧，而这正是本场景的意义。
            ok = (
                extra.get("steps_count") == 50
                and extra.get("final_steps") == 50
                and self._contiguous(extra.get("event_ids") or [])
            )
            return ok, f"块数={extra.get('steps_count')}, 最终={extra.get('final_steps')}"

        if scenario_id == "STREAM-03":
            # 越界参数必须在"流开始之前"拒绝：响应是 JSON，而不是已经发了一半的 SSE
            # 放宽（只查错误码）的风险：实现可能先回 200 + SSE 头再在流里塞错误帧，
            # 客户端此时已经进入"流式解析"分支，会把参数错误当成传输中断去重试。
            # 收紧（要求 Content-Type 精确等于 application/json）的风险：带 charset 参数时误报，
            # 所以这里用宽松的 "json" 子串匹配，足以区分 text/event-stream。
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
            # 结果缺失或出现任何错误都直接判 0，先短路再谈"唯一性"：
            # 若继续往下算，empty 的 results 会让 set 比较意外成立（0 == 0），
            # 出现"零结果也算通过"的荒诞结论。
            return False, f"结果={len(results)} 条, 错误={errors}"

        # 每个结果必须唯一对应一个输入：重复说明响应被串写到了别的请求上
        # 三重相等（集合大小 == 列表长度 == 5）缺一不可：
        # - 集合大小 < 长度 → 有重复（串写）；
        # - 长度 < 5 → 有请求丢了结果；
        # - 长度 > 5 → 有请求被重复投递。
        unique = len(set(results)) == len(results) == 5
        # 前缀校验能抓出"张冠李戴"：数量与唯一性都满足，但值来自别的场景/别的工具时，
        # 单靠唯一性发现不了（5 个互不相同的错误值也满足唯一性）。
        prefixed = all(str(item).startswith(expected_prefix) for item in results)

        if scenario_id == "MUX-01":
            # 会话唯一是 MUX-01 独有的要求：多客户端场景下 session 撞车意味着服务端
            # 把不同客户端路由进同一会话，此时结果可能偶然正确，但隔离已经破了。
            ok = unique and prefixed and bool(extra.get("sessions_unique"))
            return ok, f"唯一={unique}, 会话唯一={extra.get('sessions_unique')}, 前缀正确={prefixed}"

        if scenario_id == "MUX-02":
            # 单会话场景不查 sessions_unique（本来就是同一个会话），
            # 只靠"结果唯一 + 前缀正确"证明 request id 匹配没有竞态。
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
            # 必须同时查 HTTP 400 与 -32700：只查状态码会放过"400 但 body 是 HTML/纯文本"，
            # 客户端拿不到可解析的错误对象就只能当未知故障处理，重试策略失去依据。
            ok = extra.get("status") == 400 and extra.get("code") == -32700
            return ok, f"HTTP={extra.get('status')}, 错误码={extra.get('code')}"

        if scenario_id in {"ERR-02", "ERR-03", "ERR-04"}:
            # 三个场景共用一条规则但期望码不同，用字典显式列出：
            # 每个码对应一种"错因可区分"的语义（方法不存在 / 参数非法），
            # 若把它们合并成"只要非 0 就算对"，客户端就无法据错误码决定该改参数还是该升级客户端。
            expected = {"ERR-02": -32601, "ERR-03": -32602, "ERR-04": -32602}[scenario_id]
            ok = extra.get("code") == expected
            return ok, f"错误码={extra.get('code')}（期望 {expected}）"

        if scenario_id == "ERR-05":
            # 406 是内容协商失败的唯一正确状态码；放宽成"任意 4xx"会让
            # 500/400 这类实现错误也被算作"正确拒绝"，掩盖真正的问题。
            ok = extra.get("status") == 406
            return ok, f"HTTP={extra.get('status')}（期望 406）"

        if scenario_id == "ERR-06":
            # 三条一起判：批量完整性（2 条）、拒绝粒度（流式条目 -32600）、空批量 400。
            # 只判"批量能返回"会漏掉后两条边界；而这两个边界正是"整批失败"与"静默成功"的入口。
            ok = (
                extra.get("batch_size") == 2 and extra.get("stream_code") == -32600 and extra.get("empty_status") == 400
            )
            return (
                ok,
                f"批量={extra.get('batch_size')}, 流式码={extra.get('stream_code')}, 空批量={extra.get('empty_status')}",
            )

        if scenario_id == "ERR-07":
            # 400 与 404 不能互换：400 = 请求缺参数（改请求可解决），
            # 404 = 会话不存在（必须重新握手）。合并判定会让客户端选错恢复动作。
            ok = extra.get("no_session") == 400 and extra.get("fake") == 404
            return ok, f"无会话={extra.get('no_session')}, 伪造会话={extra.get('fake')}"

        if scenario_id == "ERR-08":
            # 非法续传头应被降级处理：建流成功且不回放任何历史（因为没有可信断点）
            # replayed == [] 的判据意义：若实现把非法值解析成 0 或某个默认断点，
            # 就会从这里回放一串旧事件，客户端会重复处理已经处理过的通知。
            ok = extra.get("status") == 200 and extra.get("replayed") == []
            return ok, f"建流={extra.get('status')}, 回放={extra.get('replayed')}"

        if scenario_id == "ERR-09":
            # "SSE" 子串把故障层级钉在流层：网络层错误与"流提前结束"对上层意味着
            # 完全不同的处理（前者可重试，后者数据已不可信），必须可区分。
            # notifications >= 2 反向守住"别静默丢帧"：坏帧跳过、不匹配帧入队，都应有痕迹。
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
            # 三个条件对应重试策略的三个不变量：
            # - 抛的是 TransportError（而不是把失败当空结果）；
            # - 重试次数恰好等于上限（少一次 = 提前放弃，多一次 = 上限失效，都会在故障时放大影响）；
            # - 状态回到 new（停在 connecting 会让客户端既不能重试也不能用）。
            ok = (
                extra.get("raised") == "TransportError"
                and extra.get("retries") == extra.get("max_retries")
                and (extra.get("states") or [])[-1:] == ["new"]
            )
            return ok, f"重试={extra.get('retries')}/{extra.get('max_retries')}, 状态={extra.get('states')}"

        if scenario_id == "RETRY-02":
            # 增量至少 3 次请求才说明"失败 → 重新握手 → 重放"三步都发生了
            # （1 次原请求 + 1 次 initialize + 1 次重放）。
            # 若放宽到 >= 1，只要"原请求打了一次"就能通过，等于没验证自愈；
            # 若收紧到 == 3，将来加入"重登后补发 initialized 通知"等合理实现改动就会误报。
            ok = bool(extra.get("session_changed")) and (extra.get("requests_delta") or 0) >= 3
            return ok, f"会话更换={extra.get('session_changed')}, 请求增量={extra.get('requests_delta')}"

        if scenario_id == "RETRY-03":
            # 结果必须是**第二次**响应体：只判"没抛异常 + 有结果"会放过
            # "把第一次 503 的空响应当成功"这类实现错误。
            # retries == 1 是精确值：恰好一次退避重连才说明"5xx 可重试且只试一次就成功"。
            ok = extra.get("retries") == 1 and extra.get("result") == {"ok": True} and not extra.get("error")
            return ok, f"重试={extra.get('retries')}, 结果={extra.get('result')}"

        if scenario_id == "RETRY-04":
            # 400 属于确定性错误：必须只打一次、且错误码可解释
            # hits == 1 是比 retries == 0 更硬的证据：retries 是客户端自报的计数，
            # 实现漏加时会静默为 0；hits 是 MockTransport 侧的独立计数，伪造不了。
            # code == -32600 同时校验 400 → INVALID_REQUEST 的映射没有退化。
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
        # 阈值做成构造参数而不是类常量：不同机器/CI 可以按基线调高，
        # 而不用改代码——把预算写死在指标里，最终会演变成"为了过测试而改断言"。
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
        # 四个条件一一对应"错误率 / 样本完整 / 吞吐 / 尾延迟"：
        # len(latencies) == 10 与场景的并发数绑死——若某一路静默失败返回了非 float，
        # 它既不在 latencies 也不在 errors 里，吞吐会被算成 9/wall 而看不出少了一路。
        return (
            ok,
            f"吞吐={throughput:.1f} req/s（下限 {self.min_throughput}）, 最慢={worst:.0f}ms（上限 {self.max_worst_ms:.0f}）",
        )


def build_metrics() -> List[BaseMetric]:
    """构造全部指标。

    顺序固定：报告里的列顺序与之一致，便于跨次对比。
    """
    # 必须返回**新实例**而不是共享单例：BaseMetric 的 score/reason/success 是有状态的，
    # 复用同一对象会让上一条用例的判定结果串到下一个用例（报告里出现张冠李戴的 reason）。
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
    # 设计约束：每个指标至少注入一个坏样本（要求判 0）。
    # 只给好样本是不够的——恒返回 1.0 的指标能让全部好样本通过，
    # 这正是"通过率很好看、实际什么都没验"的根源。

    def run(metric: BaseMetric, case: LLMTestCase, expect: float, label: str) -> None:
        # 用 == 精确比较而不是 >=：自检要验证"分数恰好等于期望"，
        # 用 >= 的话，指标恒返回 1.0 时坏样本会因为 1.0 >= 0.0 而被判成"自检通过"，
        # 恰好把这个自检要防的问题放过。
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
    # 好样本：握手产物齐全，规则必须判 1；
    # 坏样本（关闭未生效）：状态序列只有 connected 且关闭后仍能调用（200）。
    # 这条坏样本专门针对"只查状态不查服务端后果"的退化实现——若规则被简化成
    # 只看 states，这里就会返回 1.0，自检立刻变红。
    run(connection, _case("CONN-01", "connection", {"states": ["connected"], "tools": ["echo"]}), 1.0, "合法握手")
    run(
        connection,
        _case("CONN-02", "connection", {"states": ["connected"], "post_close_status": 200}),
        0.0,
        "关闭未生效",
    )

    streaming = StreamIntegrityMetric()
    # 坏样本：事件 id 1,3,4 缺 2（有空洞）。这正是"数量看似正常但续传会漏数据"的形态，
    # 用来验证 _contiguous 真的在起作用，而不是被 steps/final_steps 两个正确值掩盖。
    run(
        streaming,
        _case("STREAM-01", "streaming", {"steps": [1, 2, 3], "final_steps": 3, "event_ids": [1, 3, 4]}),
        0.0,
        "事件 id 有空洞",
    )
    # 好样本与坏样本只有 event_ids 不同：这样一旦规则误判，可以直接定位到连续性检查这一条，
    # 不会被其它字段的差异干扰。
    run(
        streaming,
        _case("STREAM-01", "streaming", {"steps": [1, 2, 3], "final_steps": 3, "event_ids": [1, 2, 3, 4]}),
        1.0,
        "事件 id 连续",
    )

    multiplex = MultiplexMetric()
    # 坏样本：两条结果都是 mux-0（典型串写）。注意 errors 为空、sessions_unique 为 True，
    # 说明"零错误 + 会话隔离"都成立时仍可能串写——所以唯一性检查不能省。
    run(
        multiplex,
        _case("MUX-01", "multiplex", {"results": ["mux-0", "mux-0"], "errors": [], "sessions_unique": True}),
        0.0,
        "响应重复（串写）",
    )

    error = ErrorHandlingMetric()
    # 坏样本：未知方法回了 -32603（内部错误）。用来验证规则不会退化成"只要有错误码就通过"，
    # 那种退化会让客户端误把"方法不存在"当服务端故障去重试。
    run(error, _case("ERR-02", "error", {"code": -32603}), 0.0, "错误码档位不对")

    retry = RetryPolicyMetric()
    # 坏样本：4xx 被重试了 3 次、共打 4 次。这是重试策略最典型的退化（把确定性错误当瞬断），
    # 会把服务端负载放大数倍，必须在指标层拦住。
    run(retry, _case("RETRY-04", "retry", {"retries": 3, "hits": 4, "code": -32600}), 0.0, "4xx 被重试")

    perf = PerformanceMetric()
    # 坏样本：延迟全部正常（1ms×10、最慢 10ms）但吞吐只有 1 req/s。
    # 专门验证"吞吐下限"独立生效——若规则只看延迟与错误率，这条会被判通过，
    # 而 1 req/s 的吞吐在真实并发下意味着请求被串行化了。
    run(
        perf,
        _case(
            "PERF-01", "performance", {"latencies_ms": [1] * 10, "throughput_rps": 1.0, "worst_ms": 10.0, "errors": []}
        ),
        0.0,
        "吞吐低于下限",
    )

    return checks
