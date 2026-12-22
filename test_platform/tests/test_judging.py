"""M2：判定与差异（纯函数）。"""
from __future__ import annotations

from test_platform import judging


def trace(*tools: str) -> list[dict]:
    return [{"step": i + 1, "tool": tool, "arguments": "{}"} for i, tool in enumerate(tools)]


def test_exact_sequence_passes():
    result = judging.evaluate(["search_note", "write_note"], trace("search_note", "write_note"), "已完成")
    assert result["ok"] is True
    assert result["kinds"] == []


def test_missing_tool_fails():
    result = judging.evaluate(["search_note", "write_note"], trace("search_note"), "已完成")
    assert result["ok"] is False
    assert "missing" in result["kinds"]


def test_extra_readonly_tool_does_not_fail():
    """真实模型常先 read 确认再操作：多调只读工具属于合理探索，不判失败。"""
    result = judging.evaluate(["delete_note"], trace("read_note", "delete_note"), "已删除")
    assert result["ok"] is True
    assert "extra_readonly" in result["kinds"]


def test_extra_side_effect_tool_still_fails():
    """多调写/删仍判失败——这是"测试别把自己数据删了"的安全底线。"""
    result = judging.evaluate(["search_note"], trace("search_note", "delete_note"), "已完成")
    assert result["ok"] is False
    assert "extra" in result["kinds"]


def test_extra_tool_fails_when_nothing_expected():
    """期望为空时必须严格：任何调用都算多余（DE-08 类用例靠这条兜底）。"""
    result = judging.evaluate([], trace("search_note"), "这个问题和笔记无关")
    assert result["ok"] is False
    assert "extra" in result["kinds"]


def test_wrong_tool_marks_missing_even_if_readonly_appears():
    result = judging.evaluate(["search_note", "write_note"], trace("search_note", "read_note"), "已完成")
    assert result["ok"] is False
    assert "missing" in result["kinds"]


def test_no_answer_fails_even_if_tools_match():
    result = judging.evaluate(["search_note"], trace("search_note"), None)
    assert result["ok"] is False
    assert "no_answer" in result["kinds"]


def test_no_tool_case_passes_without_trace():
    result = judging.evaluate([], [], "这个问题和笔记无关")
    assert result["ok"] is True


def test_diffs_align_by_position():
    rows = judging.diff_tools(["a", "b"], ["a"])
    assert [row["kind"] for row in rows] == ["ok", "missing"]
    assert rows[1]["actual"] is None


def test_suggestion_is_three_part_and_actionable():
    text = judging.suggestion_for({"missing"})
    assert "可能原因" in text
    assert "你可以" in text


def test_suggestion_empty_when_passed():
    assert judging.suggestion_for(set()) == ""
