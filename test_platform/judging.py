"""结果判定：工具轨迹对齐、通过与否、失败建议选择。

设计边界（MVP 口径，写进帮助页）
--------------------------------
- 只判「工具名序列 + 是否有最终回答」，不做参数级语义比对；
- 判定是纯函数，不读库、不调模型，因此同一份 trace 永远得到同一结论；
- 期望序列按**保序子序列**对齐：真实模型多调只读工具（搜索/读取）属于合理探索，
  不算失败；但多调写/删这类副作用工具仍然判失败，避免"测试把自己的数据删了"。
"""
from __future__ import annotations

from typing import Any

from test_platform.config import SUGGESTIONS

# 只读工具：允许真实模型在达成目标前额外调用（如先 read 确认再 delete）
READ_ONLY_TOOLS = {"search_note", "read_note"}

# 判失败的种类；extra_readonly 只做展示，不影响结论
FAILING_KINDS = {"missing", "extra", "changed", "no_answer"}

KIND_LABELS = {
    "ok": "一致",
    "missing": "缺失",
    "extra": "多余",
    "changed": "参数不同",
    "extra_readonly": "多余（只读，不阻断）",
    "no_answer": "没有最终回答",
}


def diff_tools(expected: list[str], actual: list[str]) -> list[dict[str, Any]]:
    """按保序子序列对齐两侧工具序列，产出差异行。

    规则：

    - 期望为空：实际中任何调用都算 ``extra``——"无关问题不该调工具"的用例必须严格；
    - 期望非空：期望必须按原顺序全部出现，缺一个即 ``missing``；
    - 实际多出来的调用若属于只读工具记 ``extra_readonly``（不判失败），否则记 ``extra``。

    :return: 每行 ``{"expected", "actual", "kind"}``
    """
    if not expected:
        return [{"expected": None, "actual": tool, "kind": "extra"} for tool in actual]

    rows: list[dict[str, Any]] = []
    cursor = 0
    for tool in actual:
        if cursor < len(expected) and tool == expected[cursor]:
            rows.append({"expected": tool, "actual": tool, "kind": "ok"})
            cursor += 1
        elif tool in READ_ONLY_TOOLS:
            rows.append({"expected": None, "actual": tool, "kind": "extra_readonly"})
        else:
            rows.append({"expected": None, "actual": tool, "kind": "extra"})
    for tool in expected[cursor:]:
        rows.append({"expected": tool, "actual": None, "kind": "missing"})
    return rows


def evaluate(expected_tools: list[str], trace: list[dict[str, Any]], answer: str | None) -> dict[str, Any]:
    """判定一条用例是否通过。

    :param expected_tools: 用例声明的期望工具序列（保序）
    :param trace: Agent 实际调用轨迹，元素含 ``tool`` 字段
    :param answer: 最终回答；None 或空串视为没有产出
    :return: ``{"ok", "kinds", "diffs", "actual"}``
    """
    actual = [str(item.get("tool", "")) for item in trace if item.get("tool")]
    diffs = diff_tools(expected_tools, actual)
    kinds = {row["kind"] for row in diffs if row["kind"] != "ok"}
    if not answer:
        kinds.add("no_answer")
    return {"ok": not (kinds & FAILING_KINDS), "kinds": sorted(kinds), "diffs": diffs, "actual": actual}


def suggestion_for(kinds: list[str] | set[str]) -> str:
    """按优先级挑一条三段式建议；无失败时返回空串。"""
    for kind in ("no_answer", "missing", "extra", "changed"):
        if kind not in kinds:
            continue
        if kind == "no_answer":
            return SUGGESTIONS["no_answer"]
        if kind == "changed":
            return SUGGESTIONS["mismatch"]
        return SUGGESTIONS[kind]
    return ""


__all__ = ["KIND_LABELS", "diff_tools", "evaluate", "suggestion_for"]
