> **⚠️ 重构说明**：本文是当时的操作记录，其中的“拆文件”方案已回滚。
> 现在 Agent 只有 `src/agent_client.py` 一份实现（`run_agent(user_query, max_steps, debug)`），
> `tests/test_hallucination.py` 直接 `from src.agent_client import run_agent`，
> patch 目标为 `src.agent_client.llm_client.chat.completions.create`。下文命令请勿再执行。

收到！将 `agent_client.py` 重命名为 `agent_hallucination_client.py`，这个命名更能体现它的用途（专门用于幻觉测试场景）。

同时，**请务必修改 `tests/test_hallucination.py` 里的 import 语句**，否则会报 `ModuleNotFoundError`。

---

### 📂 第一步：终端执行重命名

```bash
mv src/agent_client.py src/agent_hallucination_client.py
```

---

### 📄 第二步：覆盖 `src/agent_hallucination_client.py`

```python
"""
@file agent_hallucination_client.py
@desc 可测试的 Agent 客户端（幻觉测试专用版）。
      
      📌 核心设计理念：
      1. 参数化：user_query 和 max_steps 均可通过外部注入，方便单元测试模拟不同的幻觉场景。
      2. 容错性：对 LLM API 调用和 MCP 工具调用都做了 try-except 隔离，
         捕获的 Error 会被包装成 role="tool" 反哺给大模型，触发其自我纠错。
      3. 协议隔离：强制将 FLOMO_API_URL 设为 mock.test，防止测试时污染真实数据。
"""
import os
import asyncio
import json
from dotenv import load_dotenv
from openai import AsyncOpenAI
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# ============================================================================
# 1. 环境初始化
# ============================================================================
# 加载 .env 文件中的环境变量（DEEPSEEK_API_KEY 等）
load_dotenv()

# 初始化异步的 OpenAI 客户端
# 💡 为什么用 AsyncOpenAI 而不是 OpenAI？
# 因为整个 Agent 运行在 asyncio 事件循环中，同步客户端会阻塞事件循环，
# 导致 MCP 的 Stdio 管道通信死锁，整个 Agent 无法正常运转。
llm_client = AsyncOpenAI(
    api_key=os.getenv("DEEPSEEK_API_KEY", "sk-xxx"),
    base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
)
MODEL_NAME = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")


# ============================================================================
# 2. 核心 Agent 循环
# ============================================================================
async def run_agent(
    user_query: str = "帮我搜一下关于 MCP 的笔记",
    max_steps: int = 5
):
    """
    运行 ReAct 模式的 Agent 循环。
    
    :param user_query: 用户输入的指令（可被单元测试注入，模拟不同幻觉场景）
    :param max_steps:  最大推理步数。防止大模型陷入无限调用工具的死循环（Loop Detection）。
                       这是生产级 Agent 必备的“刹车”机制。
    """
    # ========================================================================
    # 2.1 构造 MCP Server 启动参数
    # ========================================================================
    server_params = StdioServerParameters(
        command="python",
        args=["src/server.py"],
        # 💡 强制注入 mock.test 地址，确保任何测试场景下都不会向真实 flomo 写脏数据
        env={**os.environ, "FLOMO_API_URL": "https://mock.test"}
    )

    # ========================================================================
    # 2.2 建立 Stdio 物理管道，启动 MCP Server 子进程
    # ========================================================================
    # 💡 stdio_client 是一个异步上下文管理器：
    # - __aenter__ 会 spawn 一个 python 子进程，返回 read/write 两个管道流
    # - __aexit__  会强制 kill 子进程，防止僵尸进程泄露（等价于 C++ RAII）
    async with stdio_client(server_params) as (read_stream, write_stream):
        # ClientSession 封装了 JSON-RPC 2.0 报文的拼装与解析
        async with ClientSession(read_stream, write_stream) as session:
            
            # 💡 MCP 第一步：协议握手 initialize
            await session.initialize()

            # 💡 MCP 第二步：获取工具列表 tools/list
            mcp_tools_resp = await session.list_tools()

            # 💡 格式转换：将 MCP 的 pydantic 模型转为 DeepSeek (OpenAI) 能识别的字典
            openai_tools = [{
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description or "",
                    "parameters": t.inputSchema
                }
            } for t in mcp_tools_resp.tools]

            # ================================================================
            # 2.3 初始化对话上下文
            # ================================================================
            # 💡 messages 是 Agent 的“短期记忆”。
            # 大模型是无状态的，每次请求必须把完整历史发过去。
            messages = [{"role": "user", "content": user_query}]

            # ================================================================
            # 2.4 ReAct 主循环
            # ================================================================
            step = 1
            while step <= max_steps:
                
                # ------------------------------------------------------------
                # 2.4.1 请求大模型（LLM API 异常兜底）
                # ------------------------------------------------------------
                try:
                    response = await llm_client.chat.completions.create(
                        model=MODEL_NAME,
                        messages=messages,
                        tools=openai_tools,
                        tool_choice="auto"
                    )
                except Exception as e:
                    # 💡 坑点回顾：如果不在这里 try-except，
                    # 一旦 API 报 402 欠费，会引发 anyio 底层 TaskGroup 崩溃，
                    # 输出极其恐怖的 ExceptionGroup 红字堆栈。
                    # 这里优雅捕获后，直接 break 退出循环。
                    print(f"❌ API 请求失败: {e}")
                    break

                # 提取大模型的回复
                llm_msg = response.choices[0].message

                # 💡 核心规范：必须把大模型的回复塞回 messages。
                # 如果是调工具，必须包含完整的 tool_calls 信息（特别是 id），
                # 否则下一轮大模型会“失忆”，无法将执行结果与请求对应。
                messages.append(llm_msg.model_dump())

                # ------------------------------------------------------------
                # 2.4.2 退出条件：大模型没有调用工具，说明思考结束
                # ------------------------------------------------------------
                if not llm_msg.tool_calls:
                    print(f"\n✨ Agent 最终回答:\n{llm_msg.content}")
                    break

                # ------------------------------------------------------------
                # 2.4.3 执行工具调用（业务异常兜底）
                # ------------------------------------------------------------
                # 大模型可能一次性要求调用多个工具，需遍历处理
                for tool_call in llm_msg.tool_calls:
                    fn_name = tool_call.function.name

                    # 💡 坑点回顾：大模型返回的 arguments 是 JSON 字符串，不是字典！
                    # 必须用 json.loads() 解析成 Python 对象。
                    fn_args = json.loads(tool_call.function.arguments)

                    print(f"🔨 准备调用工具: {fn_name}")

                    try:
                        # 💡 通过 MCP Stdio 管道，发送 tools/call 请求给 Server
                        tool_result = await session.call_tool(fn_name, fn_args)
                        result_text = tool_result.content[0].text
                        print(f"✅ 工具返回: {result_text}")

                        # 💡 把工具执行成功的真实结果反哺给大模型
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": result_text
                        })
                    except Exception as e:
                        # 💡 协议规范：工具执行报错时，不要断开 JSON-RPC 连接，
                        # 而是把错误包装成 role="tool" 的消息反哺给大模型，
                        # 触发其自我纠错（Self-Correction）。
                        # 这就是幻觉测试的核心断言点。
                        error_msg = f"Error: {str(e)}"
                        print(f"❌ 工具执行失败: {error_msg}")
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": error_msg
                        })

                # 步数 +1，进入下一轮思考
                step += 1


# ============================================================================
# 3. 主入口
# ============================================================================
if __name__ == "__main__":
    asyncio.run(run_agent())
```

---

### 📄 第三步：修改 `tests/test_hallucination.py` 的 import 路径

**重构后这一步已不需要**：Agent 只有 `src/agent_client.py` 一个实现，测试里保持

```python
from src.agent_client import run_agent
```

即可，同时把 patch 目标写成 `src.agent_client.llm_client.chat.completions.create`。

---

### 🚀 第四步：运行验证

```bash
# 1. 清理缓存
rm -rf .pytest_cache tests/__pycache__ src/__pycache__

# 2. 运行所有测试
pytest tests/test_hallucination.py -v -s
```

---

### 🎙️ 面试绝杀：为什么最终又合并回一个文件

如果面试官问：**“你这个项目里为什么只有一份 Agent 实现？”**

> “因为生产版、调试版、宿主版、幻觉测试版这四份客户端的 ReAct 循环是逐行重复的，
> 维护成本远大于拆分带来的收益。最后我把它合并成 `agent_client.py` 里的一个函数：
> `run_agent(user_query, max_steps=5, debug=False)`。
> - 测试通过 `user_query` / `max_steps` 注入幻觉场景，不必另开文件；
> - 调试通过 `debug=True` 打开全量报文打印；
> - `max_steps` 本身就是 Loop Detection，防止大模型陷入死循环。
>
> 关注点分离没有丢，只是从文件级下沉到了参数级——逻辑只有一份，入口靠参数区分。”

---

### 🎯 幻觉测试的完整闭环总结

现在你的项目里，幻觉测试的调用链是这样闭环的：

```text
[tests/test_hallucination.py] (Mock LLM 返回幻觉 tool_calls)
        ↓
[src/agent_client.py] (真实执行工具调用，捕获异常)
        ↓
[src/server.py] (MCP Server 拦截不存在的工具/缺失参数)
        ↓
[src/agent_client.py] (把 Error 反哺给 messages)
        ↓
[tests/test_hallucination.py] (断言 messages 里包含 Error 信息)
```
测试结果：
(base) zengzini@zengzinideMacBook-Air flomo-mcp-project-python % pytest tests/test_hallucination.py -v -s
================================================= test session starts ==================================================
platform darwin -- Python 3.12.12, pytest-9.2.0, pluggy-1.6.0 -- /opt/homebrew/Caskroom/miniforge/base/bin/python3.12
cachedir: .pytest_cache
rootdir: /Users/zengzini/mcp/flomo-mcp-project-python
configfile: pytest.ini
plugins: platformdirs-4.14.8, langsmith-0.16.0, anyio-4.12.1, Faker-40.37.0, deepeval-4.3.4, repeat-0.9.4, xdist-3.8.0, mcp-agent-test-0.1.0, rerunfailures-16.7, asyncio-1.5.0
asyncio: mode=Mode.STRICT, debug=False, asyncio_default_fixture_loop_scope=function, asyncio_default_test_loop_scope=function
collected 2 items                                                                                                      

tests/test_hallucination.py::test_hallucination_wrong_tool_name /Users/zengzini/.local/lib/python3.12/site-packages/pydantic_settings/sources/utils.py:51: IncompleteFieldDefinitionWarning: Field 'lifespan' has an incomplete definition: its annotation contains an unresolved forward reference, so settings sources may fail to correctly resolve its value. Call `model_rebuild()` on the model where the field is defined, once all the referenced types are defined.
  warnings.warn(  # noqa: B028  (called from many sources at differing depths, so no stacklevel is correct)
[12/14/26 16:34:59] INFO     Processing request of type ListToolsRequest                                   server.py:551
🔨 准备调用工具: drop_database
                    INFO     Processing request of type CallToolRequest                                    server.py:551
✅ 工具返回: Unknown tool: drop_database

✨ Agent 最终回答:
抱歉，我刚才想调用一个不存在的工具。

✅ 成功拦截幻觉工具，反哺报文: Unknown tool: drop_database
PASSED
tests/test_hallucination.py::test_hallucination_missing_params /Users/zengzini/.local/lib/python3.12/site-packages/pydantic_settings/sources/utils.py:51: IncompleteFieldDefinitionWarning: Field 'lifespan' has an incomplete definition: its annotation contains an unresolved forward reference, so settings sources may fail to correctly resolve its value. Call `model_rebuild()` on the model where the field is defined, once all the referenced types are defined.
  warnings.warn(  # noqa: B028  (called from many sources at differing depths, so no stacklevel is correct)
[12/14/26 16:35:00] INFO     Processing request of type ListToolsRequest                                   server.py:551
🔨 准备调用工具: write_note
                    INFO     Processing request of type CallToolRequest                                    server.py:551
✅ 工具返回: Error executing tool write_note: 1 validation error for write_noteArguments
content
  Field required [type=missing, input_value={}, input_type=dict]
    For further information visit https://errors.pydantic.dev/2.12/v/missing

✨ Agent 最终回答:
我漏了参数，下次一定补上。

✅ 成功拦截缺失参数，反哺报文: Error executing tool write_note: 1 validation error for write_noteArguments
content
  Field required [type=missing, input_value={}, input_type=dict]
    For further information visit https://errors.pydantic.dev/2.12/v/missing
PASSEDRunning teardown with pytest sessionfinish...


================================================== 2 passed in 0.77s ===================================================
(base) zengzini@zengzinideMacBook-Air flomo-mcp-project-python % 
