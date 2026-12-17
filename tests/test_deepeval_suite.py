"""DeepEval 接入层的离线单元测试。

覆盖四件事：
1. 数据集完整性与可判定的期望字段；
2. Judge 适配器的 JSON/代码块/重试与环境不可用分类；
3. 指标自检能识别"工具对、参数错"的漏报；
4. Agent 回放执行可复现，报告口径正确。
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from tests.deepeval_suite.cases import CASES, CONTROL_CASES, find_case
from tests.deepeval_suite.evaluate_cases import audit_controls
from tests.deepeval_suite.judge import DeepSeekJudge, JudgeUnavailableError, OfflineJudge
from tests.deepeval_suite.report import build_report, render_markdown
from tests.deepeval_suite.runner import run_case


# ============================================================================
# 1. 数据集
# ============================================================================
def test_dataset_is_well_formed():
    ids = [case.id for case in CASES]
    assert len(ids) == len(set(ids)) == 11
    categories = {case.category for case in CASES}
    assert {"核心功能", "边界场景", "异常处理"} <= categories
    assert sum(1 for case in CASES if case.severity == "P0") >= 4
    assert all(case.expected_output and case.task and case.input for case in CASES)
    assert find_case("DE-99") is None


def test_control_cases_cover_false_negative_risks():
    by_id = {control["id"]: control for control in CONTROL_CASES}
    assert by_id["CTRL-GOOD"]["should_pass"] is True
    assert by_id["CTRL-BAD-TOOL"]["should_pass"] is False
    # 参数错误的对照必须存在，否则无法发现"工具对但参数错"的漏报
    assert by_id["CTRL-BAD-PARAM"]["should_pass"] is False


# ============================================================================
# 2. Judge 适配器
# ============================================================================
class _Verdict(BaseModel):
    score: float
    reason: str


class _FakeCompletions:
    def __init__(self, contents: list[str]):
        self._contents = list(contents)
        self.payloads: list[dict] = []

    def create(self, **payload):
        self.payloads.append(payload)
        if not self._contents:
            raise AssertionError("判分调用次数超出预期")
        content = self._contents.pop(0)
        if isinstance(content, Exception):
            raise content
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def _judge_with(contents: list) -> tuple[DeepSeekJudge, _FakeCompletions]:
    completions = _FakeCompletions(contents)
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    judge = DeepSeekJudge(api_key="sk-test", client=client, async_client=client, max_attempts=2)
    return judge, completions


def test_judge_parses_schema_and_strips_code_fence():
    judge, completions = _judge_with(['```json\n{"score": 0.9, "reason": "符合"}\n```'])
    verdict = judge.generate("prompt", schema=_Verdict)

    assert isinstance(verdict, _Verdict)
    assert verdict.score == 0.9
    assert completions.payloads[0]["response_format"] == {"type": "json_object"}


def test_judge_retries_once_then_succeeds():
    judge, completions = _judge_with([RuntimeError("临时失败"), '{"score": 0.6, "reason": "重试成功"}'])
    verdict = judge.generate("prompt", schema=_Verdict)

    assert verdict.score == 0.6
    assert judge.calls == 2
    assert len(completions.payloads) == 2


def test_judge_reports_quota_as_environment_error():
    judge, _ = _judge_with([RuntimeError("Error code: 402 - Insufficient Balance")])
    with pytest.raises(JudgeUnavailableError):
        judge.preflight()


def test_offline_judge_rejects_llm_metrics():
    with pytest.raises(JudgeUnavailableError):
        OfflineJudge().generate("prompt")


# ============================================================================
# 3. 指标自检
# ============================================================================
def test_control_audit_detects_wrong_tool_and_wrong_parameter():
    rows = audit_controls(OfflineJudge())
    assert all(row["matched"] for row in rows), rows
    bad_param = next(row for row in rows if row["id"] == "CTRL-BAD-PARAM")
    assert bad_param["score"]["name"] == 1.0
    assert bad_param["score"]["arguments"] == 0.0


# ============================================================================
# 4. 可复现性与报告
# ============================================================================
def test_agent_run_is_reproducible():
    case = find_case("DE-01")
    first = run_case(case)
    second = run_case(case)

    assert first.answer == second.answer
    assert first.tool_names == second.tool_names == ["search_note"]
    assert first.latency_ms > 0


def _round_row(case_id: str, success: bool, metric_success: bool) -> dict:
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
    assert report["summary"]["p0_failed"] == ["DE-01"]
    assert report["summary"]["threshold_met"] is False
    markdown = render_markdown(report)
    assert "失败定位与优化建议" in markdown
    assert "DE-01" in markdown
    assert json.dumps(report, default=str)  # 报告必须可序列化
