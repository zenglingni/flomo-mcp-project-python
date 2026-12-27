"""
@file agent_client.py
@desc ReAct Agent 客户端（项目里唯一的 Agent 实现）。

一次 run_agent 调用会走完下面这条完整链路：
    用户指令
      → 拉起 MCP Server 子进程（stdio 管道）
      → 握手 initialize，拉取 tools/list
      → 把 MCP 工具转成 OpenAI Function Calling 格式
      → 请求 DeepSeek，拿到 tool_calls
      → 通过 MCP 执行真实工具，把结果反哺给大模型
      → 直到大模型不再调工具，输出最终回答（ReAct 闭环）

设计约束：
1. 全异步。MCP 的 stdio 管道和 LLM 的 HTTP 请求共用同一个事件循环，
   任何同步阻塞调用都会把管道卡死，所以客户端、管道、工具调用全部用 async。
2. 失败不崩溃。大模型是"不可信输入源"，它的返回可能出现空 choices、非法 JSON 参数、
   调用不存在的工具，这些都必须被降级成可读文本，而不是让整个 Agent 抛异常退出。
"""
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionMessage

try:  # 以 src.agent_client 方式导入（pytest / python -m）
    from .security import load_env_safely, sanitize_subprocess_env
except ImportError:  # pragma: no cover - 仅 python src/agent_client.py 直接运行时命中
    from security import load_env_safely, sanitize_subprocess_env  # pragma: no cover

# ============================================================================
# 1. 常量与全局客户端
# ============================================================================
# 💡 用绝对路径定位 Server 入口：无论从项目根目录还是任意子目录启动，都能找到它
PROJECT_ROOT = Path(__file__).resolve().parent.parent
SERVER_PATH = PROJECT_ROOT / "src" / "server.py"

# 💡 加载 .env（DEEPSEEK_API_KEY / DEEPSEEK_BASE_URL / FLOMO_API_URL 等）。
# 若 .env 被替换成符号链接，这里会拒绝加载并输出 SECURITY_ALERT，防止配置被劫持。
load_env_safely(PROJECT_ROOT / ".env")

# 💡 演示/测试统一走 mock 地址，避免 Agent 运行时往真实 flomo 写入脏数据
MOCK_API_URL = "https://mock.test"

DEFAULT_QUERY = (
    "帮我搜一下关于 MCP 的笔记，如果有的话，再帮我写一条新笔记，"
    "内容是：Agent 通信测试成功，标签 #AI"
)

# DeepSeek 完全兼容 OpenAI 协议，因此直接复用 AsyncOpenAI。
# 💡 必须用 AsyncOpenAI：同步客户端会阻塞事件循环，导致 MCP 管道通信死锁。
# 💡 用 `or` 而不是 os.getenv 的默认值：GitHub Actions 在未配置 secret 时会把变量写成
#    空字符串而不是删除变量，此时 os.getenv(key, "sk-xxx") 仍返回 ""，而 openai 新版
#    对空 Key 会在构造时抛 OpenAIError，导致不调用模型的离线门禁 / 单测在 import 阶段就失败。
_LLM_API_KEY = os.getenv("DEEPSEEK_API_KEY") or "sk-xxx"
llm_client = AsyncOpenAI(
    api_key=_LLM_API_KEY,
    base_url=os.getenv("DEEPSEEK_BASE_URL") or "https://api.deepseek.com",
)
MODEL_NAME = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")


def print_json(title: str, data: dict) -> None:
    """把完整报文格式化打印到终端，仅在 debug 模式调用。

    :param title: 报文标题，用于在长日志里快速定位阶段
    :param data:  待打印的字典（HTTP 报文或 JSON-RPC 报文）
    """
    print(f"\n{'=' * 15} 📨 {title} {'=' * 15}")
    # ensure_ascii=False 保证中文正常显示（否则会变成 \uXXXX 乱码）
    print(json.dumps(data, indent=2, ensure_ascii=False))
    print("=" * 50)


# ============================================================================
# 2. 内部工具函数（把长流程拆成可单独理解、可单独测试的小步骤）
# ============================================================================
def _build_server_params() -> StdioServerParameters:
    """构造"如何启动 MCP Server 子进程"的参数。

    用 sys.executable 而不是裸 "python"，保证 CI 里启动的就是当前解释器；
    env 显式注入 FLOMO_API_URL，覆盖 .env 中的真实地址。

    💡 启动前先做环境净化（防环境变量/动态库劫持）：
    - 剥离 LD_PRELOAD、DYLD_INSERT_LIBRARIES、PYTHONPATH、代理变量；
    - 剥离子进程不需要的模型 Key，最小权限；
    - PATH 固定为当前解释器目录，恶意同名 python 无法抢先命中。

    :return: 供 stdio_client 使用的启动参数
    """
    child_env, _alerts = sanitize_subprocess_env(os.environ)
    child_env["FLOMO_API_URL"] = MOCK_API_URL
    return StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER_PATH)],
        env=child_env,
    )


def _to_openai_tools(mcp_tools: list[Any]) -> list[dict[str, Any]]:
    """把 MCP 的工具定义转成 OpenAI Function Calling 需要的结构。

    MCP 返回的是 pydantic 模型，其中 inputSchema 本身就是标准 JSON Schema，
    因此可以直接搬到 parameters 字段，大模型据此生成调用参数。

    :param mcp_tools: session.list_tools() 返回的 pydantic 工具列表
    :return: OpenAI tools 数组
    """
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                # description 可能为 None，统一兜底成空串，避免下游做二次判空
                "description": tool.description or "",
                "parameters": tool.inputSchema,
            },
        }
        for tool in mcp_tools
    ]


async def _ask_llm(
    messages: list[dict],
    tools: list[dict[str, Any]],
    debug: bool,
    failures: list[str] | None = None,
) -> ChatCompletionMessage | None:
    """请求一次大模型。

    边界处理：
    - HTTP 层异常（断网、402 欠费、限流）：打印后返回 None，由调用方结束循环。
    - 返回体 choices 为空（部分代理/网关异常时会这样）：同样返回 None，
      否则继续取 choices[0] 会抛 IndexError，把整个 ReAct 循环带崩。

    :param failures: 可选的失败原因收集容器。HTTP 异常写入 "llm_http_error: ..."，
                     空 choices 写入 "llm_empty_choices"。调用方据此把"基础设施故障"
                     与"模型行为失败"分开统计——否则欠费导致的空回答会被误判成模型不听话。
                     不传时行为与之前完全一致。
    :return: 大模型的 message 对象；任何异常情况返回 None
    """
    payload = {
        "model": MODEL_NAME,
        "messages": messages,   # 完整历史：大模型无状态，每次都全量发送
        "tools": tools,         # 告诉大模型有哪些工具可调
        "tool_choice": "auto",  # auto：由大模型自主决定是否调用工具
    }
    if debug:
        print_json("Agent -> DeepSeek (HTTP Request)", payload)

    try:
        response = await llm_client.chat.completions.create(**payload)
    except Exception as e:
        # 💡 不在这里兜底的话，402 欠费/断网会引发 anyio TaskGroup 崩溃，堆栈极难读
        print(f"❌ API 请求失败: {e}")
        if failures is not None:
            # 保留异常类型：402 欠费、429 限流、ConnectError 的责任方完全不同
            failures.append(f"llm_http_error: {type(e).__name__}: {e}")
        return None

    if not response.choices:
        print("❌ API 返回了空 choices，无法解析大模型意图")
        if failures is not None:
            failures.append("llm_empty_choices")
        return None

    llm_msg = response.choices[0].message
    if debug:
        print_json("DeepSeek -> Agent (HTTP Response)", llm_msg.model_dump())
    return llm_msg


async def _execute_tool(session: ClientSession, tool_call: Any, debug: bool) -> str:
    """通过 MCP 管道执行一次工具调用，返回可反哺给大模型的文本。

    业务异常不会中断协议连接，而是被包装成 "Error: ..." 文本返回，
    这样大模型能看到错误并自我纠错（这也是幻觉测试的核心断言点）。

    边界处理（大模型输出不可信，三种情况都必须降级而不是抛出）：
    1. arguments 不是合法 JSON → 返回参数解析错误
    2. 工具不存在 / 参数校验失败 → MCP SDK 抛异常，捕获后返回
    3. 工具成功但返回空 content → 返回空内容提示，避免 IndexError

    :return: 工具输出文本，或 "Error: ..." 形式的错误文本
    """
    fn_name = tool_call.function.name

    # 💡 坑点：大模型返回的 arguments 是 JSON 字符串（偶尔还是 None 或非法 JSON），
    # 必须先反序列化；解析失败时只降级本次调用，不影响整个 Agent。
    try:
        fn_args = json.loads(tool_call.function.arguments or "{}")
    except json.JSONDecodeError as e:
        error_text = f"Error: 工具参数不是合法 JSON: {e}"
        print(f"❌ {error_text}")
        return error_text

    if debug:
        print_json(
            "Agent -> MCP Server (tools/call Request)",
            {
                "jsonrpc": "2.0",
                "id": tool_call.id,  # id 用于请求/响应配对
                "method": "tools/call",
                "params": {"name": fn_name, "arguments": fn_args},
            },
        )
    else:
        print(f"\n🔨 调用工具: [{fn_name}] 参数: {fn_args}")

    try:
        tool_result = await session.call_tool(fn_name, fn_args)
    except Exception as e:
        error_text = f"Error: {str(e)}"
        print(f"❌ 工具执行失败: {error_text}")
        return error_text

    # MCP 的 content 是数组（可能含 text/image），这里只取第一个文本块
    if not tool_result.content:
        error_text = "Error: 工具返回内容为空"
        print(f"❌ {error_text}")
        return error_text

    result_text = tool_result.content[0].text
    print(f"✅ MCP Server 返回: {result_text}")
    return result_text


# ============================================================================
# 3. ReAct 主循环
# ============================================================================
async def run_agent(
    user_query: str = DEFAULT_QUERY,
    max_steps: int = 5,
    debug: bool = False,
    system_prompt: str | None = None,
    allowed_tools: set[str] | None = None,
    trace: list[dict[str, Any]] | None = None,
    failures: list[str] | None = None,
) -> str | None:
    """运行 ReAct 模式的 Agent 循环，返回大模型的最终回答文本。

    :param user_query:   用户指令。单测会注入它来模拟各种幻觉场景。
    :param max_steps:    最大推理步数，充当 Loop Detection 刹车，防止死循环。
    :param debug:        是否打印 LLM HTTP 报文与 MCP JSON-RPC 报文。
    :param system_prompt: 可选的系统提示词，用于注入版本化的行为约束（默认不注入）。
    :param allowed_tools: 可选工具白名单，None 表示放行服务端暴露的全部工具。
    :param trace:        可选的轨迹收集容器；传入后按工具调用顺序追加执行记录，
                         供评测侧统计工具链路、错误分布与耗时，不改变返回值。
    :param failures:     可选的失败原因收集容器。返回 None 时，调用方无法从返回值判断
                         是"LLM 层故障"还是"跑满步数"，只能笼统记成 no_final_answer；
                         传入后会把原因写入（llm_http_error / llm_empty_choices /
                         max_steps_exhausted），使基础设施故障与模型行为失败可分开统计。
                         不传时行为与之前完全一致。
    :return: 大模型的最终自然语言回答；API 失败或跑满步数时返回 None。
    """
    if debug:
        print("⏳ 正在启动 MCP Server 并建立通信管道...")

    final_answer: str | None = None

    # 建立与 Server 的物理通信管道：read_stream 读子进程 stdout，write_stream 写 stdin
    async with stdio_client(_build_server_params()) as (read_stream, write_stream):
        # ClientSession 负责 JSON-RPC 2.0 报文的拼装与解析
        async with ClientSession(read_stream, write_stream) as session:
            # ---- 步骤 1：协议握手 ----
            init_result = await session.initialize()
            if debug:
                print_json(
                    "MCP Server -> Agent (initialize Response)",
                    {
                        "serverInfo": {
                            "name": init_result.serverInfo.name,
                            "version": init_result.serverInfo.version,
                        }
                    },
                )

            # ---- 步骤 2：拉取工具列表并转换格式 ----
            mcp_tools = (await session.list_tools()).tools
            openai_tools = _to_openai_tools(mcp_tools)
            # 💡 版本化策略：白名单在 Agent 侧生效，因此即便服务端暴露了危险工具，
            # 被裁剪的版本也无法调用它——这是"工具治理"而不是"提示词约束"。
            if allowed_tools is not None:
                openai_tools = [
                    tool
                    for tool in openai_tools
                    if tool["function"]["name"] in allowed_tools
                ]

            if debug:
                print_json(
                    "MCP Server -> Agent (tools/list Response)",
                    {
                        "tools": [
                            {
                                "name": t.name,
                                "description": t.description,
                                "inputSchema": t.inputSchema,
                            }
                            for t in mcp_tools
                        ]
                    },
                )
            else:
                loaded_names = [t["function"]["name"] for t in openai_tools]
                print(f"🔧 已加载 {len(openai_tools)} 个工具: {loaded_names}")

            # ---- 步骤 3：初始化对话记忆 ----
            print(f"\n👤 用户提问: {user_query}")
            messages: list[dict] = []
            if system_prompt:
                # 💡 系统提示作为版本差异注入点，放在首条；不传时协议与行为完全不变
                messages.append({"role": "system", "content": system_prompt})
            messages.append({"role": "user", "content": user_query})

            # ---- 步骤 4：ReAct 循环（最多 max_steps 轮）----
            for step in range(1, max_steps + 1):
                print(f"\n🧠 第 {step} 轮思考中...")

                llm_msg = await _ask_llm(messages, openai_tools, debug, failures)
                if llm_msg is None:
                    break  # API 层失败，直接结束，不重试（避免无限打接口）

                # 💡 必须把大模型的回复塞回上下文；调工具时其中包含 tool_calls 与 id
                messages.append(llm_msg.model_dump())

                # 退出条件：没有 tool_calls，说明大模型认为任务已完成
                if not llm_msg.tool_calls:
                    final_answer = llm_msg.content
                    print(f"\n✨ Agent 最终回答:\n{final_answer}")
                    break

                # 大模型可能一次要求调用多个工具，逐个执行并反哺结果
                for tool_call in llm_msg.tool_calls:
                    result_text = await _execute_tool(session, tool_call, debug)
                    if trace is not None:
                        # 💡 工具失败有两种形态：Agent 自己包装的 "Error: ..."，
                        # 以及 MCP 框架返回的 "Error executing tool ...: Execution failed: ..."。
                        # 只看 "Error:" 前缀会把后者误记成成功，导致评测的失败率被系统性低估。
                        lowered = result_text.lower()
                        ok = not (
                            result_text.startswith("Error:")
                            or lowered.startswith("error executing tool")
                        )
                        trace.append(
                            {
                                "step": step,
                                "tool": tool_call.function.name,
                                "arguments": tool_call.function.arguments,
                                "ok": ok,
                                "result": result_text,
                            }
                        )
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tool_call.id,  # 与请求配对，否则大模型会"失忆"
                            "content": result_text,
                        }
                    )
            else:
                # 💡 for-else：循环跑满 max_steps 仍未 break，说明可能陷入死循环
                print(f"⚠️ 达到最大推理步数({max_steps})，强制中断，防止死循环。")
                if failures is not None:
                    # 与 llm_* 区分开：这是"预算不够"的版本行为，不是基础设施故障
                    failures.append("max_steps_exhausted")

    return final_answer


if __name__ == "__main__":  # pragma: no cover
    # 直接运行即可发起一次真实对话；加 --debug 可看到完整报文流转
    asyncio.run(run_agent(debug="--debug" in sys.argv))
