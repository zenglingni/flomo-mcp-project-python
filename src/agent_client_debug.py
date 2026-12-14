"""
@file agent_client_debug.py
@desc 带有全量报文打印（Raw Payload）的 Agent 客户端。
用于开发调试，能让你在终端看到完整的 LLM API 报文和 MCP JSON-RPC 报文。
"""
import os
import asyncio
import json
from dotenv import load_dotenv
from openai import AsyncOpenAI
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# 1. 加载 .env 文件中的环境变量（如 DEEPSEEK_API_KEY）
load_dotenv()

# 2. 初始化异步的 OpenAI 客户端 (DeepSeek 完全兼容 OpenAI 协议)
# 💡 为什么用 AsyncOpenAI？因为我们的 Agent 运行在 asyncio 事件循环中，
# 如果用同步客户端，网络请求会阻塞整个事件循环，导致 MCP 管道通信卡死。
llm_client = AsyncOpenAI(
    api_key=os.getenv("DEEPSEEK_API_KEY"),
    base_url=os.getenv("DEEPSEEK_BASE_URL")
)
MODEL_NAME = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")

# ============================================================================
# 💡 辅助函数：将字典美化打印为 JSON 格式，方便肉眼观察底层报文
# ============================================================================
def print_json(title: str, data: dict):
    print(f"\n{'='*15} 📨 {title} {'='*15}")
    # ensure_ascii=False 保证中文能正常打印（否则会显示成 \uXXXX）
    print(json.dumps(data, indent=2, ensure_ascii=False))
    print("="*50)

async def run_agent():
    # ========================================================================
    # 💡 阶段一：拉起 MCP Server 子进程 (Stdio 管道通信)
    # ========================================================================
    server_params = StdioServerParameters(
        command="python",
        args=["./server.py"],
        # 强制注入 mock 测试环境，防止 Agent 调试时往真实 flomo 写脏数据
        env={**os.environ, "FLOMO_API_URL": "https://mock.test"}
    )

    print("⏳ 正在启动 MCP Server...")
    # stdio_client 是一个异步上下文管理器，它会在后台 spawn 一个子进程
    # 并返回两个流：read_stream (子进程的 stdout) 和 write_stream (子进程的 stdin)
    async with stdio_client(server_params) as (read_stream, write_stream):
        # ClientSession 封装了 MCP 的 JSON-RPC 协议逻辑
        async with ClientSession(read_stream, write_stream) as session:
            # 💡 MCP 第一步：握手 (initialize)
            # 发送初始化请求，协商协议版本，告诉 Server 我是谁。
            # Server 会返回它支持的能力（capabilities，比如 tools）
            await session.initialize()
            
            # 💡 MCP 第二步：获取工具列表 (tools/list)
            mcp_tools_resp = await session.list_tools()
            
            # 💡 核心转换：将 MCP 的 Tool Schema 转换为 OpenAI (DeepSeek) 识别的格式
            # MCP 返回的是 pydantic 模型，我们需要手动提取属性，拼装成大模型能看懂的字典。
            openai_tools = [{
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description or "",
                    "parameters": t.inputSchema # 这里直接复用了 MCP 底层的 JSON Schema
                }
            } for t in mcp_tools_resp.tools]

            user_query = "帮我搜一下关于 MCP 的笔记，如果有的话，再帮我写一条新笔记，内容是：Agent 通信测试成功"
            print(f"\n👤 用户提问: {user_query}")
            
            # 💡 messages 数组是整个 Agent 的记忆库（上下文）。
            # 大模型没有状态，每次请求必须把完整的历史对话发给它。
            messages = [{"role": "user", "content": user_query}]

            # 记录循环次数，防止大模型陷入无限调用工具的死循环（保护机制）
            step = 1
            while step <= 5:
                print(f"\n--- 🔄 第 {step} 轮思考 ---")
                
                # ============================================================
                # 💡 阶段二：Agent 与大模型通信 (HTTP)
                # ============================================================
                req_payload = {
                    "model": MODEL_NAME,
                    "messages": messages, # 包含用户的历史提问和工具执行结果
                    "tools": openai_tools, # 告诉大模型你有什么武器
                    "tool_choice": "auto"  # auto: 让大模型自己决定调不调工具
                }
                print_json("Agent -> DeepSeek (HTTP Request)", req_payload)

                # 真实发起 HTTP 请求给大模型
                try:
                    response = await llm_client.chat.completions.create(**req_payload)
                except Exception as e:
                    print(f"❌ API 请求失败: {e}")
                    break

                # 提取大模型的回复消息
                llm_msg = response.choices[0].message
                
                # 💡 极其关键：必须把大模型的回复（无论它是说话还是调工具）塞回历史。
                # 否则下一轮大模型会“失忆”，不知道之前发生了什么。
                messages.append(llm_msg.model_dump())

                # 打印大模型的响应报文
                res_payload = llm_msg.model_dump()
                print_json("DeepSeek -> Agent (HTTP Response)", res_payload)

                # 💡 退出条件：如果大模型没有要求调用工具，说明它思考结束，可以输出最终回答了。
                if not llm_msg.tool_calls:
                    print(f"\n✨ Agent 最终回答:\n{llm_msg.content}")
                    break

                # ============================================================
                # 💡 阶段三：Agent 与 MCP Server 通信 (JSON-RPC via Stdio)
                # ============================================================
                # 大模型可能在一次回复中要求调用多个工具，需要遍历
                for tool_call in llm_msg.tool_calls:
                    fn_name = tool_call.function.name
                    
                    # 💡 坑点：大模型返回的 arguments 是一个 JSON 字符串，不是字典！
                    # 必须用 json.loads() 解析成 Python 字典才能传给 MCP。
                    fn_args = json.loads(tool_call.function.arguments)
                    
                    # 构造 MCP 底层的 JSON-RPC 报文（仅用于日志展示）
                    mcp_req_payload = {
                        "jsonrpc": "2.0",
                        # 💡 id 必须和 tool_call.id 绑定，用于响应配对
                        "id": tool_call.id, 
                        "method": "tools/call",
                        "params": {
                            "name": fn_name,
                            "arguments": fn_args
                        }
                    }
                    print_json("Agent -> MCP Server (JSON-RPC via Stdio)", mcp_req_payload)

                    # 真实通过 MCP Session 发起底层管道调用
                    try:
                        tool_result = await session.call_tool(fn_name, fn_args)
                        
                        # MCP 返回的 content 是一个数组，里面可能有 text、image 等，这里我们取第一个文本。
                        result_text = tool_result.content[0].text
                        
                        # 构造 MCP 底层的响应报文（仅用于日志展示）
                        mcp_res_payload = {
                            "jsonrpc": "2.0",
                            "id": tool_call.id,
                            "result": {"content": [{"type": "text", "text": result_text}]}
                        }
                        print_json("MCP Server -> Agent (JSON-RPC via Stdio)", mcp_res_payload)

                        # 💡 核心闭环：将工具执行结果作为 role: "tool" 塞回记忆库
                        # 必须带上 tool_call_id，大模型才知道这是哪个工具的返回结果
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": result_text
                        })
                    except Exception as e:
                        # 如果工具执行崩溃（比如抛出了 ValueError）
                        error_msg = f"Error: {str(e)}"
                        mcp_err_payload = {
                            "jsonrpc": "2.0",
                            "id": tool_call.id,
                            # 💡 注意：即使报错，也是放在 result 里，并标记 isError: True。
                            # 这样大模型能看到报错信息并自我纠错，而不会导致协议直接断开。
                            "result": {"content": [{"type": "text", "text": error_msg}], "isError": True}
                        }
                        print_json("MCP Server -> Agent (Error JSON-RPC)", mcp_err_payload)
                        
                        # 把报错信息反哺给大模型
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": error_msg
                        })
                
                # 一轮工具执行完毕，步数加一，进入下一轮循环，让大模型根据工具结果继续思考
                step += 1
            
            if step > 5:
                print("⚠️ 达到最大推理步数，强制中断，防止死循环。")

if __name__ == "__main__":
    asyncio.run(run_agent())
