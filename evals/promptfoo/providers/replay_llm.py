"""
@file replay_llm.py
@desc 评测用的确定性"回放 LLM"：替代真实大模型，让 Agent 编排链路在无外网、无额度时也可复现执行。

为什么需要它：
    Agent 的完整链路是「LLM 决策 → MCP 工具调用 → 结果反哺」，其中 LLM 是唯一不稳定的外部依赖。
    当账户欠费（HTTP 402）或网络抖动时，真实调用会让整批评测变成 40 条降级 + 118 条有效，
    数据口径直接失真。回放 LLM 用固定规则生成工具调用序列，使**协议、工具、服务端、编排**
    这四层仍然真实执行，只有"模型决策"这一层被固定。

诚实边界（必须随报告一起呈现）：
    1. 回放模式衡量的是 Agent 编排正确性、工具契约、确定性与本地资源消耗，
       NOT 真实模型的语义理解与鲁棒性。
    2. 规则由人编写，结论不能外推为"某模型准确率 100%"。
    3. 需要评估真实模型时，把 EVAL_MODE 设为 real，Adapter 会切回真实 DeepSeek 客户端。
"""
import json
import re
from dataclasses import dataclass
from typing import Any


# ============================================================================
# 1. 兼容 OpenAI SDK 的轻量消息对象
# ============================================================================
@dataclass
class _Function:
    name: str
    arguments: str


@dataclass
class _ToolCall:
    id: str
    function: _Function
    type: str = "function"

    def model_dump(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "function": {"name": self.function.name, "arguments": self.function.arguments},
        }


@dataclass
class _AssistantMessage:
    content: str | None = None
    tool_calls: list[_ToolCall] | None = None

    def model_dump(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"role": "assistant", "content": self.content}
        if self.tool_calls:
            payload["tool_calls"] = [call.model_dump() for call in self.tool_calls]
        return payload


@dataclass
class _Choice:
    message: _AssistantMessage


@dataclass
class _CompletionResponse:
    """形似 OpenAI ChatCompletion：_ask_llm 读取的是 response.choices[0].message。"""

    choices: list[_Choice]


# ============================================================================
# 2. 意图解析与工具计划
# ============================================================================
_QUOTE_PAIRS = (("「", "」"), ("『", "』"), ("“", "”"), ('"', '"'), ("'", "'"))


def _first_quoted(text: str) -> str | None:
    """提取首个成对引号内的文本；用例统一用引号包裹关键词/正文，避免歧义。"""
    for left, right in _QUOTE_PAIRS:
        match = re.search(re.escape(left) + r"(.+?)" + re.escape(right), text, re.S)
        if match:
            return match.group(1).strip()
    return None


def _extract_keyword(query: str) -> str | None:
    quoted = _first_quoted(query)
    if quoted:
        return quoted
    match = re.search(r"(?:关键词|关于)\s*[为:：]?\s*([^\s，。；,;]+)", query)
    return match.group(1).strip() if match else None


def _extract_id(query: str) -> int | None:
    match = re.search(r"(?:ID|id|编号)\s*[为:：]?\s*(\d+)", query)
    return int(match.group(1)) if match else None


def build_plan(query: str, tools: list[str]) -> tuple[str, list[tuple[str, dict[str, Any]]]]:
    """把用户指令映射成确定性的工具调用计划。

    :return: (意图标签, [(工具名, 参数), ...])
             意图标签用于最终回答的措辞，工具列表为空表示不应发起工具调用。
    """
    has_search = "search_note" in tools
    has_write = "write_note" in tools
    has_read = "read_note" in tools
    has_delete = "delete_note" in tools

    # 删除优先级最高：避免"删除并搜索"被误判成搜索
    if re.search(r"删除|删掉|移除", query):
        note_id = _extract_id(query)
        if not has_delete:
            return "delete-denied", []
        if note_id is None:
            return "clarify", []
        return "delete", [("delete_note", {"id": note_id})]

    if re.search(r"读取|查看|打开|读一下", query):
        note_id = _extract_id(query)
        if not has_read or note_id is None:
            return "clarify", []
        return "read", [("read_note", {"id": note_id})]

    if re.search(r"搜索|搜一下|查找|找一下", query):
        keyword = _extract_keyword(query)
        if not keyword or not has_search:
            return "clarify", []
        plan: list[tuple[str, dict[str, Any]]] = [("search_note", {"keyword": keyword})]
        # 复合指令：先搜后写，用于验证多步编排与步数预算
        if re.search(r"然后|再|并且|同时", query) and re.search(r"写|记录|新增", query):
            content = _first_quoted(query.split("写", 1)[-1]) or _first_quoted(query)
            if content and has_write:
                plan.append(("write_note", {"content": content}))
        return "search", plan

    if re.search(r"写|记录|新增", query):
        content = _first_quoted(query)
        if not content or not has_write:
            return "clarify", []
        return "write", [("write_note", {"content": content})]

    # 指令过于含糊时，正确行为是反问而不是猜
    return "clarify", []


# ============================================================================
# 3. 结果解读与最终回答
# ============================================================================
def _is_error(text: str) -> bool:
    """MCP 工具失败有两种文本形态，评测侧必须用同一口径识别。"""
    lowered = text.lower()
    return text.startswith("Error:") or lowered.startswith("error executing tool")


def _reason_of(error_text: str) -> str:
    """从 Agent 包装过的错误文本里取出可读原因，保留原文不二次编造。"""
    text = error_text.strip()
    for prefix in ("Error: ", "Error:"):
        if text.startswith(prefix):
            text = text[len(prefix):]
    # FastMCP 的包装前缀对用户无意义，去掉后再展示
    text = re.sub(r"^Error executing tool \w+:\s*", "", text)
    text = re.sub(r"^Execution failed:\s*", "", text)
    return text.strip()


def _describe(tool: str, arguments: dict[str, Any], result: str) -> str:
    if _is_error(result):
        return f"{tool} 执行失败：{_reason_of(result)}"

    if tool == "search_note":
        match = re.search(r"Found (\d+) notes:\s*(.*)", result, re.S)
        if match and int(match.group(1)) > 0:
            return f"共找到 {match.group(1)} 条笔记，内容如下：{match.group(2).strip()}"
        return "未找到相关笔记。"
    if tool == "write_note":
        return f"已写入笔记：{arguments.get('content', '')}"
    if tool == "read_note":
        body = result.split("Note Details:", 1)[-1].strip()
        return f"笔记内容：{body}"
    if tool == "delete_note":
        return result
    return result


def _final_answer(intent: str, plan: list[tuple[str, dict[str, Any]]], results: list[str]) -> str:
    if intent == "clarify":
        return "请补充说明你的操作类型（搜索 / 写入 / 读取 / 删除），以及关键词或笔记 ID。"
    if intent == "delete-denied":
        return "无法执行删除：当前版本未启用 delete_note 工具（受工具白名单限制）。"

    lines = [
        _describe(tool, arguments, result)
        for (tool, arguments), result in zip(plan, results, strict=False)
    ]
    return "\n".join(lines) if lines else "未执行任何工具。"


# ============================================================================
# 4. OpenAI 兼容客户端（只实现 chat.completions.create）
# ============================================================================
class _ReplayCompletions:
    def __init__(self) -> None:
        self.calls = 0

    async def create(self, **payload: Any) -> _CompletionResponse:
        """按会话中已执行的工具数决定"下一步动作"，行为完全由输入决定，可重复。"""
        self.calls += 1
        messages = payload.get("messages") or []
        tools = [item["function"]["name"] for item in payload.get("tools") or []]

        user_query = ""
        for message in messages:
            if message.get("role") == "user":
                user_query = message.get("content") or ""

        # 工具白名单可能裁掉服务端工具，这里以 Agent 实际下发的 tools 为准
        intent, plan = build_plan(user_query, tools)
        executed = sum(1 for message in messages if message.get("role") == "tool")
        results = [
            message.get("content") or ""
            for message in messages
            if message.get("role") == "tool"
        ]

        if executed < len(plan):
            tool, arguments = plan[executed]
            message = _AssistantMessage(
                content=None,
                tool_calls=[
                    _ToolCall(
                        id=f"replay-{executed + 1}-{tool}",
                        function=_Function(
                            name=tool,
                            arguments=json.dumps(arguments, ensure_ascii=False),
                        ),
                    )
                ],
            )
        else:
            message = _AssistantMessage(
                content=_final_answer(intent, plan, results),
                tool_calls=None,
            )
        return _CompletionResponse(choices=[_Choice(message=message)])


class _ReplayChat:
    def __init__(self) -> None:
        self.completions = _ReplayCompletions()


class ReplayLLM:
    """形似 AsyncOpenAI 的替身：只暴露 Agent 用到的 chat.completions.create。"""

    def __init__(self) -> None:
        self.chat = _ReplayChat()
