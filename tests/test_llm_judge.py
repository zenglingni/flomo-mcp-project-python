"""
@file test_llm_judge.py
@desc L5 LLM Judge 语义断言的单元测试 + 与 L4 格式校验并行执行的集成测试。

测试策略：判定器全部注入假 completer，不产生任何 LLM 网络调用。
    理由：本文件要验证的是"判定请求怎么组装、返回怎么解析、异常怎么降级"，
    这些都与真实大模型无关；而超时、非法 JSON、字段缺失这类脏返回，
    真实模型根本无法稳定复现，只有注入假 completer 才能精确制造。
    唯一一条集成用例会真实拉起 src/server.py 子进程产出 trace，
    验证"格式校验 + 语义断言"并行执行时两者都能拿到结果、报告同时输出两段。

覆盖范围：
1. 请求组装：断言条件、待判定文本、输出格式契约是否被正确拼进 Prompt。
2. 响应解析：纯 JSON、代码块包裹、带前缀说明、非 JSON、关键字段缺失、置信度归一化。
3. 判定主流程：通过、不通过、未启用跳过、输入为空跳过。
4. 降级策略：超时、调用异常、重试后成功、严格模式下降级转失败（需求 5）。
5. 并行执行：格式校验失败时语义断言仍会执行，报告两段结果并存（需求 3、4）。
6. 向后兼容：同一份 trace 上原有 validate_trace 结论不变，新增能力不改变旧行为（需求 7）。
"""
import asyncio
import json
import os
import sys
from pathlib import Path

# 💡 与其它测试保持一致：动态把项目根目录加入 sys.path，
# 使 `python tests/test_llm_judge.py` 直跑时也能 import tests 包内的判定模块
current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(current_dir)
if project_root not in sys.path:
    sys.path.insert(0, project_root)

import pytest

from tests.check_trace import validate_trace
from tests.judge_cases import CASES
from tests.llm_judge import (
    JudgeAssertion,
    JudgeCase,
    JudgeResponseError,
    LLMJudge,
    build_assertions,
    build_messages,
    extract_trace_text,
    parse_verdict,
    run_parallel_checks,
)

SERVER_SCRIPT = os.path.join(project_root, "src", "server.py")

# 💡 提交给判定器的标准返回体：报告里"推理过程"的可读性依赖这几个字段
def _verdict_json(
    passed: bool,
    confidence: float = 0.9,
    reasoning: str = "返回文本同时包含命中条数与笔记正文",
) -> str:
    return json.dumps(
        {"passed": passed, "confidence": confidence, "reasoning": reasoning, "evidence": "Found 3 notes"},
        ensure_ascii=False,
    )


def _assertion(
    subject: str = "Found 3 notes: 今天学习了 MCP 协议",
    criterion: str = "结果需同时给出命中条数与正文",
) -> JudgeAssertion:
    return JudgeAssertion(case=JudgeCase(id="SA-001", title="示例用例", criterion=criterion), subject=subject)


def _judge(llm_call, **overrides) -> LLMJudge:
    """构造一个已启用、超时很短的 Judge，避免单测被真实等待拖慢。"""
    params = {"enabled": True, "timeout_s": 0.5, "max_retries": 0, "backoff_s": 0.01}
    params.update(overrides)
    return LLMJudge(llm_call, **params)


def _write_trace(path: Path, tool_text: str = "SERVER_MARKER: Found 3 notes") -> None:
    """写一段符合 MCP 协议时序的 trace，用于驱动 validate_trace 与语义判定。

    时序严格按 check_trace 的状态机：initialize → 响应 → initialized 通知 → READY。
    少了 initialized 通知的话，validate_trace 会判"握手未完成"，
    这样格式段就永远是 FAIL，测不出并行执行的正确性。
    """
    records = [
        ("client->server", {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
        ("server->client", {"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2024-11-05"}}),
        ("client->server", {"jsonrpc": "2.0", "method": "notifications/initialized"}),
        ("client->server", {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        ("server->client", {"jsonrpc": "2.0", "id": 2, "result": {"tools": []}}),
        (
            "client->server",
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "search_note", "arguments": {"keyword": "CLIENT_MARKER"}},
            },
        ),
        ("server->client", {"jsonrpc": "2.0", "id": 3, "result": {"content": [{"type": "text", "text": tool_text}]}}),
    ]
    with open(path, "w", encoding="utf-8") as f:
        for direction, payload in records:
            f.write(json.dumps({"direction": direction, "payload": payload}, ensure_ascii=False) + "\n")


# ============================================================================
# 1. 请求组装
# ============================================================================
def test_build_messages_embeds_criterion_subject_and_contract():
    """场景：为一条断言组装判定请求。

    预期行为：system 消息包含输出字段契约（passed/reasoning/confidence）；
              user 消息包含断言条件与待判定文本原文。
    为什么需要：条件漏拼 = 判定没有依据；契约漏拼 = 模型返回自由文本，
    解析层直接降级，整条语义断言能力形同虚设。
    """
    messages = build_messages(_assertion(criterion="必须包含命中条数"))

    assert messages[0]["role"] == "system"
    assert '"passed"' in messages[0]["content"]
    assert '"reasoning"' in messages[0]["content"]
    assert messages[1]["role"] == "user"
    assert "必须包含命中条数" in messages[1]["content"]
    assert "Found 3 notes" in messages[1]["content"]


# ============================================================================
# 2. 响应解析
# ============================================================================
def test_parse_verdict_plain_json():
    """场景：模型严格按要求只返回 JSON。

    预期行为：字段被完整解析，confidence 为浮点。
    为什么需要：这是正常路径的基线，后续所有容错逻辑都以它为准。
    """
    verdict = parse_verdict(_verdict_json(True, confidence=0.85, reasoning="条数与正文都出现了"))

    assert verdict["passed"] is True
    assert verdict["confidence"] == pytest.approx(0.85)
    assert verdict["reasoning"] == "条数与正文都出现了"


def test_parse_verdict_accepts_code_fence_and_prefix():
    """场景：模型把 JSON 包在 ```json 代码块里，并在前后加了说明文字。

    预期行为：依然能解析出正确结果。
    为什么需要：这是真实模型最高频的偏离格式行为，若只支持"纯 JSON"，
    线上会大量出现"判定其实成功了却记为降级"的假降级。
    """
    raw = '判定结果如下：\n```json\n{"passed": false, "confidence": 0.7, "reasoning": "缺少正文"}\n```\n以上。'

    verdict = parse_verdict(raw)

    assert verdict["passed"] is False
    assert verdict["reasoning"] == "缺少正文"


@pytest.mark.parametrize(
    ("raw", "expected_keyword"),
    [
        ("模型今天不想输出 JSON", "未找到 JSON"),
        ("", "为空"),
        ('{"passed": true, "reasoning": ""}', "reasoning"),
        ('{"passed": "true", "reasoning": "字符串布尔值"}', "passed"),
    ],
)
def test_parse_verdict_rejects_illegal_payload(raw, expected_keyword):
    """场景：模型返回非 JSON、空串、reasoning 为空、passed 写成字符串。

    预期行为：统一抛 JudgeResponseError，且错误信息能指出具体原因。
    为什么需要：'{"passed": "true"}' 这类脏值最危险——真值判断会把它当通过，
    造成"断言明明没判定却显示 PASS"的假绿，必须显式拒绝。
    """
    with pytest.raises(JudgeResponseError) as excinfo:
        parse_verdict(raw)

    assert expected_keyword in str(excinfo.value)


def test_parse_verdict_clamps_confidence_out_of_range():
    """场景：模型返回 confidence=95（百分数）以及非数字。

    预期行为：数值被截断到 [0, 1]，非数字降级为 0.0，但不影响判定结论。
    为什么需要：置信度只用于报告展示，不该因为它格式不规范就把有效结论整条丢掉。
    """
    assert parse_verdict(_verdict_json(True, confidence=95))["confidence"] == 1.0
    raw = '{"passed": true, "confidence": "high", "reasoning": "看起来可以"}'
    assert parse_verdict(raw)["confidence"] == 0.0


# ============================================================================
# 3. 判定主流程
# ============================================================================
@pytest.mark.asyncio
async def test_judge_passed_captures_reasoning():
    """场景：模型判定断言成立。

    预期行为：status=passed，reasoning/evidence 被完整带回，attempts=1。
    为什么需要：推理过程是语义断言相对格式校验的唯一增值信息（需求 4），
    它一旦在传递链路上丢失，报告里就只剩一个孤零零的 PASS，无法复盘。
    """

    async def _completer(messages):
        return _verdict_json(True, reasoning="返回文本包含 'Found 3 notes' 以及第一条正文")

    result = await _judge(_completer).judge(_assertion())

    assert result.status == "passed"
    assert result.case_id == "SA-001"
    assert "Found 3 notes" in result.reasoning
    assert result.evidence == "Found 3 notes"
    assert result.attempts == 1


@pytest.mark.asyncio
async def test_judge_failed_keeps_reasoning():
    """场景：模型判定断言不成立。

    预期行为：status=failed，且保留不通过的原因。
    为什么需要：failed 与 degraded 必须可区分——前者要做的是修业务代码，
    后者要做的是修测试基建，报告里混成一种状态就没法分派责任人。
    """

    async def _completer(messages):
        return _verdict_json(False, confidence=0.8, reasoning="只给了条数，没有展示任何正文")

    result = await _judge(_completer).judge(_assertion())

    assert result.status == "failed"
    assert "没有展示任何正文" in result.reasoning


@pytest.mark.asyncio
async def test_judge_skipped_when_disabled():
    """场景：Judge 未启用（CI 无 API Key 的默认状态）。

    预期行为：status=skipped，且根本不发起 LLM 调用。
    为什么需要：这是"新增能力不影响现有流程"的关键保障（需求 7）——
    缺少 Key 的环境必须静默跳过，而不是把流水线拖红或抛出网络异常。
    """

    async def _must_not_call(messages):
        raise AssertionError("Judge 未启用时不应发起任何 LLM 调用")

    result = await _judge(_must_not_call, enabled=False).judge(_assertion())

    assert result.status == "skipped"
    assert "未启用" in result.error


@pytest.mark.asyncio
async def test_judge_skipped_when_subject_empty():
    """场景：trace 里没有任何服务端业务文本，被判定内容为空。

    预期行为：status=skipped，不浪费一次模型调用。
    为什么需要：空输入下模型往往会给一个"看似有理由"的结论（比如判通过），
    那会把"没测到"伪装成"测过了"，比直接跳过危险得多。
    """

    async def _must_not_call(messages):
        raise AssertionError("输入为空时不应发起 LLM 调用")

    result = await _judge(_must_not_call).judge(_assertion(subject="   "))

    assert result.status == "skipped"
    assert "输入为空" in result.error


# ============================================================================
# 4. 降级策略
# ============================================================================
@pytest.mark.asyncio
async def test_judge_timeout_degrades():
    """场景：模型响应超过超时阈值，且重试 1 次仍然超时。

    预期行为：status=degraded，error 标注超时，attempts=2，全程不抛异常。
    为什么需要：没有超时刹车时，一次网络挂起会把整个测试进程卡死，
    这是"测试执行稳定性"最典型的失效方式（需求 5）。
    """

    async def _slow(messages):
        await asyncio.sleep(0.2)
        return _verdict_json(True)

    result = await _judge(_slow, timeout_s=0.01, max_retries=1, backoff_s=0.001).judge(_assertion())

    assert result.status == "degraded"
    assert "超时" in result.error
    assert result.attempts == 2


@pytest.mark.asyncio
async def test_judge_exception_degrades():
    """场景：判定调用直接抛异常（网关 502 / 鉴权失败）。

    预期行为：status=degraded，error 保留异常类型与信息。
    为什么需要：异常若穿透到测试函数，pytest 会判用例失败，
    等于"模型服务抖动 = 产品质量不合格"，归因完全错位。
    """

    async def _broken(messages):
        raise RuntimeError("502 Bad Gateway")

    result = await _judge(_broken).judge(_assertion())

    assert result.status == "degraded"
    assert "RuntimeError" in result.error
    assert "502" in result.error


@pytest.mark.asyncio
async def test_judge_retries_then_succeeds():
    """场景：第一次调用失败，重试后返回合法结果。

    预期行为：status=passed，attempts=2。
    为什么需要：网络抖动是最高频的失败原因，"再试一次就好"的场景不该记成降级，
    否则报告里的降级数量会长期虚高，真正的基建问题反而被淹没。
    """
    calls = {"count": 0}

    async def _flaky(messages):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("连接重置")
        return _verdict_json(True)

    result = await _judge(_flaky, max_retries=1).judge(_assertion())

    assert result.status == "passed"
    assert result.attempts == 2


@pytest.mark.asyncio
async def test_judge_strict_mode_turns_degraded_into_failed():
    """场景：严格模式下判定因超时降级。

    预期行为：status=failed 而不是 degraded。
    为什么需要：发布前把关时"没判定成功"必须等价于"不放行"，
    否则严格模式就失去了阻断意义；默认模式下则保持不阻断，兼顾日常 CI 稳定性。
    """

    async def _broken(messages):
        raise RuntimeError("boom")

    result = await _judge(_broken, strict=True).judge(_assertion())

    assert result.status == "failed"
    assert "boom" in result.error


@pytest.mark.asyncio
async def test_judge_all_preserves_order_and_covers_every_case():
    """场景：一次并发判定 3 条断言。

    预期行为：结果数量与顺序和入参完全一致。
    为什么需要：报告按顺序展示用例，若 gather 后顺序错乱，
    "SA-003 失败"会被看成"SA-001 失败"，直接误导排查方向。
    """
    seen = []

    async def _completer(messages):
        seen.append(messages[1]["content"])
        return _verdict_json(True)

    assertions = [
        JudgeAssertion(case=JudgeCase(id=f"SA-00{i}", title="t", criterion=f"条件{i}"), subject="文本")
        for i in range(1, 4)
    ]

    results = await _judge(_completer).judge_all(assertions)

    assert [r.case_id for r in results] == ["SA-001", "SA-002", "SA-003"]
    assert len(seen) == 3


def test_build_assertions_injects_context_into_every_assertion():
    """场景：为对比型断言注入参考事实（数据源）。

    预期行为：每条 JudgeAssertion 的 context 字段都被正确填充。
    为什么需要：SA-002"不得编造"必须拿数据源和返回内容对比，
    若 context 没传进去，判定会变成凭空猜测，漏放率直接失控。
    """
    cases = [JudgeCase(id="SA-002", title="不编造", criterion="不得编造")]
    assertions = build_assertions(cases, subject="Found 2 notes: a; b", context="数据源: a")

    assert len(assertions) == 1
    assert assertions[0].context == "数据源: a"


@pytest.mark.asyncio
async def test_run_parallel_checks_context_reaches_judge_prompt(tmp_path):
    """场景：run_parallel_checks 传入 context。

    预期行为：judge 收到的 messages 中包含 context 原文与"补充上下文"标记。
    为什么需要：这是端到端证明"生产 pipeline 的 context 没在半路丢失"——
    build_assertions 对了不代表 run_parallel_checks 透传了，必须在链路末端验证。
    """
    trace_path = tmp_path / "t.jsonl"
    _write_trace(trace_path)
    captured: dict[str, str] = {}

    async def _completer(messages):
        captured["prompt"] = messages[1]["content"]
        return _verdict_json(True)

    await run_parallel_checks(str(trace_path), CASES[:1], _judge(_completer), context="MOCK_DATASOURCE_MARKER")

    assert "MOCK_DATASOURCE_MARKER" in captured["prompt"]
    assert "补充上下文" in captured["prompt"]


def test_judge_enabled_follows_env(monkeypatch):
    """场景：通过环境变量显式开关 Judge。

    预期行为：LLM_JUDGE_ENABLED=0 关闭；=1 开启；未设置时按是否存在 API Key 自动判定。
    为什么需要：CI 与本地共用同一份测试代码，开关必须可由环境控制，
    否则要么本地测不了语义断言，要么 CI 必然缺 Key 报错。
    """
    monkeypatch.setenv("LLM_JUDGE_ENABLED", "0")
    assert LLMJudge().enabled is False

    monkeypatch.setenv("LLM_JUDGE_ENABLED", "1")
    assert LLMJudge().enabled is True

    monkeypatch.delenv("LLM_JUDGE_ENABLED")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    assert LLMJudge().enabled is False


# ============================================================================
# 5. trace 抽取与并行执行
# ============================================================================
def test_extract_trace_text_keeps_only_server_output(tmp_path):
    """场景：trace 中同时存在客户端请求与服务端返回。

    预期行为：只保留服务端返回的业务文本，客户端请求内容不进入判定输入。
    为什么需要：把"我们问了什么"混进判定输入，模型容易把意图当成结果，
    出现"返回为空但被判通过"的误判。
    """
    trace_path = tmp_path / "trace.jsonl"
    _write_trace(trace_path)

    subject = extract_trace_text(str(trace_path))

    assert "SERVER_MARKER" in subject
    assert "CLIENT_MARKER" not in subject


@pytest.mark.asyncio
async def test_parallel_checks_report_contains_both_sections(tmp_path):
    """场景：对一份合法 trace 同时执行格式校验与语义断言。

    预期行为：format_passed=True；4 条用例全部有结果；报告同时包含两段标题与推理内容。
    为什么需要：这是需求 3、4 的验收点——两段结果必须并存，
    任何一段被另一段覆盖或吞掉，报告都会失去定位能力。
    """
    trace_path = tmp_path / "trace.jsonl"
    _write_trace(trace_path)

    async def _completer(messages):
        return _verdict_json(True, reasoning="返回文本包含命中条数与正文")

    report = await run_parallel_checks(str(trace_path), CASES, _judge(_completer))

    assert report.format_passed is True
    assert report.verdict == "PASS"
    assert len(report.semantic_results) == len(CASES)
    assert all(r.status == "passed" for r in report.semantic_results)

    rendered = report.render()
    assert "[1] 格式校验" in rendered
    assert "[2] 语义断言" in rendered
    assert "SA-001" in rendered
    assert "推理:" in rendered


@pytest.mark.asyncio
async def test_parallel_checks_keeps_semantic_running_when_trace_missing(tmp_path):
    """场景：trace 文件不存在（格式校验必然失败）。

    预期行为：format_passed=False、整体结论 FAIL，但语义断言依然被执行并给出结果。
    为什么需要：证明两段是"并行且互不阻塞"的（需求 3）。若格式校验失败就短路，
    丢失 trace 时连"内容对不对"的线索也一并没了，排查会变得更难。
    """
    missing = tmp_path / "not_exist.jsonl"

    async def _completer(messages):
        return _verdict_json(True)

    report = await run_parallel_checks(str(missing), CASES, _judge(_completer))

    assert report.format_passed is False
    assert report.verdict == "FAIL"
    # 输入为空 → 全部 skipped，但"执行过"这件事本身被证据化（结果条数不为 0）
    assert len(report.semantic_results) == len(CASES)
    assert all(r.status == "skipped" for r in report.semantic_results)
    assert "不通过" in report.render()


# ============================================================================
# 6. 真实子进程集成：新增能力不改变原有格式校验行为
# ============================================================================
async def _capture_real_trace(trace_path: Path) -> None:
    """真实拉起 MCP Server 子进程，跑一次最小会话并把双向报文落盘。

    与 test_e2e.py 使用同一套手段（真实 stdio 管道），但 trace 写到 pytest 的 tmp_path：
    多个测试并行或同时跑多个分支时不会互相覆盖，也不会在仓库根目录留下垃圾文件
    （这是 test_e2e 里已标注的已知隐患，新代码不再复制它）。
    """
    env = os.environ.copy()
    env["FLOMO_API_URL"] = "https://mock.test"
    env["PYTHONPATH"] = project_root + os.pathsep + env.get("PYTHONPATH", "")

    process = await asyncio.create_subprocess_exec(
        sys.executable,
        SERVER_SCRIPT,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    try:
        with open(trace_path, "w", encoding="utf-8") as trace:

            async def send(payload):
                process.stdin.write((json.dumps(payload) + "\n").encode())
                await process.stdin.drain()
                trace.write(
                    json.dumps({"direction": "client->server", "payload": payload}, ensure_ascii=False) + "\n"
                )

            async def recv():
                # 超时兜底：子进程启动失败时若不设超时，readline 会永久挂起，整条 CI 卡死
                line = await asyncio.wait_for(process.stdout.readline(), timeout=15)
                if not line:
                    stderr = (await process.stderr.read()).decode()
                    raise AssertionError(f"MCP Server 未返回任何报文，stderr:\n{stderr}")
                message = json.loads(line.decode())
                trace.write(
                    json.dumps({"direction": "server->client", "payload": message}, ensure_ascii=False) + "\n"
                )
                return message

            await send(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "0.1.0",
                        "capabilities": {},
                        "clientInfo": {"name": "judge-test", "version": "1.0.0"},
                    },
                }
            )
            await recv()
            await send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            await send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            await recv()
            await send(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "search_note", "arguments": {"keyword": "MCP"}},
                }
            )
            await recv()
    finally:
        # Stdio Server 不会自己退出，不清理会留下僵尸子进程拖住 pytest
        process.terminate()
        await process.wait()


@pytest.mark.asyncio
async def test_real_server_trace_passes_dual_check(tmp_path):
    """场景：真实 Server 子进程产出的 trace，同时过格式校验与语义断言。

    预期行为：validate_trace 依然返回 True（原有能力未被破坏）；
              4 条语义断言全部拿到判定结果；报告两段并存。
    为什么需要：这是需求 7 的核心验收——新增 L5 能力后，
    L4 的结论与用法完全不变，两条链路在同一份真实数据上可以共存。
    """
    trace_path = tmp_path / "real_trace.jsonl"
    await _capture_real_trace(trace_path)

    # 先单独证明原有能力没变：同一份 trace 上 validate_trace 的结论照旧
    assert validate_trace(str(trace_path)) is True

    async def _completer(messages):
        return _verdict_json(True, reasoning="返回文本包含命中条数与笔记正文")

    report = await run_parallel_checks(str(trace_path), CASES, _judge(_completer))

    assert report.format_passed is True
    assert report.verdict == "PASS"
    assert len(report.semantic_results) == len(CASES)
    assert all(r.status == "passed" for r in report.semantic_results)
    assert "SA-001" in report.render()
