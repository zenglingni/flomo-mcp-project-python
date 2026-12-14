"""
@file test_hallucination.py
@desc 幻觉拦截专项测试：验证"大模型输出不可信"时，Agent 能把错误降级成可读文本并反哺给大模型自我纠正。

测试策略：mock 大模型 + 真实 MCP 子进程（混合手段）。
    1. 只替换 src.agent_client.llm_client.chat.completions.create，让"幻觉"变成可控的输入：
       想测哪种幻觉，就伪造哪一轮 tool_calls，成本低且完全确定。
    2. MCP 侧保持真实（run_agent 会真的拉起 src/server.py 子进程）：
       因为要验证的正是"服务端拒绝非法调用 → Agent 捕获 → 塞回 messages"这条跨进程链路，
       如果把 MCP 也 mock 掉，就变成了自证自话，测不出真实的异常文本长什么样。
    3. 子进程统一注入 FLOMO_API_URL=mock.test，保证不会往真实 flomo 写数据。
覆盖范围：
1. 工具名幻觉：调用不存在的 drop_database，服务端报 Unknown tool，错误需回到上下文。
2. 参数缺失幻觉：工具名正确但 arguments 为空，底层 Pydantic 校验失败，错误需回到上下文。
3. 两轮收敛：第二次大模型不再调工具时，循环必须正常退出（不会多打一轮接口）。
依赖：pytest（asyncio 标记）、unittest.mock（patch / AsyncMock / MagicMock）；
      被替换的模块路径：src.agent_client.llm_client.chat.completions.create；
      真实依赖：src/agent_client.py 的 run_agent、src/server.py 子进程（stdio）。
"""
import os
import sys

# 💡 核心修复 1：动态将项目根目录加入 sys.path
# 这样无论是用 `pytest` 运行，还是直接用 `python tests/test_hallucination.py` 运行，
# 都能正确找到 src 目录下的模块，避免 ModuleNotFoundError: No module named 'src'
current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(current_dir)
if project_root not in sys.path:
    sys.path.insert(0, project_root)


# 💡 核心修复 2：屏蔽部分烦人的警告（如 Pydantic 内部的 field 定义警告）
import warnings
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# 💡 导入被测试的真实 Agent 执行函数
# 注意：Agent 逻辑已统一收敛到 agent_client.py，其余 *client*.py 仅是同名入口
from src.agent_client import run_agent

# 待优化点：进程级全局屏蔽所有警告，会把"未来真该关注"的 DeprecationWarning 一起吞掉，
# 排查依赖升级问题时几乎看不到任何信号。
warnings.filterwarnings("ignore")


@pytest.mark.asyncio
# 💡 核心修复 3：这是整个测试最关键的修复！
# 因为 llm_client.chat.completions.create 是一个 async 方法，
# 如果你只用 @patch 替换它，生成的是普通 MagicMock 对象。
# 当代码执行到 `await response` 时，会报错 "object MagicMock can't be used in 'await' expression"。
# 因此，必须加上 new_callable=AsyncMock，告诉 Python："请帮我替换成一个异步的假方法！"
# 💡 路径必须精确到 src.agent_client.llm_client.chat.completions.create：
# agent_client 是模块级单例 AsyncOpenAI 实例，运行时代码沿属性链逐级查找，
# 因此要替换的正是这条链末端的属性；patch openai.AsyncOpenAI.chat 对已创建的实例无效。
@patch("src.agent_client.llm_client.chat.completions.create", new_callable=AsyncMock)
async def test_hallucination_wrong_tool_name(mock_llm_create):
    """
    测试场景 1：大模型幻觉，调用了不存在的工具名 (drop_database)。
    预期：MCP Server 报 Unknown tool 错误，Agent 捕获异常并成功反哺给大模型。

    场景（输入）：第一轮伪造 tool_calls=[drop_database]，第二轮伪造无 tool_calls 的收尾回答。
    预期行为：大模型恰好被调用 2 次；第二次调用携带的上下文里存在 role="tool" 的消息，
              且其内容包含 "Error" 或 "Unknown tool"。
    为什么需要：这是"幻觉不会让 Agent 崩掉"的核心保证。若没有这层拦截，
    一次幻觉就会让 run_agent 抛异常退出，用户看到的是整条链路中断；
    同时它也防止"错误信息被吞成空字符串"，否则大模型永远学不会纠正自己。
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
    # side_effect 传列表 = 每次调用依次取一个，第 3 次再调会抛 StopIteration，
    # 因此列表长度天然限定了"最多允许几次 LLM 往返"，能额外暴露多余的重试。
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
    # 待优化点：这里用下标 1 写死"第二轮"，若 run_agent 将来增加重试/反思轮次，索引会失配甚至越界。
    second_call_args = mock_llm_create.call_args_list[1]
    messages_sent_to_llm = second_call_args[1]["messages"]
    
    # 在上下文中，寻找 role="tool" 的那条消息（即工具执行结果）
    # 用 next 而非 [0]：messages 里还有 user / assistant 消息，硬的索引会随实现调整而失效
    tool_msg = next(m for m in messages_sent_to_llm if m["role"] == "tool")
    
    print(f"\n✅ 成功拦截幻觉工具，反哺报文: {tool_msg['content']}")
    
    # 断言：反哺的报错信息中，必须包含 "Error" 或 "Unknown tool"
    # 只有包含这些信息，大模型才能知道错在哪，并在下一轮自我纠正。
    # 待优化点："或"条件偏松：即使文案只含 "Unknown tool" 不含 "Error" 也能通过，
    # 建议改成对 _execute_tool 返回格式的精确断言。
    assert "Error" in tool_msg["content"] or "Unknown tool" in tool_msg["content"]


@pytest.mark.asyncio
# 同样使用 AsyncMock 修复 await 报错
@patch("src.agent_client.llm_client.chat.completions.create", new_callable=AsyncMock)
async def test_hallucination_missing_params(mock_llm_create):
    """
    测试场景 2：大模型幻觉，调用了正确的工具，但缺少必填参数。
    预期：MCP Server 底层的 Pydantic 校验失败，Agent 捕获并反哺 ValidationError。

    场景（输入）：第一轮伪造 write_note + arguments="{}"（缺 content），第二轮伪造收尾回答。
    预期行为：大模型恰好被调用 2 次；role="tool" 的消息内容包含 "Error" 或 "content"。
    为什么需要：工具名正确但参数缺失是最高频的幻觉形态，且它发生在"服务端 Schema 校验"这一层，
    与工具名不存在走的是完全不同的异常路径。这条用例专门看住那条路径，
    防止有人把 call_tool 的异常直接放行（那样 Agent 会整段崩掉）。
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
    # 注意：写操作走的是真实子进程 + mock 地址，不会产生任何真实笔记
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
