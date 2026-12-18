"""DeepEval 评测资产包的离线单元测试（9 条，全部不联网、不消耗模型额度）。

在评测链路中的位置
------------------
本文件只测「评测代码自己是否正确」，不评测 Agent 质量：

    cases（数据集结构）
    judge（判分适配层的解析/重试/异常分类）
    evaluate_cases（指标自检能否识别漏报）
    runner + report（回放可复现性、报告口径）

与被测链路的关系：除 ``test_agent_run_is_reproducible`` 会真实拉起一次 MCP 子进程外，
其余用例都在纯内存里跑，因此可在 CI 无网络、无 API Key 的环境下稳定通过。

覆盖四件事：
1. 数据集完整性与可判定的期望字段；
2. Judge 适配器的 JSON/代码块/重试与环境不可用分类；
3. 指标自检能识别"工具对、参数错"的漏报；
4. Agent 回放执行可复现，报告口径正确。

设计边界
--------
- Judge 相关用例通过注入假客户端（``_FakeCompletions``）替代真实 HTTP，
  保证不依赖 DEEPSEEK_API_KEY，也不会产生费用；
- 报告用例用构造的行级数据，不跑真实评测；
- 这里的断言就是评测链路的"回归线"，改动指标或报告口径时必须同步维护。
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from deepeval_test.cases import CASES, CONTROL_CASES, find_case
from deepeval_test.evaluate_cases import audit_controls
from deepeval_test.judge import DeepSeekJudge, JudgeUnavailableError, OfflineJudge
from deepeval_test.report import build_report, render_markdown
from deepeval_test.runner import run_case


# ============================================================================
# 1. 数据集
# ============================================================================
def test_dataset_is_well_formed():
    """用例集结构自检：11 条、ID 唯一、类别齐备、P0 至少 4 条、关键字段非空。

    同时验证 ``find_case`` 对未知 ID 返回 None（CLI 的 --case 依赖该语义返回退出码 2）。
    """
    ids = [case.id for case in CASES]
    assert len(ids) == len(set(ids)) == 11
    categories = {case.category for case in CASES}
    assert {"核心功能", "边界场景", "异常处理"} <= categories
    # 不锁死具体条数，只要求 P0 覆盖足够多的主干路径（当前实际为 6 条）
    assert sum(1 for case in CASES if case.severity == "P0") >= 4
    assert all(case.expected_output and case.task and case.input for case in CASES)
    assert find_case("DE-99") is None


def test_control_cases_cover_false_negative_risks():
    """对照样本必须同时覆盖"工具错"与"参数错"两类漏报风险。

    CTRL-BAD-PARAM 是自定义 ToolArgumentMetric 的存在理由：
    DeepEval 的 ToolCorrectness 在 exact 模式下只比较工具名，必须另有指标兜底。
    """
    by_id = {control["id"]: control for control in CONTROL_CASES}
    assert by_id["CTRL-GOOD"]["should_pass"] is True
    assert by_id["CTRL-BAD-TOOL"]["should_pass"] is False
    # 参数错误的对照必须存在，否则无法发现"工具对但参数错"的漏报
    assert by_id["CTRL-BAD-PARAM"]["should_pass"] is False


# ============================================================================
# 2. Judge 适配器
# ============================================================================
class _Verdict(BaseModel):
    """测试用的判分结果模型，模拟 DeepEval 指标传给 Judge 的 schema。"""

    score: float
    reason: str


class _FakeCompletions:
    """假的 ``chat.completions``：按脚本依次返回预设内容，并记录请求体。

    :param contents: 预设返回内容队列；元素为字符串时作为 message.content 返回，
        为异常实例时在该次调用抛出，用于模拟失败后重试
    """

    def __init__(self, contents: list[str]):
        self._contents = list(contents)
        self.payloads: list[dict] = []

    def create(self, **payload):
        """记录请求体并消费一条预设返回。

        :raises AssertionError: 脚本已耗尽仍被调用（说明重试次数超出预期）
        :raises Exception: 预设项本身是异常实例时原样抛出
        :return: 形似 ChatCompletion 的对象（只填 choices[0].message.content）
        """
        self.payloads.append(payload)
        if not self._contents:
            raise AssertionError("判分调用次数超出预期")
        content = self._contents.pop(0)
        if isinstance(content, Exception):
            raise content
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def _judge_with(contents: list) -> tuple[DeepSeekJudge, _FakeCompletions]:
    """构造一个注入了假客户端的 DeepSeekJudge。

    :param contents: 假客户端的返回脚本（字符串或异常）
    :return: (judge, 假 completions)
    """
    completions = _FakeCompletions(contents)
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    # 同步/异步客户端都注入同一个假对象；max_attempts=2 与生产默认值一致
    judge = DeepSeekJudge(api_key="sk-test", client=client, async_client=client, max_attempts=2)
    return judge, completions


def test_judge_parses_schema_and_strips_code_fence():
    """Judge 能把 ```json 围栏包裹的内容解析成 schema 实例，并对结构化请求开启 JSON 模式。"""
    judge, completions = _judge_with(['```json\n{"score": 0.9, "reason": "符合"}\n```'])
    verdict = judge.generate("prompt", schema=_Verdict)

    assert isinstance(verdict, _Verdict)
    assert verdict.score == 0.9
    # 仅当传入 schema 时才应开启 response_format，避免影响纯文本请求的输出风格
    assert completions.payloads[0]["response_format"] == {"type": "json_object"}


def test_judge_retries_once_then_succeeds():
    """首次调用抛异常时重试一次并成功，且 calls 计数覆盖重试。"""
    judge, completions = _judge_with([RuntimeError("临时失败"), '{"score": 0.6, "reason": "重试成功"}'])
    verdict = judge.generate("prompt", schema=_Verdict)

    assert verdict.score == 0.6
    # calls 统计的是真实调用次数（含失败那次），报告里的"Judge 调用"按此口径
    assert judge.calls == 2
    assert len(completions.payloads) == 2


def test_judge_reports_quota_as_environment_error():
    """额度类错误必须被归类为 JudgeUnavailableError（环境问题），而不是模型质量失败。

    该异常会被 CLI 捕获并返回退出码 2，且不写出任何分数。
    """
    judge, _ = _judge_with([RuntimeError("Error code: 402 - Insufficient Balance")])
    with pytest.raises(JudgeUnavailableError):
        judge.preflight()


def test_offline_judge_rejects_llm_metrics():
    """OfflineJudge 一被调用就报错，保证 offline 报告不可能包含 LLM 指标分数。"""
    with pytest.raises(JudgeUnavailableError):
        OfflineJudge().generate("prompt")


# ============================================================================
# 3. 指标自检
# ============================================================================
def test_control_audit_detects_wrong_tool_and_wrong_parameter():
    """3 条对照样本的实际判定必须与预期一致；参数错的样本应被参数指标抓到。

    CTRL-BAD-PARAM 的期望结果：ToolCorrectness 给 1.0（只比工具名），
    ToolArgumentMetric 给 0.0（参数不同），因此整体判失败。
    """
    rows = audit_controls(OfflineJudge())
    assert all(row["matched"] for row in rows), rows
    bad_param = next(row for row in rows if row["id"] == "CTRL-BAD-PARAM")
    assert bad_param["score"]["name"] == 1.0
    assert bad_param["score"]["arguments"] == 0.0


# ============================================================================
# 4. 可复现性与报告
# ============================================================================
def test_agent_run_is_reproducible():
    """同一条用例连续执行两次，回答与工具轨迹必须完全一致。

    该用例会真实拉起 MCP 子进程（约 1-2 秒），是 9 条里唯一的集成型测试；
    它验证「回放 LLM + 真实链路」的确定性，也是报告可复现性声明的事实依据。
    """
    case = find_case("DE-01")
    first = run_case(case)
    second = run_case(case)

    assert first.answer == second.answer
    assert first.tool_names == second.tool_names == ["search_note"]
    # 耗时只断言为正数：具体数值依赖机器性能，不能作为断言
    assert first.latency_ms > 0


def _round_row(case_id: str, success: bool, metric_success: bool) -> dict:
    """构造一行"看起来像 extract_case_results 输出"的测试数据。

    :param case_id: 用例编号；DE-01 为 P0，DE-02 为 P1
    :param success: 该行整体是否通过
    :param metric_success: 行内 Answer Quality 指标是否通过
    :return: 与 ``extract_case_results`` 输出同构的字典
    """
    return {
        "case_id": case_id,
        "input": "input",
        "actual_output": "output",
        "success": success,
        "latency_ms": 1200,
        "steps": 1,
        "tools_called": ["search_note"],
        "expected_tools": ["search_note"],
        "metrics": [
            {
                "name": "Answer Quality",
                "score": 0.5 if not metric_success else 0.9,
                "success": metric_success,
                "reason": "覆盖不足" if not metric_success else "",
                "error": "",
            }
        ],
    }


def test_report_marks_p0_failure_and_renders_sections():
    """报告口径自检：通过率按用例计算、P0 失败单独标记、门禁判否、Markdown 结构完整。

    断言 50.0% 而不是 1/2 轮的轮次口径，用于锁死"用例维度通过率"这一约定；
    同时验证报告整体可 JSON 序列化（写盘前的最低要求）。
    """
    rows = [
        _round_row("DE-01", success=False, metric_success=False),
        _round_row("DE-02", success=True, metric_success=True),
    ]
    report = build_report(
        rounds=[rows],
        controls=[{"id": "CTRL-GOOD", "desc": "good", "expected": "pass", "actual": "pass", "matched": True}],
        meta={
            "generated_at": "2026-12-17T00:00:00Z",
            "mode": "offline",
            "judge": "offline/stub",
            "temperature": "n/a",
            "dataset_size": 2,
            "dataset_sha": "a" * 64,
            "git_sha": "local",
            "command": "pytest",
        },
        min_pass_rate=80,
    )

    assert report["summary"]["pass_rate"] == 50.0
    # DE-01 是 P0 且失败，必须进入 p0_failed 并否决门禁
    assert report["summary"]["p0_failed"] == ["DE-01"]
    assert report["summary"]["threshold_met"] is False
    markdown = render_markdown(report)
    assert "失败定位与优化建议" in markdown
    assert "DE-01" in markdown
    assert json.dumps(report, default=str)  # 报告必须可序列化
