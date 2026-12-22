"""M1：表单校验模型（纯函数，不碰数据库）。"""
from __future__ import annotations

from test_platform.models import parse_form


def base(**kwargs):
    data = {
        "id": "de-20",
        "name": "搜索命中",
        "category": "核心功能",
        "severity": "P1",
        "input": "帮我搜索关键词「MCP」的笔记",
        "expected_output": "返回 1 条 MCP 笔记",
        "expected_tools": ["search_note"],
    }
    data.update(kwargs)
    return data


def test_id_is_uppercased():
    case, errors = parse_form(base())
    assert errors == {}
    assert case.id == "DE-20"


def test_invalid_id_reports_field_error():
    case, errors = parse_form(base(id="a"))
    assert case is None
    assert "编号" in errors["id"]


def test_tools_keep_order_and_dedupe():
    case, _ = parse_form(base(expected_tools=["search_note", "write_note", "search_note"]))
    assert case.expected_tools == ["search_note", "write_note"]


def test_unknown_tool_rejected():
    case, errors = parse_form(base(expected_tools=["drop_database"]))
    assert case is None
    assert "未知工具" in errors["expected_tools"]


def test_empty_input_rejected_with_actionable_message():
    case, errors = parse_form(base(input="   "))
    assert case is None
    assert "输入指令不能为空" in errors["input"]


def test_input_length_limit():
    case, errors = parse_form(base(input="x" * 2001))
    assert case is None
    assert "2000" in errors["input"]


def test_unknown_category_rejected():
    case, errors = parse_form(base(category="随便"))
    assert case is None
    assert "类别" in errors["category"]


def test_severity_only_p0_p1():
    case, errors = parse_form(base(severity="P2"))
    assert case is None
    assert "P0 或 P1" in errors["severity"]
