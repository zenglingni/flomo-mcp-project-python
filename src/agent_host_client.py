"""
@file agent_host_client.py
@desc 带有全量报文打印（Raw Payload）的 Agent 客户端。
用于开发调试，能让你在终端看到完整的 LLM API 报文和 MCP 生命周期报文。
"""
import os
import asyncio
import json
from dotenv import load_dotenv
from openai import AsyncOpenAI
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# 1. 加载 .env 文件中的环境变量（DEEPSEEK_API_KEY 等）
load_dotenv()

# 2. 初始化异步的 OpenAI 客户端
# 💡 原理：因为我们的 Agent 运行在 asyncio 事件循环中，且底层 MCP 也是基于异步管道的。
# 如果这里用同步客户端 `OpenAI`，网络请求会阻塞整个事件循环，导致 MCP 管道通信卡死。
llm_client = AsyncOpenAI(
    api_key=os.getenv("DEEPSEEK_API_KEY"),
    base_url=os.getenv("DEEPSEEK_BASE_URL")
)
MODEL_NAME = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")

# ============================================================================
# 💡 辅助函数：将字典美化打印为 JSON 格式
# ============================================================================
def print_json(title: str, data: dict):
    print(f"\n{'='*15} 📨 {title} {'='*15}")
    # ensure_ascii=False 保证中文能正常打印（否则会显示成 \uXXXX 乱码）
    print(json.dumps(data, indent=2, ensure_ascii=False))
    print("="*50)

async def run_agent():
    # ========================================================================
    # 💡 阶段一：准备 MCP Server 启动参数
    # ========================================================================
    server_params = StdioServerParameters(
        command="python",
        args=["./server.py"],
        # 强制注入 mock 测试环境，防止 Agent 调试时往真实的 flomo 乱写脏数据
        env={**os.environ, "FLOMO_API_URL": "https://mock.test"}
    )

    print("⏳ 正在启动 MCP Server 子进程...")
    
    # 💡 原理：stdio_client 会 spawn 一个真实的子进程。
    # 它返回两个流：read_stream (读取子进程的 stdout) 和 write_stream (写入子进程的 stdin)。
    # 底层报文按行 (\n) 切割，严格遵守 JSON-RPC 2.0 规范。
    async with stdio_client(server_params) as (read_stream, write_stream):
        
        # 💡 原理：ClientSession 封装了底层 JSON-RPC 的报文拼装和解析。
        async with ClientSession(read_stream, write_stream) as session:
            
            # =================================================================
            # 💡 阶段二：MCP 协议握手 (initialize)
            # =================================================================
            # 💡 坑点回顾：官方 SDK 把报文藏在黑盒里了，我们在这里手动构造并打印，用于调试。
            print_json("Agent -> MCP Server (initialize Request)", {
                "jsonrpc": "2.0",
                "id": 1, # 必须有 id，用于响应配对
                "method": "initialize",
                "params": {
                    "protocolVersion": "0.1.0",
                    "capabilities": {},
                    # ⚠️ 深水区：这里的 version 字段绝对不能少，否则底层 Pydantic 校验会报 422 错误
                    "clientInfo": {"name": "debug-agent", "version": "1.0.0"}
                }
            })

            # 真实发起握手请求（SDK 会在底层发送上面的报文并等待响应）
            init_result = await session.initialize()

            # 打印 Server 的真实响应报文
            print_json("MCP Server -> Agent (initialize Response)", {
                "jsonrpc": "2.0",
                "id": 1,
                "result": {
                    "protocolVersion": init_result.protocolVersion,
                    "capabilities": {"tools": {}}, # Server 声明它具备 tools 能力
                    "serverInfo": {
                        "name": init_result.serverInfo.name,
                        "version": init_result.serverInfo.version
                    }
                }
            })

            # =================================================================
            # 💡 阶段三：获取工具列表 (tools/list)
            # =================================================================
            print_json("Agent -> MCP Server (tools/list Request)", {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/list"
            })

            # 真实获取工具列表
            mcp_tools_resp = await session.list_tools()

            # 打印 Server 返回的工具列表响应
            tools_schema_list = []
            for t in mcp_tools_resp.tools:
                tools_schema_list.append({
                    "name": t.name,
                    "description": t.description,
                    "inputSchema": t.inputSchema # 包含了参数类型、必填项等 JSON Schema 定义
                })
            
            print_json("MCP Server -> Agent (tools/list Response)", {
                "jsonrpc": "2.0",
                "id": 2,
                "result": {"tools": tools_schema_list}
            })

            # =================================================================
            # 💡 阶段四：格式转换 (MCP Schema -> OpenAI Tools)
            # =================================================================
            # 将 MCP 返回的 pydantic 模型，转换为 DeepSeek(OpenAI) 能看懂的字典格式
            openai_tools = [{
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description or "",
                    "parameters": t.inputSchema
                }
            } for t in mcp_tools_resp.tools]

            # 模拟用户输入复合指令
            user_query = "帮我搜一下关于 MCP 的笔记，如果有的话，再帮我写一条新笔记，内容是：Agent 通信测试成功"
            print(f"\n👤 用户提问: {user_query}")
            
            # 💡 核心机制：messages 是 Agent 的短期记忆库。
            # 大模型是无状态的，每次请求都必须把完整历史发给它。
            messages = [{"role": "user", "content": user_query}]

            step = 1
            # 限制最大思考步数，防止大模型陷入“无限调工具”的死循环
            while step <= 5:
                print(f"\n--- 🔄 第 {step} 轮思考 ---")
                
                # ============================================================
                # 💡 阶段五：请求大模型 (HTTP Request)
                # ============================================================
                req_payload = {
                    "model": MODEL_NAME,
                    "messages": messages,     # 包含用户提问和之前的工具调用结果
                    "tools": openai_tools,    # 告诉大模型有什么武器可用
                    "tool_choice": "auto"     # auto: 让大模型自主决定是否调用工具
                }
                print_json("Agent -> DeepSeek (HTTP Request)", req_payload)

                try:
                    # 真实发起 HTTP 请求
                    response = await llm_client.chat.completions.create(**req_payload)
                except Exception as e:
                    print(f"❌ API 请求失败 (可能是网络断开或余额不足): {e}")
                    break

                llm_msg = response.choices[0].message
                
                # 💡 强制规范：必须把大模型的回复塞回 messages 历史中。
                # 如果是调工具，必须包含完整的 tool_calls 信息（特别是 id），否则下一轮会失忆。
                messages.append(llm_msg.model_dump())

                print_json("DeepSeek -> Agent (HTTP Response)", llm_msg.model_dump())

                # 💡 退出条件：大模型返回了普通文本（没有 tool_calls），说明思考结束。
                if not llm_msg.tool_calls:
                    print(f"\n✨ Agent 最终回答:\n{llm_msg.content}")
                    break

                # ============================================================
                # 💡 阶段六：执行大模型请求的工具调用 (MCP tools/call)
                # ============================================================
                for tool_call in llm_msg.tool_calls:
                    fn_name = tool_call.function.name
                    
                    # 💡 坑点：大模型返回的 arguments 是一个 "JSON 字符串"，而不是字典！
                    # 必须用 json.loads() 解析，否则传给底层会直接报错。
                    fn_args = json.loads(tool_call.function.arguments)
                    
                    # 打印发给 MCP Server 的真实 JSON-RPC 报文
                    print_json("Agent -> MCP Server (tools/call Request)", {
                        "jsonrpc": "2.0",
                        "id": tool_call.id, # 这个 id 必须带上，用于后续反哺结果时配对
                        "method": "tools/call",
                        "params": {"name": fn_name, "arguments": fn_args}
                    })

                    try:
                        # 通过 MCP 管道发起真实调用
                        tool_result = await session.call_tool(fn_name, fn_args)
                        result_text = tool_result.content[0].text
                        
                        print_json("MCP Server -> Agent (tools/call Response)", {
                            "jsonrpc": "2.0",
                            "id": tool_call.id,
                            "result": {"content": [{"type": "text", "text": result_text}]}
                        })

                        # 💡 核心闭环：把工具执行成功的结果，伪装成 role: "tool" 塞回历史
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": result_text
                        })
                    except Exception as e:
                        # 💡 协议规范：如果是业务报错，不要断开 JSON-RPC，而是标记 isError: True
                        error_msg = f"Error: {str(e)}"
                        print_json("MCP Server -> Agent (Error JSON-RPC)", {
                            "jsonrpc": "2.0",
                            "id": tool_call.id,
                            "result": {"content": [{"type": "text", "text": error_msg}], "isError": True}
                        })
                        
                        # 把报错信息反哺给大模型，触发自我纠错
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": error_msg
                        })
                
                step += 1
            
            if step > 5:
                print("⚠️ 达到最大推理步数，强制中断，防止死循环。")

if __name__ == "__main__":
    asyncio.run(run_agent())