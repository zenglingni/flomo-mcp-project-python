import sys
import os

# 💡 核心修复 1：动态将项目根目录加入 sys.path
# 这样无论是用 `pytest` 运行，还是直接用 `python tests/test_hallucination.py` 运行，
# 都能正确找到 src 目录下的模块，避免 ModuleNotFoundError: No module named 'src'
current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(current_dir)
if project_root not in sys.path:
    sys.path.insert(0, project_root)

import pytest
import json
from unittest.mock import patch, MagicMock, AsyncMock

# 💡 导入被测试的真实 Agent 执行函数
# 注意：这里导入的是重命名后的 agent_hallucination_client
from src.agent_hallucination_client import run_agent

# 💡 核心修复 2：屏蔽部分烦人的警告（如 Pydantic 内部的 field 定义警告）
import warnings
warnings.filterwarnings("ignore")


@pytest.mark.asyncio
# 💡 核心修复 3：这是整个测试最关键的修复！
# 因为 llm_client.chat.completions.create 是一个 async 方法，
# 如果你只用 @patch 替换它，生成的是普通 MagicMock 对象。
# 当代码执行到 `await response` 时，会报错 "object MagicMock can't be used in 'await' expression"。
# 因此，必须加上 new_callable=AsyncMock，告诉 Python："请帮我替换成一个异步的假方法！"
@patch("src.agent_hallucination_client.llm_client.chat.completions.create", new_callable=AsyncMock)
async def test_hallucination_wrong_tool_name(mock_llm_create):
    """
    测试场景 1：大模型幻觉，调用了不存在的工具名 (drop_database)。
    预期：MCP Server 报 Unknown tool 错误，Agent 捕获异常并成功反哺给大模型。
    """
    
    # ========================================================================
    # 1. 伪造大模型的第一次响应（产生幻觉）
    # ========================================================================
    # 伪造一个工具调用的对象，包含 id、名字、参数
    fake_tool_call = MagicMock()
    fake_tool_call.id = "call_hallucination_1"
    fake_tool_call.function.name = "drop_database"  # 💡 故意写一个不存在的工具
    fake_tool_call.function.arguments = "{}"
    
    # 将工具调用塞入大模型的 message 对象中
    fake_msg_1 = MagicMock()
    fake_msg_1.tool_calls = [fake_tool_call]
    
    # ========================================================================
    # 2. 伪造大模型的第二次响应（看到报错后认怂）
    # ========================================================================
    fake_msg_2 = MagicMock()
    fake_msg_2.tool_calls = None  # 没有工具调用了，代表思考结束
    fake_msg_2.content = "抱歉，我刚才想调用一个不存在的工具。"
    
    # ========================================================================
    # 3. 配置 Mock 的返回值序列（按顺序吐出刚才伪造的两次响应）
    # ========================================================================
    # 💡 这里返回的依然是普通 MagicMock，但因为我们上面用了 AsyncMock，
    # 当 llm_client 被 await 时，它会自动将这个结果包装并返回。
    mock_llm_create.side_effect = [
        MagicMock(choices=[MagicMock(message=fake_msg_1)]),
        MagicMock(choices=[MagicMock(message=fake_msg_2)])
    ]
    
    # ========================================================================
    # 4. 执行真实的 Agent 业务逻辑
    # ========================================================================
    # 💡 这里调用的是真实的 run_agent。
    # 因为大模型被 Mock 了，所以它不会发真实的 HTTP 请求。
    # 但是，它会真实地拉起 MCP Server 子进程，并通过 Stdio 发送 "drop_database" 的调用请求。
    # MCP Server 收到后，会发现没有这个工具，并抛出异常。
    # Agent 内部的 try-except 会捕获这个异常，并把 Error 塞回 messages。
    await run_agent(user_query="帮我删库", max_steps=2)
    
    # ========================================================================
    # 5. 核心断言：验证幻觉拦截与错误反哺
    # ========================================================================
    # 首先，大模型应该被调用了两次（第一次产生幻觉，第二次看到报错后认怂）
    assert mock_llm_create.call_count == 2
    
    # 提取第二次调用大模型时，传给它的 messages 上下文
    second_call_args = mock_llm_create.call_args_list[1]
    messages_sent_to_llm = second_call_args[1]["messages"]
    
    # 在上下文中，寻找 role="tool" 的那条消息（即工具执行结果）
    tool_msg = next(m for m in messages_sent_to_llm if m["role"] == "tool")
    
    print(f"\n✅ 成功拦截幻觉工具，反哺报文: {tool_msg['content']}")
    
    # 断言：反哺的报错信息中，必须包含 "Error" 或 "Unknown tool"
    # 只有包含这些信息，大模型才能知道错在哪，并在下一轮自我纠正。
    assert "Error" in tool_msg["content"] or "Unknown tool" in tool_msg["content"]


@pytest.mark.asyncio
# 同样使用 AsyncMock 修复 await 报错
@patch("src.agent_hallucination_client.llm_client.chat.completions.create", new_callable=AsyncMock)
async def test_hallucination_missing_params(mock_llm_create):
    """
    测试场景 2：大模型幻觉，调用了正确的工具，但缺少必填参数。
    预期：MCP Server 底层的 Pydantic 校验失败，Agent 捕获并反哺 ValidationError。
    """
    
    # ========================================================================
    # 1. 伪造大模型的第一次响应（忘记传参数）
    # ========================================================================
    fake_tool_call = MagicMock()
    fake_tool_call.id = "call_hallucination_2"
    fake_tool_call.function.name = "write_note"  # 这次工具名对了
    fake_tool_call.function.arguments = "{}"     # 💡 但故意缺少必填的 content
    
    fake_msg_1 = MagicMock()
    fake_msg_1.tool_calls = [fake_tool_call]
    
    # ========================================================================
    # 2. 伪造大模型的第二次响应（看到报错后认怂）
    # ========================================================================
    fake_msg_2 = MagicMock()
    fake_msg_2.tool_calls = None
    fake_msg_2.content = "我漏了参数，下次一定补上。"

    # ========================================================================
    # 3. 配置 Mock 的返回值序列
    # ========================================================================
    mock_llm_create.side_effect = [
        MagicMock(choices=[MagicMock(message=fake_msg_1)]),
        MagicMock(choices=[MagicMock(message=fake_msg_2)])
    ]

    # ========================================================================
    # 4. 执行真实的 Agent 业务逻辑
    # ========================================================================
    # Agent 会带着空参数去调 write_note，底层会报参数校验失败
    await run_agent(user_query="帮我写个空笔记", max_steps=2)

    # ========================================================================
    # 5. 核心断言
    # ========================================================================
    assert mock_llm_create.call_count == 2
    
    second_call_args = mock_llm_create.call_args_list[1]
    messages_sent_to_llm = second_call_args[1]["messages"]
    tool_msg = next(m for m in messages_sent_to_llm if m["role"] == "tool")
    
    print(f"\n✅ 成功拦截缺失参数，反哺报文: {tool_msg['content']}")
    
    # 断言：反哺的报错信息中，必须包含底层的校验错误提示（如 Error 或 content）
    assert "Error" in tool_msg["content"] or "content" in tool_msg["content"]