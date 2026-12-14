"""
@file test_agent.py
@desc Agent 客户端（src/agent_client.py）单测。

分层策略：
1. 纯函数 / 辅助函数：直接调用，零依赖。
2. _ask_llm / _execute_tool：用假对象替换 LLM 与 MCP Session，不产生网络与子进程。
3. run_agent：mock LLM，但会真实拉起 MCP Server 子进程，验证 debug 打印与刹车逻辑。
"""
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

# 💡 与其它测试保持一致：动态把项目根目录加入 sys.path
current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(current_dir)
if project_root not in sys.path:
    sys.path.insert(0, project_root)

import pytest

from src import agent_client

LLM_CREATE = "src.agent_client.llm_client.chat.completions.create"


def _fake_llm_message(content: str = "完成", tool_calls=None):
    """构造一个形似 OpenAI ChatCompletionMessage 的假对象。"""
    msg = MagicMock()
    msg.content = content
    msg.tool_calls = tool_calls
    msg.model_dump.return_value = {"role": "assistant", "content": content}
    return msg


# ============================================================================
# 1. 纯函数
# ============================================================================
def test_print_json_keeps_chinese(capfd):
    agent_client.print_json("测试标题", {"key": "中文内容"})
    out = capfd.readouterr().out
    assert "测试标题" in out
    assert "中文内容" in out


def test_build_server_params_uses_current_interpreter():
    params = agent_client._build_server_params()
    assert params.command == sys.executable
    assert params.args == [str(agent_client.SERVER_PATH)]
    # 必须强制注入 mock 地址，防止测试污染真实 flomo
    assert params.env["FLOMO_API_URL"] == agent_client.MOCK_API_URL


def test_to_openai_tools_converts_schema():
    tools = [SimpleNamespace(name="demo", description=None, inputSchema={"type": "object"})]
    converted = agent_client._to_openai_tools(tools)

    assert converted[0]["type"] == "function"
    assert converted[0]["function"]["name"] == "demo"
    assert converted[0]["function"]["description"] == ""  # None 会被兜底成空串
    assert converted[0]["function"]["parameters"] == {"type": "object"}


# ============================================================================
# 2. _ask_llm：成功 / API 异常
# ============================================================================
@pytest.mark.asyncio
@patch(LLM_CREATE, new_callable=AsyncMock)
async def test_ask_llm_success(mock_create):
    fake_msg = _fake_llm_message("好的")
    mock_create.return_value = MagicMock(choices=[MagicMock(message=fake_msg)])

    result = await agent_client._ask_llm([{"role": "user", "content": "hi"}], [], debug=True)

    assert result is fake_msg
    # 完整历史必须原样发给大模型
    assert mock_create.call_args[1]["messages"] == [{"role": "user", "content": "hi"}]
    assert mock_create.call_args[1]["tool_choice"] == "auto"


@pytest.mark.asyncio
@patch(LLM_CREATE, new_callable=AsyncMock)
async def test_ask_llm_api_failure_returns_none(mock_create):
    mock_create.side_effect = RuntimeError("402 余额不足")

    assert await agent_client._ask_llm([], [], debug=False) is None


@pytest.mark.asyncio
@patch(LLM_CREATE, new_callable=AsyncMock)
async def test_ask_llm_empty_choices_returns_none(mock_create):
    """部分网关异常时会返回空 choices，必须兜底成 None，否则 choices[0] 会崩。"""
    mock_create.return_value = MagicMock(choices=[])

    assert await agent_client._ask_llm([], [], debug=False) is None


# ============================================================================
# 3. _execute_tool：成功 / 业务异常包装
# ============================================================================
@pytest.mark.asyncio
async def test_execute_tool_success():
    session = MagicMock()
    session.call_tool = AsyncMock(return_value=MagicMock(content=[MagicMock(text="Found 1 notes")]))

    tool_call = MagicMock(id="call_1")
    tool_call.function.name = "search_note"
    tool_call.function.arguments = '{"keyword": "MCP"}'

    text = await agent_client._execute_tool(session, tool_call, debug=True)

    assert text == "Found 1 notes"
    # arguments 必须从 JSON 字符串解析成字典再传给 MCP
    session.call_tool.assert_awaited_once_with("search_note", {"keyword": "MCP"})


@pytest.mark.asyncio
async def test_execute_tool_failure_wrapped():
    session = MagicMock()
    session.call_tool = AsyncMock(side_effect=RuntimeError("Unknown tool: drop_database"))

    tool_call = MagicMock(id="call_2")
    tool_call.function.name = "drop_database"
    tool_call.function.arguments = "{}"

    text = await agent_client._execute_tool(session, tool_call, debug=False)

    assert text == "Error: Unknown tool: drop_database"


@pytest.mark.asyncio
async def test_execute_tool_invalid_json_arguments():
    """大模型偶尔会吐出非法 JSON，此时只降级本次调用，不能把整个 Agent 带崩。"""
    session = MagicMock()
    session.call_tool = AsyncMock()

    tool_call = MagicMock(id="call_3")
    tool_call.function.name = "search_note"
    tool_call.function.arguments = "{keyword: MCP"  # 缺引号，不是合法 JSON

    text = await agent_client._execute_tool(session, tool_call, debug=False)

    assert text.startswith("Error: 工具参数不是合法 JSON")
    session.call_tool.assert_not_awaited()


@pytest.mark.asyncio
async def test_execute_tool_empty_content():
    """工具成功但没返回任何内容时，要给出明确提示而不是抛 IndexError。"""
    session = MagicMock()
    session.call_tool = AsyncMock(return_value=MagicMock(content=[]))

    tool_call = MagicMock(id="call_4")
    tool_call.function.name = "search_note"
    tool_call.function.arguments = '{"keyword": "MCP"}'

    text = await agent_client._execute_tool(session, tool_call, debug=False)

    assert text == "Error: 工具返回内容为空"


# ============================================================================
# 4. run_agent：debug 全链路 / API 失败 / 最大步数刹车
# ============================================================================
@pytest.mark.asyncio
@patch(LLM_CREATE, new_callable=AsyncMock)
async def test_run_agent_debug_mode_returns_answer(mock_create):
    """debug=True 会走完所有报文打印分支，并真实拉起 MCP Server 子进程。"""
    mock_create.return_value = MagicMock(choices=[MagicMock(message=_fake_llm_message("已处理完成"))])

    answer = await agent_client.run_agent(user_query="随便聊聊", max_steps=1, debug=True)

    assert answer == "已处理完成"


@pytest.mark.asyncio
@patch(LLM_CREATE, new_callable=AsyncMock)
async def test_run_agent_api_failure_returns_none(mock_create):
    mock_create.side_effect = RuntimeError("connect timeout")

    answer = await agent_client.run_agent(user_query="搜 MCP", max_steps=3)

    assert answer is None
    # 失败后立即退出，不能反复重试打接口
    assert mock_create.call_count == 1


@pytest.mark.asyncio
@patch(LLM_CREATE, new_callable=AsyncMock)
async def test_run_agent_stops_at_max_steps(mock_create):
    """大模型每轮都要求调工具、永不收敛时，max_steps 必须强行刹车。"""
    tool_call = MagicMock(id="call_loop")
    tool_call.function.name = "search_note"
    tool_call.function.arguments = '{"keyword": "MCP"}'
    mock_create.return_value = MagicMock(
        choices=[MagicMock(message=_fake_llm_message("", tool_calls=[tool_call]))]
    )

    answer = await agent_client.run_agent(user_query="无限调用", max_steps=2)

    assert answer is None
    assert mock_create.call_count == 2
