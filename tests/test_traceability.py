"""追溯脚本纯函数单测：指纹、版本解析、差异归类与清单渲染。"""
from __future__ import annotations

from scripts.traceability import categorize, fingerprint, parse_pin, render_manifest, sha256_file, short


def _metadata(**overrides) -> dict:
    """最小元数据骨架，测试按需覆盖字段。"""
    base = {
        "build": {"run_number": "42", "workflow": "Python MCP QA Pipeline", "event": "push", "url": ""},
        "git": {"commit": "abcdef1234567890", "branch": "main"},
        "dependencies": {"fingerprint": "d" * 64},
        "reports": {"count": 3, "files": []},
        "coverage": {"value": "98%", "source": "run-logs"},
        "model": {"name": "deepseek-flash"},
        "judge": {"framework": "deepeval", "version": "==4.3.7", "model": "deepseek-chat", "fingerprint": "j" * 64},
        "samples": {"count": 27, "fingerprint": "s" * 64},
        "rules": {"count": 6, "fingerprint": "r" * 64},
        "fingerprints": {
            "commit": "abcdef1234567890",
            "deps": "d" * 64,
            "model": "deepseek-flash@https://api.deepseek.com",
            "judge": "j" * 64,
            "samples": "s" * 64,
            "rules": "r" * 64,
        },
    }
    base.update(overrides)
    return base


def test_short_sha() -> None:
    assert short("abcdef1234567890") == "abcdef123456"
    assert short("abcdef1234567890", 7) == "abcdef1"
    assert short("") == ""


def test_sha256_and_fingerprint_change_with_content(tmp_path) -> None:
    sample = tmp_path / "sample.json"
    sample.write_text('{"a": 1}', encoding="utf-8")
    first = fingerprint([sample])

    sample.write_text('{"a": 2}', encoding="utf-8")
    second = fingerprint([sample])

    assert sha256_file(sample) == second["files"][sample.as_posix()]
    assert first["fingerprint"] != second["fingerprint"]


def test_fingerprint_empty_when_no_files(tmp_path) -> None:
    assert fingerprint([tmp_path / "missing.json"]) == {"fingerprint": "", "files": {}}


def test_parse_pin_supports_pinned_and_ranged() -> None:
    text = "deepeval==4.3.7\nopenai>=1.0.0\n"

    assert parse_pin(text, "deepeval") == "==4.3.7"
    assert parse_pin(text, "openai") == ">=1.0.0"
    assert parse_pin(text, "not-exist") == ""


def test_categorize_detects_each_dimension() -> None:
    previous = _metadata()
    current = _metadata(
        fingerprints={
            "commit": "newsha0000000",
            "deps": "x" * 64,
            "model": "deepseek-chat@https://api.deepseek.com",
            "judge": "y" * 64,
            "samples": "z" * 64,
            "rules": "w" * 64,
        }
    )

    flags = {item["category"]: item["changed"] for item in categorize(previous, current)}

    assert flags == {
        "代码变更": "true",
        "依赖变更": "true",
        "模型变更": "true",
        "Judge 组件变更": "true",
        "评测样本变更": "true",
        "红队规则变更": "true",
    }


def test_categorize_reports_identical_builds() -> None:
    meta = _metadata()
    flags = {item["category"]: item["changed"] for item in categorize(meta, meta)}

    assert set(flags.values()) == {"false"}


def test_render_manifest_contains_traceability_keys() -> None:
    markdown = render_manifest(_metadata(), [])

    for expected in [
        "构建号",
        "`42`",
        "`abcdef1234567890`",
        "`main`",
        "依赖指纹",
        "deepseek-flash",
        "deepeval ==4.3.7",
        "27 个文件",
        "6 个文件",
        "98%",
        "traceability-{构建号}-{commit}",
    ]:
        assert expected in markdown


def test_render_manifest_marks_changes() -> None:
    meta = _metadata()
    diffs = categorize(meta, _metadata(fingerprints={**meta["fingerprints"], "samples": "z" * 64}))

    markdown = render_manifest(meta, diffs)

    assert "与上一次构建对比" in markdown
    assert "评测样本变更" in markdown
    assert "⚠️ 变化" in markdown
