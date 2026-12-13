"""
@file agent_client.py
@desc 真实的 AI Agent 客户端。
核心原理：
1. 使用 MCP 官方 SDK 拉起本地的 MCP Server 子进程。
2. 获取 Server 提供的工具列表（Tools），并转换为 OpenAI 标准格式。
3. 将用户的自然语言输入 + 工具列表发给 DeepSeek 大模型。
4. 接收大模型的 tool_calls（工具调用意图），通过 MCP Client 执行真实工具。
5. 将执行结果反哺给大模型，直到大模型生成最终自然语言回答（ReAct 闭环）。
"""
import os
import sys
import asyncio
import json
from dotenv import load_dotenv
from openai import AsyncOpenAI

# 💡 核心导入：MCP SDK 客户端相关模块
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# 加载 .env 中的环境变量
load_dotenv()

# 初始化 DeepSeek 客户端（兼容 OpenAI 协议）
llm_client = AsyncOpenAI(
    api_key=os.getenv("DEEPSEEK_API_KEY", "sk-xxx"),
    base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
)
MODEL_NAME = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")

async def run_agent():
    # 1. 配置如何启动 MCP Server 子进程
    server_params = StdioServerParameters(
        command="python",
        args=["src/server.py"],
        env={
            **os.environ,
            # 强制使用 mock 测试地址，避免 Agent 跑测试时往真实 flomo 乱写数据
            "FLOMO_API_URL": "https://mock.test" 
        }
    )

    print("⏳ 正在启动 MCP Server 并建立通信管道...")
    
    # 2. 建立与 Server 的物理通信管道
    async with stdio_client(server_params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            # 初始化 MCP 协议握手
            await session.initialize()
            print("✅ MCP Server 已就绪！")

            # 3. 获取 Server 提供的工具列表
            mcp_tools_resp = await session.list_tools()
            
            # 将 MCP 的工具 Schema 转换为 DeepSeek (OpenAI) 认识的 Function Calling 格式
            openai_tools = []
            for tool in mcp_tools_resp.tools:
                openai_tools.append({
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description or "",
                        "parameters": tool.inputSchema
                    }
                })
            
            print(f"🔧 已加载 {len(openai_tools)} 个工具: {[t['function']['name'] for t in openai_tools]}")

            # ================================================================
            # 4. 开启多轮对话与 ReAct 循环
            # ================================================================
            user_query = "帮我搜一下关于 MCP 的笔记，如果有的话，再帮我写一条新笔记，内容是：Agent 通信测试成功，标签 #AI"
            print(f"\n👤 用户提问: {user_query}")
            
            messages = [{"role": "user", "content": user_query}]

            while True:
                print("\n🧠 正在等待大模型思考...")
                # 请求 DeepSeek，并带上工具列表
                response = await llm_client.chat.completions.create(
                    model=MODEL_NAME,
                    messages=messages,
                    tools=openai_tools,
                    tool_choice="auto"
                )

                llm_msg = response.choices[0].message
                # 必须把大模型的回复塞回上下文，维持对话记忆
                messages.append(llm_msg.model_dump())

                # 如果大模型没有要求调用工具，说明思考结束，生成最终回答
                if not llm_msg.tool_calls:
                    print(f"\n✨ Agent 最终回答:\n{llm_msg.content}")
                    break

                # ============================================================
                # 5. 执行大模型请求的工具调用 (Function Calling)
                # ============================================================
                for tool_call in llm_msg.tool_calls:
                    fn_name = tool_call.function.name
                    fn_args = json.loads(tool_call.function.arguments)
                    
                    print(f"\n🔨 大模型决定调用工具: [{fn_name}]")
                    print(f"📦 传入参数: {fn_args}")

                    try:
                        # 通过 MCP 客户端向 Server 发起真实调用
                        tool_result = await session.call_tool(fn_name, fn_args)
                        
                        # 提取 Server 返回的文本内容
                        result_text = tool_result.content[0].text
                        print(f"✅ MCP Server 返回: {result_text}")

                        # 💡 核心闭环：把工具执行结果反哺给大模型
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": result_text
                        })
                    except Exception as e:
                        print(f"❌ 工具执行失败: {e}")
                        # 如果工具报错，把错误信息也反哺给大模型，触发自我纠错
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": f"Error: {str(e)}"
                        })

if __name__ == "__main__":
    asyncio.run(run_agent())