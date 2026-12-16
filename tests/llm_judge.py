"""
@file tests/llm_judge.py
@desc L5 层：LLM Judge 语义断言能力。

一、为什么需要这一层
    L4 check_trace 只能回答"协议骨架对不对"——报文顺序、ID 配对、有无丢包。
    它无法回答"返回内容是否满足业务预期"：工具确实返回了 result，但内容是空的、
    答非所问的，或者编造了库里不存在的笔记，格式校验依然全绿。
    L5 用大模型充当判定器，把"自然语言写的验收条件"变成可执行断言，补上"内容对不对"。

二、职责边界
    本模块只负责"调用判定器 + 解析判定结果 + 组织报告"；
    具体断言条件见 judge_cases.py，trace 的产出见 test_e2e.py，
    三者互不耦合，任一环节可单独替换。

三、稳定性设计（需求 5：超时与降级）
    1. 超时：每次判定独立 asyncio.wait_for（默认 8s），不会拖住整轮测试。
    2. 重试：默认重试 1 次并线性退避，覆盖网络抖动这种"再试一次就好"的失败。
    3. 降级：超时 / 调用异常 / 返回体无法解析 → 记为 degraded，既不抛异常也不算失败。
       CI 无 API Key 时整体 skipped，流水线不受影响。
    4. 严格模式：LLM_JUDGE_STRICT=1 时把降级视为失败，供发布前人工把关。

四、环境变量
    LLM_JUDGE_ENABLED     1/0 显式开关；未设置时按 DEEPSEEK_API_KEY 是否存在自动判定
    LLM_JUDGE_TIMEOUT     单次判定超时秒数，默认 8
    LLM_JUDGE_RETRIES     失败重试次数，默认 1
    LLM_JUDGE_CONCURRENCY 并发判定上限，默认 3
    LLM_JUDGE_MODEL       判定模型，默认 deepseek-chat
    LLM_JUDGE_STRICT      1 时把"降级"当作失败

五、判定状态机
    passed   断言成立
    failed   断言不成立
    degraded 判定没跑通（超时/异常/解析失败），结论未知
    skipped  Judge 未启用或输入为空，压根没发起判定
    "结论未知"与"断言不成立"必须分开：前者是测试基建问题，后者是产品质量问题，
    混在一起会让报告失去定位能力。
"""
import asyncio
import json
import os
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Sequence

from tests.check_trace import validate_trace

DEFAULT_TIMEOUT_S = 8.0
DEFAULT_MAX_RETRIES = 1
DEFAULT_MAX_CONCURRENCY = 3

_TRUE_VALUES = {"1", "true", "on", "yes"}
_FALSE_VALUES = {"0", "false", "off", "no"}

_STATUS_LABEL = {
    "passed": "PASS",
    "failed": "FAIL",
    "degraded": "DEGRADED",
    "skipped": "SKIPPED",
}

# 💡 强制"只输出 JSON"是解析稳定性的前提。但真实模型仍会加代码块或前缀，
# 因此下面的 parse_verdict 不依赖这条约束，而是做容错解析——约束只是降低出错概率。
SYSTEM_PROMPT = (
    "你是一个严格的测试判定器，负责判断测试输出是否满足给定断言条件。"
    "你只能输出一个 JSON 对象，不要输出任何解释性文字，也不要使用 Markdown 代码块。\n"
    "JSON 结构：\n"
    '{"passed": true 或 false, "confidence": 0 到 1 之间的数字, '
    '"reasoning": "判定理由，必须引用待判定内容中的原文片段", '
    '"evidence": "最关键的证据原文"}\n'
    "判定从严：条件中任何一条不满足即 passed=false；信息不足同样判 false。"
)


class JudgeResponseError(ValueError):
    """判定响应不合法（非 JSON、字段缺失、类型错误）。

    单独定义一个异常类型，是为了让降级逻辑能区分"模型返回脏数据"和"调用本身失败"，
    报告中这两种情况需要给出不同的排查方向。
    """


# ============================================================================
# 1. 数据结构：用例定义 / 一次断言 / 一条判定结果
# ============================================================================
@dataclass(frozen=True)
class JudgeCase:
    """一条语义断言用例的定义（不含被判定文本）。

    :param id:        用例编号 SA-xxx，全局唯一
    :param title:     一句话描述，供报告展示
    :param criterion: 自然语言断言条件，会原样拼进判定 Prompt
    :param priority:  P0/P1/P2，P0 表示答错即事故
    """

    id: str
    title: str
    criterion: str
    priority: str = "P1"


@dataclass(frozen=True)
class JudgeAssertion:
    """一次具体的判定请求 = 断言条件 + 被判定文本。

    frozen 的原因：同一份断言会在重试、并发、报告渲染中被多处引用，
    一旦被中途改写，报告里显示的就不是实际判定时用的内容了。
    """

    case: JudgeCase
    subject: str
    context: str = ""


@dataclass
class JudgeResult:
    """单条断言的判定结果。

    error 与 reasoning 分开存放：reasoning 是大模型给出的业务理由，
    error 是判定过程本身的故障信息（超时、解析失败），两者不能混为一谈。
    """

    case_id: str
    status: str
    confidence: float = 0.0
    reasoning: str = ""
    evidence: str = ""
    error: str = ""
    attempts: int = 0
    elapsed_ms: int = 0
    raw: str = ""

    @property
    def status_label(self) -> str:
        return _STATUS_LABEL.get(self.status, self.status.upper())


# ============================================================================
# 2. 环境配置
# ============================================================================
def _env_float(name: str, default: float) -> float:
    """读浮点型环境变量，未设置或写错时回退默认值（不抛异常，避免启动即失败）。"""
    try:
        return float(os.getenv(name, ""))
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    """读整型环境变量，未设置或写错时回退默认值。"""
    try:
        return int(os.getenv(name, ""))
    except ValueError:
        return default


def judge_enabled() -> bool:
    """Judge 是否启用。

    显式配置优先；没配置时看有没有 DEEPSEEK_API_KEY——这样本地有 Key 的人自动获得
    语义断言能力，而 CI 与干净环境默认静默跳过，不会因为缺 Key 把流水线拖红。
    """
    flag = os.getenv("LLM_JUDGE_ENABLED", "").strip().lower()
    if flag in _FALSE_VALUES:
        return False
    if flag in _TRUE_VALUES:
        return True
    return bool(os.getenv("DEEPSEEK_API_KEY", "").strip())


def judge_strict() -> bool:
    """严格模式：降级是否算失败。默认关闭，保证 CI 稳定（需求 5）。"""
    return os.getenv("LLM_JUDGE_STRICT", "").strip().lower() in _TRUE_VALUES


def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


# ============================================================================
# 3. 请求组装与响应解析
# ============================================================================
def build_messages(assertion: JudgeAssertion) -> list[dict[str, str]]:
    """把断言条件与被判定文本组装成标准化的判定请求。

    固定用 system + user 两段结构，而不是把所有内容塞一个 user 消息：
    system 承载"输出格式契约"，user 承载"本次判定数据"，
    这样改判定规则时不用动数据拼接逻辑，两者演进互不干扰。
    """
    case = assertion.case
    user = (
        "请判定下面这组测试数据是否满足给定的断言条件。\n\n"
        f"【断言条件】\n{case.criterion}\n\n"
        f"【待判定内容】\n{assertion.subject}\n"
    )
    if assertion.context:
        user += f"\n【补充上下文】\n{assertion.context}\n"
    user += (
        "\n【判定规则】\n"
        "1. 只依据【待判定内容】本身判断，不得引入外部知识或猜测未被写出的内容。\n"
        "2. 内容为空或信息不足以判断时，passed 必须为 false，并在 reasoning 中说明缺少什么。\n"
        "3. reasoning 必须引用【待判定内容】中的原文片段作为依据。\n"
    )
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]


def parse_verdict(raw: str) -> dict[str, Any]:
    """把大模型返回的文本解析成结构化判定结果。

    为什么不用 json.loads(raw) 直接解析：即使明确要求"只输出 JSON"，
    真实模型仍常见三种包装——```json 代码块、"判定结果如下："前缀、首尾空行。
    这里统一按"首个 { 到最后一个 }"切片再解析，一次覆盖全部情况，
    比写一堆针对格式的正则更稳。

    :return: {"passed": bool, "confidence": float, "reasoning": str, "evidence": str}
    :raises JudgeResponseError: 找不到 JSON、JSON 非法、关键字段缺失或类型错误
    """
    if not raw or not raw.strip():
        raise JudgeResponseError("判定结果为空")

    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end <= start:
        raise JudgeResponseError(f"未找到 JSON 对象: {raw[:120]!r}")

    try:
        data = json.loads(raw[start : end + 1])
    except json.JSONDecodeError as e:
        raise JudgeResponseError(f"JSON 解析失败: {e}") from e

    if not isinstance(data, dict):
        raise JudgeResponseError("判定结果不是 JSON 对象")

    # 💡 passed 必须是真正的布尔值：模型偶尔会返回 "true" 字符串或 1，
    # 这些一旦被真值判断悄悄放过，就会出现"断言没通过却记成通过"的假绿。
    passed = data.get("passed")
    if not isinstance(passed, bool):
        raise JudgeResponseError(f"passed 字段缺失或类型错误: {passed!r}")

    # reasoning 是报告里唯一的解释来源，空字符串等于判定不可追溯，直接视为解析失败
    reasoning = data.get("reasoning")
    if not isinstance(reasoning, str) or not reasoning.strip():
        raise JudgeResponseError("reasoning 缺失或为空")

    confidence = data.get("confidence", 0.0)
    if isinstance(confidence, (int, float)) and not isinstance(confidence, bool):
        # 模型偶尔给出 95 这种百分数，直接截断到 [0, 1] 比抛错更实用
        confidence = min(1.0, max(0.0, float(confidence)))
    else:
        confidence = 0.0

    evidence = data.get("evidence") or ""
    if not isinstance(evidence, str):
        evidence = str(evidence)

    return {
        "passed": passed,
        "confidence": confidence,
        "reasoning": reasoning.strip(),
        "evidence": evidence.strip(),
    }


async def _default_llm_call(messages: list[dict[str, str]], model: str | None) -> str:
    """默认判定器：复用 Agent 侧已建好的 AsyncOpenAI 单例，不重复建客户端。

    延迟导入的两个原因：
    1. 单测全部注入假 completer，没必要为跑用例付 dotenv 加载与客户端初始化成本；
    2. 避免 tests 模块在 import 阶段就绑定 src.agent_client 的全局状态，
       否则 patch 顺序会变得敏感。
    """
    from src.agent_client import llm_client

    response = await llm_client.chat.completions.create(
        model=model or os.getenv("LLM_JUDGE_MODEL", "deepseek-chat"),
        messages=messages,
        temperature=0.0,  # 判定要可复现，关掉随机性
    )
    if not response.choices:
        raise JudgeResponseError("大模型返回空 choices")
    return response.choices[0].message.content or ""


# ============================================================================
# 4. Judge 主体
# ============================================================================
class LLMJudge:
    """语义断言判定器。

    依赖反转点：LLM 调用通过 llm_call 注入而不是内部 new 一个客户端，
    这样单测可以精确制造超时、脏 JSON、异常等脏数据，而真实模型无法稳定复现这些场景。
    """

    def __init__(
        self,
        llm_call: Callable[[list[dict[str, str]]], Awaitable[str]] | None = None,
        *,
        enabled: bool | None = None,
        strict: bool | None = None,
        timeout_s: float | None = None,
        max_retries: int | None = None,
        backoff_s: float = 0.5,
        max_concurrency: int | None = None,
        model: str | None = None,
    ) -> None:
        self._llm_call = llm_call
        self.enabled = judge_enabled() if enabled is None else enabled
        self.strict = judge_strict() if strict is None else strict
        self.timeout_s = _env_float("LLM_JUDGE_TIMEOUT", DEFAULT_TIMEOUT_S) if timeout_s is None else timeout_s
        self.max_retries = _env_int("LLM_JUDGE_RETRIES", DEFAULT_MAX_RETRIES) if max_retries is None else max_retries
        self.backoff_s = backoff_s
        self.max_concurrency = (
            _env_int("LLM_JUDGE_CONCURRENCY", DEFAULT_MAX_CONCURRENCY) if max_concurrency is None else max_concurrency
        )
        self.model = model

    async def _call_llm(self, messages: list[dict[str, str]]) -> str:
        if self._llm_call is not None:
            return await self._llm_call(messages)
        return await _default_llm_call(messages, self.model)

    async def judge(self, assertion: JudgeAssertion) -> JudgeResult:
        """对单条断言执行判定，任何失败都转成结果状态而不是抛异常。

        :return: JudgeResult，status ∈ {passed, failed, degraded, skipped}
        """
        case_id = assertion.case.id

        if not self.enabled:
            return JudgeResult(
                case_id=case_id,
                status="skipped",
                error="LLM Judge 未启用（未配置 DEEPSEEK_API_KEY 或 LLM_JUDGE_ENABLED=0）",
            )
        # 空内容不发起调用：既省额度，也避免大模型对空输入给出一个"看似有理由"的结论
        if not assertion.subject.strip():
            return JudgeResult(case_id=case_id, status="skipped", error="判定输入为空，跳过语义断言")

        messages = build_messages(assertion)
        started = time.perf_counter()
        last_error = ""
        raw = ""
        attempts = 0

        # 💡 次数 = 首次 + 重试次数；for 正常结束意味着全部尝试都失败了
        for attempt in range(1, self.max_retries + 2):
            attempts = attempt
            try:
                raw = await asyncio.wait_for(self._call_llm(messages), timeout=self.timeout_s)
                verdict = parse_verdict(raw)
                return JudgeResult(
                    case_id=case_id,
                    status="passed" if verdict["passed"] else "failed",
                    confidence=verdict["confidence"],
                    reasoning=verdict["reasoning"],
                    evidence=verdict["evidence"],
                    attempts=attempts,
                    elapsed_ms=_elapsed_ms(started),
                    raw=raw,
                )
            except asyncio.TimeoutError:
                last_error = f"判定超时（{self.timeout_s}s）"
            except JudgeResponseError as e:
                last_error = f"判定结果解析失败：{e}"
            except Exception as e:  # 判定失败必须降级，不能把整轮测试带崩
                last_error = f"判定调用异常：{type(e).__name__}: {e}"

            # 最后一次失败后不再退避，避免无意义地拖长测试时间
            if attempt <= self.max_retries:
                await asyncio.sleep(self.backoff_s * attempt)

        return JudgeResult(
            case_id=case_id,
            status="failed" if self.strict else "degraded",
            error=last_error,
            attempts=attempts,
            elapsed_ms=_elapsed_ms(started),
            raw=raw,
        )

    async def judge_all(self, assertions: Sequence[JudgeAssertion]) -> list[JudgeResult]:
        """并发判定一组断言，用信号量限制在途请求数，避免触发网关限流。"""
        semaphore = asyncio.Semaphore(max(1, self.max_concurrency))

        async def _run(assertion: JudgeAssertion) -> JudgeResult:
            async with semaphore:
                return await self.judge(assertion)

        # gather 保序返回，报告里用例顺序因此与配置顺序一致，便于比对
        return list(await asyncio.gather(*(_run(assertion) for assertion in assertions)))


# ============================================================================
# 5. trace 文本抽取与并行执行
# ============================================================================
def extract_trace_text(trace_path: str) -> str:
    """从 trace 中抽取"服务端实际返回的业务文本"，作为语义判定的输入。

    只取 server->client 的 result.content[].text 与 error.message：
    - 取客户端请求会把"我们问了什么"混进来，判定时容易把意图当成结果；
    - error.message 必须保留，因为"报错信息是否可读、是否说明原因"本身就是断言对象。

    :return: 多段文本以分隔符拼接；文件不存在或没有业务文本时返回空串
    """
    try:
        with open(trace_path, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except FileNotFoundError:
        return ""

    texts: list[str] = []
    for line in lines:
        if not line.strip():
            continue
        record = json.loads(line)  # trace 由测试代码生成，格式可信，不做防御性校验
        if record.get("direction") != "server->client":
            continue

        payload = record["payload"]
        result = payload.get("result")
        if isinstance(result, dict):
            for block in result.get("content") or []:
                text = block.get("text") if isinstance(block, dict) else None
                if text:
                    texts.append(str(text))

        error = payload.get("error")
        if isinstance(error, dict) and error.get("message"):
            texts.append(str(error["message"]))

    return "\n---\n".join(texts)


def build_assertions(
    cases: Sequence[JudgeCase],
    subject: str,
    context: str = "",
) -> list[JudgeAssertion]:
    """把用例定义与同一份被判定文本配对成断言列表。

    共用一个 subject 的原因：一次会话产出的返回文本是整体，逐条用例只换判断条件，
    这样"同一份输出过 N 条语义断言"的语义最直白，报告也容易横向对比。

    :param context: 可选的"参考事实/数据源"文本。对比型断言（如 SA-002"不得编造"）
        必须拿它和 subject 对比才能判定；不传时这类断言会因依据不足而误判，
        因此生产 pipeline 必须显式注入。context 只对需要它的用例生效，
        非对比型断言里它会出现在 Prompt 中但不改变判定逻辑。
    """
    return [JudgeAssertion(case=case, subject=subject, context=context) for case in cases]


@dataclass
class DualCheckReport:
    """格式校验 + 语义断言的合并报告（需求 4）。"""

    trace_path: str
    format_passed: bool
    semantic_results: list[JudgeResult]
    elapsed_ms: int = 0

    def counts(self) -> dict[str, int]:
        counts = {"passed": 0, "failed": 0, "degraded": 0, "skipped": 0}
        for result in self.semantic_results:
            counts[result.status] = counts.get(result.status, 0) + 1
        return counts

    @property
    def verdict(self) -> str:
        """FAIL 只由"格式不过"或"断言不成立"触发；降级/跳过不阻断（需求 5）。"""
        if not self.format_passed or self.counts()["failed"]:
            return "FAIL"
        return "PASS"

    def render(self) -> str:
        """渲染可直接贴进 CI 日志的文本报告，两段结果分开展示。"""
        counts = self.counts()
        lines = [
            "=" * 22 + " LLM Judge 测试报告 " + "=" * 22,
            f"Trace      : {self.trace_path}",
            f"总耗时     : {self.elapsed_ms}ms",
            "",
            "[1] 格式校验（协议状态机 / L4）",
            f"    结果: {'PASS' if self.format_passed else 'FAIL'}",
            "",
            "[2] 语义断言（LLM Judge / L5）",
        ]

        if not self.semantic_results:
            lines.append("    未执行任何断言用例")
        for result in self.semantic_results:
            lines.append(
                f"    - {result.case_id} [{result.status_label}] "
                f"置信度={result.confidence:.2f} 耗时={result.elapsed_ms}ms 尝试={result.attempts}次"
            )
            # 推理过程是语义断言相对格式校验独有的价值，必须落到报告里（需求 4）
            if result.reasoning:
                lines.append(f"      推理: {result.reasoning}")
            if result.evidence:
                lines.append(f"      证据: {result.evidence}")
            if result.error:
                lines.append(f"      异常: {result.error}")

        lines.append(
            f"    统计: 通过 {counts['passed']} / 失败 {counts['failed']} "
            f"/ 降级 {counts['degraded']} / 跳过 {counts['skipped']}"
        )
        lines.append("")

        details = []
        if not self.format_passed:
            details.append("格式校验未通过")
        if counts["failed"]:
            details.append(f"{counts['failed']} 项语义断言不成立")
        if counts["degraded"]:
            details.append(f"{counts['degraded']} 项降级（结论未知，不阻断）")
        if counts["skipped"]:
            details.append(f"{counts['skipped']} 项跳过（Judge 未启用或输入为空）")

        head = "结论: 通过" if self.verdict == "PASS" else "结论: 不通过"
        lines.append(f"{head}（{'；'.join(details) if details else '格式校验与语义断言全部通过'}）")
        lines.append("=" * 68)
        return "\n".join(lines)


async def run_parallel_checks(
    trace_path: str,
    cases: Sequence[JudgeCase],
    judge: LLMJudge,
    *,
    context: str = "",
) -> DualCheckReport:
    """并行执行"格式校验"与"语义断言"（需求 3）。

    为什么要并行：格式校验是纯 CPU 的同步遍历，语义断言在等网络。
    串行执行总耗时约等于两者之和，并行后取最大值；
    更重要的是两者互不阻塞——即使语义判定全部降级（CI 无 Key），
    格式校验结果依然正常产出，原有能力不会因为新增能力而失效。

    :param context: 注入给对比型断言的参考事实（如测试场景的 mock 数据源全文）。
        不传时 SA-002 这类"不得编造"断言会缺失对比依据，因此生产 pipeline 必须传。
    """
    started = time.perf_counter()

    async def _semantic() -> list[JudgeResult]:
        subject = await asyncio.to_thread(extract_trace_text, trace_path)
        return await judge.judge_all(build_assertions(cases, subject, context=context))

    # to_thread 把同步的文件读取与状态机校验挪出事件循环，否则会阻塞语义断言的网络等待
    format_passed, semantic_results = await asyncio.gather(
        asyncio.to_thread(validate_trace, trace_path),
        _semantic(),
    )

    return DualCheckReport(
        trace_path=trace_path,
        format_passed=format_passed,
        semantic_results=semantic_results,
        elapsed_ms=_elapsed_ms(started),
    )
