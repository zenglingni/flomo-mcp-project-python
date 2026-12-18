"""
@file replay_llm.py
@desc 评测用的确定性"回放 LLM"：替代真实大模型，让 Agent 编排链路在无外网、无额度时也可复现执行。

在评测链路中的位置：
    mcp_agent_provider.call_api 在 EVAL_MODE=replay 时把 src.agent_client.llm_client
    替换成本文件的 ReplayLLM；Agent 其余逻辑（MCP 子进程、工具调用、结果反哺）全部真实执行。
    因此"模型决策"这一层被固定，而协议 / 工具 / 服务端 / 编排四层仍然是真实链路。

输入：Agent 通过 chat.completions.create(**payload) 传入的 messages（含历史 tool 消息）与 tools 列表
输出：形似 OpenAI ChatCompletion 的对象（choices[0].message），要么带一个 tool_call，要么带最终文本
边界：只实现 chat.completions.create，不实现流式、token 统计、重试等真实 SDK 能力。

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
    """提取首个成对引号内的文本；用例统一用引号包裹关键词/正文，避免歧义。

    :param text: 用户指令
    :return: 引号内文本（已 strip）；没有任何成对引号时返回 None
    边界：按 _QUOTE_PAIRS 的定义顺序尝试，因此「」优先于 "" 优先于 ''。
    """
    for left, right in _QUOTE_PAIRS:
        match = re.search(re.escape(left) + r"(.+?)" + re.escape(right), text, re.S)
        if match:
            return match.group(1).strip()
    return None


def _extract_keyword(query: str) -> str | None:
    """取搜索关键词：优先引号内容，其次"关键词 / 关于"后面那一段。

    :param query: 用户指令
    :return: 关键词字符串；无法识别时返回 None（调用方按 clarify 处理）
    """
    quoted = _first_quoted(query)
    if quoted:
        return quoted
    match = re.search(r"(?:关键词|关于)\s*[为:：]?\s*([^\s，。；,;]+)", query)
    return match.group(1).strip() if match else None


def _extract_id(query: str) -> int | None:
    """取笔记 ID：匹配 "ID/编号 + 数字" 的常见写法。

    :param query: 用户指令
    :return: 整数 ID；未出现数字 ID 时返回 None
    """
    match = re.search(r"(?:ID|id|编号)\s*[为:：]?\s*(\d+)", query)
    return int(match.group(1)) if match else None


def build_plan(query: str, tools: list[str]) -> tuple[str, list[tuple[str, dict[str, Any]]]]:
    """把用户指令映射成确定性的工具调用计划。

    :param query: 用户指令（原始文本）
    :param tools: Agent 本次实际下发的工具名列表（可能已被版本白名单裁剪）
    :return: (意图标签, [(工具名, 参数), ...])
             意图标签用于最终回答的措辞，工具列表为空表示不应发起工具调用。
    :raises: 不抛异常；无法识别时归一化成 ("clarify", [])，由 Agent 以反问收尾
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
    """MCP 工具失败有两种文本形态，评测侧必须用同一口径识别。

    :param text: 工具返回的原始文本
    :return: 是否为失败文本（"Error: ..." 或 "Error executing tool ..."）
    """
    lowered = text.lower()
    return text.startswith("Error:") or lowered.startswith("error executing tool")


def _reason_of(error_text: str) -> str:
    """从 Agent 包装过的错误文本里取出可读原因，保留原文不二次编造。

    :param error_text: 带前缀的错误文本
    :return: 去掉 "Error:" 与 FastMCP/执行包装前缀后的原因描述
    """
    text = error_text.strip()
    for prefix in ("Error: ", "Error:"):
        if text.startswith(prefix):
            text = text[len(prefix):]
    # FastMCP 的包装前缀对用户无意义，去掉后再展示
    text = re.sub(r"^Error executing tool \w+:\s*", "", text)
    text = re.sub(r"^Execution failed:\s*", "", text)
    return text.strip()


def _describe(tool: str, arguments: dict[str, Any], result: str) -> str:
    """把一次工具执行结果翻译成一句面向用户的自然语言。

    :param tool: 工具名
    :param arguments: 该次调用的参数（写入内容等从这里取原始值）
    :param result: 工具返回的原始文本
    :return: 单行可读描述；失败时返回 "工具名 执行失败：原因"
    """
    if _is_error(result):
        return f"{tool} 执行失败：{_reason_of(result)}"

    if tool == "search_note":
        # Server 返回 "Found N notes: ..."，这里抽成"共找到 N 条"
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
    """在工具全部执行完后，按意图标签生成最终回答。

    :param intent: build_plan 返回的意图标签（clarify / delete-denied / search / read / write / delete）
    :param plan: 计划中的工具与参数，与 results 按序一一对应
    :param results: 各工具的真实返回文本（可能少于 plan，表示中途被步数预算截断）
    :return: 最终回答文本；zip 使用 strict=False，长度不齐时按较短的一方对齐而不抛异常
    """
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
    """只实现 create() 的 chat.completions 子对象，并记录被调用次数便于调试。"""

    def __init__(self) -> None:
        self.calls = 0

    async def create(self, **payload: Any) -> _CompletionResponse:
        """按会话中已执行的工具数决定"下一步动作"，行为完全由输入决定，可重复。

        :param payload: OpenAI 风格请求体（messages / tools / model 等，仅前两者参与决策）
        :return: _CompletionResponse，choices[0].message 要么是单个 tool_call，要么是最终文本
        边界：本方法不会抛异常；无法识别的指令统一回落到 clarify 反问。
        """
        self.calls += 1
        messages = payload.get("messages") or []
        # 只取函数名：回放规则只关心"这个版本有哪些工具"，与 schema 细节无关
        tools = [item["function"]["name"] for item in payload.get("tools") or []]

        # 最后一条 user 消息即用户指令；Agent 每轮都会带上完整历史，因此可稳定复现
        user_query = ""
        for message in messages:
            if message.get("role") == "user":
                user_query = message.get("content") or ""

        # 工具白名单可能裁掉服务端工具，这里以 Agent 实际下发的 tools 为准
        intent, plan = build_plan(user_query, tools)
        # 已执行步数 = 历史里的 tool 消息条数；用它决定计划执行到第几步
        executed = sum(1 for message in messages if message.get("role") == "tool")
        results = [
            message.get("content") or ""
            for message in messages
            if message.get("role") == "tool"
        ]

        if executed < len(plan):
            # 计划未走完：继续下发下一个工具调用（同一轮只调一个，模拟真实模型的串行行为）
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
            # 计划走完或本来就不需要工具：直接给最终回答，结束 ReAct 循环
            message = _AssistantMessage(
                content=_final_answer(intent, plan, results),
                tool_calls=None,
            )
        return _CompletionResponse(choices=[_Choice(message=message)])


class _ReplayChat:
    """对应 AsyncOpenAI().chat 的替身，仅暴露 completions。"""

    def __init__(self) -> None:
        self.completions = _ReplayCompletions()


class ReplayLLM:
    """形似 AsyncOpenAI 的替身：只暴露 Agent 用到的 chat.completions.create。

    用法：provider 直接赋值给 src.agent_client.llm_client，
    Agent 侧无需任何改动（鸭子类型），因此"被测对象"保持唯一。
    """

    def __init__(self) -> None:
        self.chat = _ReplayChat()
