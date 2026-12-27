"""构建失败通知的纯函数单测：字段解析、阶段提取、链接生成与正文渲染。

不触发网络：通知脚本里的 API/Webhook 调用都在 main 流程外，测试只覆盖可判定的解析层。
"""
from __future__ import annotations

import urllib.parse

from scripts.failure_notify import (
    build_defect_url,
    extract_traceback,
    failed_stages,
    parse_coverage,
    parse_junit_failures,
    parse_pytest_failure_count,
    render_markdown,
    webhook_body,
)

JUNIT_XML = """<?xml version="1.0" encoding="utf-8"?>
<testsuites>
  <testsuite name="pytest" tests="10" failures="2" errors="1" skipped="0" time="3.2">
    <testcase classname="tests.test_agent" name="test_ok" />
    <testcase classname="tests.test_agent" name="test_bad">
      <failure message="assert 1 == 2" />
    </testcase>
  </testsuite>
</testsuites>
"""

LOG_TEXT = """
---------- coverage: platform linux, python 3.12 ----------
Name                 Stmts   Miss  Cover
----------------------------------------
src/agent_client.py    120      4    97%
----------------------------------------
TOTAL                  350      7    98%
3 failed, 110 passed, 1 skipped in 12.3s
Traceback (most recent call last):
  File "src/agent_client.py", line 149, in run_agent
ValueError: boom
"""


def _payload() -> dict:
    return {
        "title": "CI 失败 · Python MCP QA Pipeline #42 · main",
        "repo": "owner/repo",
        "branch": "main",
        "commit": "abcdef1234567890",
        "author": "Alice <alice@example.com>",
        "actor": "alice",
        "run_url": "https://github.com/owner/repo/actions/runs/42",
        "report_url": "https://github.com/owner/repo/actions/runs/42#artifacts",
        "defect_url": "https://github.com/owner/repo/issues/new?title=x",
        "failed_jobs": ["build-and-test"],
        "failed_steps": ["build-and-test / Run Pytest Matrix"],
        "failed_tests": {"failed": 3, "total": 10},
        "coverage": "98%",
        "traceback": "Traceback (most recent call last):\nValueError: boom",
        "log_excerpt": "line1\nline2",
        "logs_note": "完整日志见 artifact `failure-notification`",
    }


def test_parse_junit_failures_counts_failures_and_errors(tmp_path) -> None:
    xml = tmp_path / "junit.xml"
    xml.write_text(JUNIT_XML, encoding="utf-8")

    result = parse_junit_failures([xml])

    assert result == {"failed": 3, "total": 10}


def test_parse_junit_missing_returns_none(tmp_path) -> None:
    assert parse_junit_failures([tmp_path / "nope.xml"]) is None


def test_parse_pytest_failure_count_falls_back_to_log(tmp_path) -> None:
    assert parse_pytest_failure_count(LOG_TEXT) == 3
    assert parse_pytest_failure_count("all good") is None


def test_parse_coverage_reads_total_line() -> None:
    assert parse_coverage(LOG_TEXT) == "98%"
    assert parse_coverage("no coverage here") is None


def test_extract_traceback_keeps_last_block() -> None:
    text = "Traceback (most recent call last):\nold\n" + LOG_TEXT

    trace = extract_traceback(text)

    assert trace.startswith("Traceback (most recent call last):")
    assert "ValueError: boom" in trace


def test_failed_stages_only_picks_failed_steps() -> None:
    payload = {
        "jobs": [
            {
                "name": "build-and-test",
                "conclusion": "failure",
                "steps": [
                    {"name": "Lint (ruff)", "conclusion": "success"},
                    {"name": "Run Pytest Matrix", "conclusion": "failure"},
                ],
            },
            {"name": "redteam-hijack", "conclusion": "skipped", "steps": []},
        ]
    }

    jobs, steps, pairs = failed_stages(payload)

    assert jobs == ["build-and-test"]
    assert steps == ["build-and-test / Run Pytest Matrix"]
    assert pairs == [{"job": "build-and-test", "step": "Run Pytest Matrix"}]


def test_defect_url_prefers_template() -> None:
    url = build_defect_url("标题 A", "https://run/42", template="https://jira/bug?summary={title}&link={run_url}")

    assert "https://jira/bug?summary=" in url
    assert urllib.parse.quote("标题 A") in url
    assert "https://run/42" in url


def test_defect_url_falls_back_to_prefilled_issue() -> None:
    url = build_defect_url("CI 失败", "https://run/42", repo="owner/repo")

    assert url.startswith("https://github.com/owner/repo/issues/new?")
    assert "labels=ci-failure" in url


def test_webhook_body_supports_three_channels() -> None:
    assert "text" in webhook_body("md", "t", "text")
    assert webhook_body("md", "t", "dingtalk")["msgtype"] == "markdown"
    assert webhook_body("md", "t", "feishu")["msg_type"] == "text"


def test_render_markdown_contains_required_fields() -> None:
    markdown = render_markdown(_payload())

    for expected in [
        "main",
        "abcdef123456",
        "Alice <alice@example.com>",
        "Run Pytest Matrix",
        "3 个",
        "98%",
        "https://github.com/owner/repo/actions/runs/42#artifacts",
        "https://github.com/owner/repo/issues/new?title=x",
        "ValueError: boom",
    ]:
        assert expected in markdown
