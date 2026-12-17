"""
@file test_agent.py
@desc Agent 客户端（src/agent_client.py）单测。

分层策略：
1. 纯函数 / 辅助函数：直接调用，零依赖。
2. _ask_llm / _execute_tool：用假对象替换 LLM 与 MCP Session，不产生网络与子进程。
3. run_agent：mock LLM，但会真实拉起 MCP Server 子进程，验证 debug 打印与刹车逻辑。

测试策略：mock 与真实子进程混用，按"被测单元的边界"选择手段——
    想验证纯逻辑（格式转换、异常降级）就用 MagicMock/AsyncMock 把上下游全部摘掉，
    这样失败一定是本函数的问题；
    想验证 run_agent 的整体编排（握手、循环、刹车）就只 mock 大模型，
    MCP 侧保持真实子进程，否则编排错误（比如漏了 notifications/initialized、漏了 model_dump）
    会被假 Session 一路绿灯放过去。
    子进程的 FLOMO_API_URL 被强制改写成 MOCK_API_URL，因此任何写操作都不会落到真实 flomo。
覆盖范围：
1. 纯函数：print_json 中文不转义、_build_server_params 用当前解释器 + mock 地址、
   _to_openai_tools 的 Schema 转换与 None 兜底。
2. _ask_llm：成功回传 message、API 异常返回 None、空 choices 返回 None。
3. _execute_tool：成功、工具异常包装、非法 JSON 参数、content 为空。
4. run_agent：debug 模式正常返回、API 失败立即退出、跑满 max_steps 刹车。
5. run_agent 版本化参数：system_prompt 注入、allowed_tools 裁剪、trace 成功/错误标记。
依赖：pytest（asyncio 标记、capfd）、unittest.mock（patch / AsyncMock / MagicMock）、types.SimpleNamespace；
      被替换的模块路径仅为 src.agent_client.llm_client.chat.completions.create
      （常量 LLM_CREATE 统一维护），MCP 子进程保持真实。
"""
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

# 💡 与其它测试保持一致：动态把项目根目录加入 sys.path
# 让 `python tests/test_agent.py` 这种直跑方式也能 import src 下的模块
current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(current_dir)
if project_root not in sys.path:
    sys.path.insert(0, project_root)

import pytest

from src import agent_client

# 💡 把 patch 目标抽成常量：同一路径在 6 个用例里复用，
# 避免手写字符串时出现拼写差异导致的"patch 成功但没生效"的假绿
LLM_CREATE = "src.agent_client.llm_client.chat.completions.create"


def _fake_llm_message(content: str = "完成", tool_calls=None):
    """构造一个形似 OpenAI ChatCompletionMessage 的假对象。

    model_dump 单独打桩是关键：run_agent 会把大模型回复 model_dump() 后塞回 messages，
    只给 content/tool_calls 而不给 dump 的话，真实调用链会拿到 MagicMock 对象。
    """
    msg = MagicMock()
    msg.content = content
    msg.tool_calls = tool_calls
    msg.model_dump.return_value = {"role": "assistant", "content": content}
    return msg


# ============================================================================
# 1. 纯函数
# ============================================================================
def test_print_json_keeps_chinese(capfd):
    """场景：打印一个含中文的报文。

    预期行为：stdout 里出现原样中文，而不是 \\uXXXX 转义序列。
    为什么需要：json.dumps 默认 ensure_ascii=True，一旦有人"顺手清理参数"，
    中文用户的日志会全部变成乱码，debug 模式基本失去可读性。
    capfd 用于在不让真实打印污染 pytest 输出的前提下取回 stdout。
    """
    agent_client.print_json("测试标题", {"key": "中文内容"})
    out = capfd.readouterr().out
    assert "测试标题" in out
    assert "中文内容" in out


def test_build_server_params_uses_current_interpreter():
    """场景：构造 MCP Server 子进程的启动参数。

    预期行为：command 为 sys.executable；args 指向绝对路径的 SERVER_PATH；
              env 里 FLOMO_API_URL 被强制成 MOCK_API_URL。
    为什么需要：三件事任一被改坏都会出事——裸 "python" 在 CI 里可能指向没装依赖的解释器；
    相对路径在别的 cwd 下找不到脚本；而 env 没被强制覆盖时，
    .env 里的真实地址会让测试真的往用户 flomo 账号写数据。
    """
    params = agent_client._build_server_params()
    assert params.command == sys.executable
    assert params.args == [str(agent_client.SERVER_PATH)]
    # 必须强制注入 mock 地址，防止测试污染真实 flomo
    assert params.env["FLOMO_API_URL"] == agent_client.MOCK_API_URL


def test_to_openai_tools_converts_schema():
    """场景：把一条 MCP 工具定义（description 为 None）转成 OpenAI tools 结构。

    预期行为：外层 type 为 "function"，name 原样保留，description 兜底成空串，
              inputSchema 直接放进 parameters。
    为什么需要：MCP 的 Tool.description 允许为 None，若不做兜底，
    部分网关会因为 "description": null 直接 400；同时这里也守住 schema 字段名不被改错
    （写成 "input_schema" 大模型就拿不到参数定义了）。
    """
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
    """场景：大模型正常返回一条 message。

    预期行为：返回的正是那条 message（同一个对象），且 payload 里 messages 是全量历史、
              tool_choice 为 "auto"。
    为什么需要：大模型是无状态的，任一轮漏发历史（比如只发最后一条 user）
    都会让 Agent "失忆"；tool_choice 被改成 "none" 则整个 Function Calling 直接失效。
    """
    fake_msg = _fake_llm_message("好的")
    mock_create.return_value = MagicMock(choices=[MagicMock(message=fake_msg)])

    result = await agent_client._ask_llm([{"role": "user", "content": "hi"}], [], debug=True)

    assert result is fake_msg
    # 完整历史必须原样发给大模型
    # 待优化点：用 call_args[1] 取 kwargs，一旦 _ask_llm 改成位置参数调用，这里会拿到空 dict。
    assert mock_create.call_args[1]["messages"] == [{"role": "user", "content": "hi"}]
    assert mock_create.call_args[1]["tool_choice"] == "auto"


@pytest.mark.asyncio
@patch(LLM_CREATE, new_callable=AsyncMock)
async def test_ask_llm_api_failure_returns_none(mock_create):
    """场景：HTTP 层异常（这里是 402 余额不足）。

    预期行为：_ask_llm 不抛异常，直接返回 None。
    为什么需要：异常若从 async with 的 anyio TaskGroup 里逃出去，
    报错会是一坨难以理解的嵌套堆栈，还会连带把 MCP 管道一起拖死。
    返回 None 让上层"安静地结束本轮"，是本项目"失败不崩溃"设计的关键一环。
    """
    mock_create.side_effect = RuntimeError("402 余额不足")

    assert await agent_client._ask_llm([], [], debug=False) is None


@pytest.mark.asyncio
@patch(LLM_CREATE, new_callable=AsyncMock)
async def test_ask_llm_empty_choices_returns_none(mock_create):
    """部分网关异常时会返回空 choices，必须兜底成 None，否则 choices[0] 会崩。

    场景：response.choices == []。
    预期行为：返回 None，而不是抛 IndexError。
    为什么需要：这类响应用真实网络很难复现（只在某些代理/网关异常时出现），
    但它一旦发生就是"整条链路 500"，用一条几行的用例把它彻底钉住非常划算。
    """
    mock_create.return_value = MagicMock(choices=[])

    assert await agent_client._ask_llm([], [], debug=False) is None


@pytest.mark.asyncio
@patch(LLM_CREATE, new_callable=AsyncMock)
async def test_ask_llm_records_http_failure_reason(mock_create):
    """场景：LLM 调用抛异常时，调用方需要知道"为什么没有答案"。

    预期行为：仍返回 None（不破坏"失败不崩溃"契约），但把原因写入 failures 容器，
              且带上异常类型，便于区分 402 欠费 / 429 限流 / 断网。
    为什么需要：只看返回值 None，无法区分"基础设施故障"与"模型不听话"。
    2026-12-17 一次 402 欠费就被统计成大面积 no_final_answer，
    报告读者会误判为 Agent 版本退化——这类误读比崩溃更难发现。
    """
    mock_create.side_effect = RuntimeError("402 余额不足")
    failures: list[str] = []

    result = await agent_client._ask_llm([], [], debug=False, failures=failures)

    assert result is None
    assert len(failures) == 1
    # 必须带异常类型：不同异常的责任方与处置动作完全不同
    assert failures[0].startswith("llm_http_error: RuntimeError: 402 余额不足")


@pytest.mark.asyncio
@patch(LLM_CREATE, new_callable=AsyncMock)
async def test_ask_llm_records_empty_choices_reason(mock_create):
    """场景：网关返回空 choices。

    预期行为：返回 None，并在 failures 中留下 "llm_empty_choices"。
    为什么需要：空 choices 属于响应体异常，与 HTTP 异常责任方不同（前者多在网关/代理），
    分开记录才能在排障时直接指向正确的组件。
    """
    mock_create.return_value = MagicMock(choices=[])
    failures: list[str] = []

    assert await agent_client._ask_llm([], [], debug=False, failures=failures) is None
    assert failures == ["llm_empty_choices"]


# ============================================================================
# 3. _execute_tool：成功 / 业务异常包装
# ============================================================================
@pytest.mark.asyncio
async def test_execute_tool_success():
    """场景：session.call_tool 成功返回一个文本块。

    预期行为：返回该文本；调用参数是 (工具名, 已解析成 dict 的参数)。
    为什么需要：arguments 是 JSON 字符串，漏掉 json.loads 直接把字符串传给 MCP，
    服务端会拿到一个不对应的类型而校验失败——这是最容易回归的一步。
    """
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
    """场景：MCP 侧抛异常（工具不存在或参数校验失败）。

    预期行为：返回 "Error: <原始异常>" 文本，而不是继续向上抛。
    为什么需要："Error: " 前缀是 Agent 与 _execute_tool 之间的隐式契约——
    有它，结果才能被当成普通文本塞进 messages 反哺给大模型；
    没有它，异常会穿透 run_agent，整轮对话直接结束。
    """
    session = MagicMock()
    session.call_tool = AsyncMock(side_effect=RuntimeError("Unknown tool: drop_database"))

    tool_call = MagicMock(id="call_2")
    tool_call.function.name = "drop_database"
    tool_call.function.arguments = "{}"

    text = await agent_client._execute_tool(session, tool_call, debug=False)

    assert text == "Error: Unknown tool: drop_database"


@pytest.mark.asyncio
async def test_execute_tool_invalid_json_arguments():
    """大模型偶尔会吐出非法 JSON，此时只降级本次调用，不能把整个 Agent 带崩。

    场景：arguments 为 "{keyword: MCP"（缺引号）。
    预期行为：返回以 "Error: 工具参数不是合法 JSON" 开头的文本，且根本不去调 MCP。
    为什么需要：在解析阶段就短路，可以避免把半截脏数据发给服务端；
    assert_not_awaited 同时防止有人把 json.loads 挪到 call_tool 之后。
    """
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
    """工具成功但没返回任何内容时，要给出明确提示而不是抛 IndexError。

    场景：call_tool 返回 content=[]。
    预期行为：返回 "Error: 工具返回内容为空"。
    为什么需要：content[0] 是最典型的越界点，某些工具在"无结果"时会返回空数组，
    一旦抛 IndexError，这一轮 ReAct 就断了，用户只会看到一句莫名失败。
    """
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
    """debug=True 会走完所有报文打印分支，并真实拉起 MCP Server 子进程。

    场景：大模型第一轮就直接给出自然语言回答（不调工具）。
    预期行为：run_agent 返回该回答文本。
    为什么需要：debug 分支里的 print_json 会访问 init_result.serverInfo、
    tool.inputSchema 等真实对象属性，假 Session 是测不出这些属性名是否写错的；
    这条用例用真实子进程把整段 debug 代码跑了一遍，同时守住"无工具调用即收敛"的退出条件。
    """
    mock_create.return_value = MagicMock(choices=[MagicMock(message=_fake_llm_message("已处理完成"))])

    answer = await agent_client.run_agent(user_query="随便聊聊", max_steps=1, debug=True)

    assert answer == "已处理完成"


@pytest.mark.asyncio
@patch(LLM_CREATE, new_callable=AsyncMock)
async def test_run_agent_api_failure_returns_none(mock_create):
    """场景：第一轮请求大模型就抛异常（断网/超时）。

    预期行为：run_agent 返回 None，且大模型只被调用 1 次。
    为什么需要：失败后必须立刻退出，不能"换个姿势重试"，否则欠费或断网时
    会在一秒内打爆接口、刷满账单，还会让用户干等。call_count 断言就是这道刹车片。
    """
    mock_create.side_effect = RuntimeError("connect timeout")

    answer = await agent_client.run_agent(user_query="搜 MCP", max_steps=3)

    assert answer is None
    # 失败后立即退出，不能反复重试打接口
    assert mock_create.call_count == 1


@pytest.mark.asyncio
@patch(LLM_CREATE, new_callable=AsyncMock)
async def test_run_agent_stops_at_max_steps(mock_create):
    """大模型每轮都要求调工具、永不收敛时，max_steps 必须强行刹车。

    场景：每轮都返回同一个 search_note 工具调用，永不给出最终回答。
    预期行为：返回 None，且大模型恰好被调用 max_steps(=2) 次。
    为什么需要：这是 Loop Detection 的最后一道防线。没有它，
    一个"绕不出来"的大模型会把 API 额度烧干；
    返回 None 而不是最后一轮的半成品回答，也让调用方能明确区分"没答完"和"答完了"。
    """
    # 待优化点：断言里的 2 与入参 max_steps 是两份独立字面量，改入参时容易忘记同步；
    # 另外本用例真实拉起子进程，比纯 mock 的用例慢一个数量级，与 e2e 存在环境耦合。
    tool_call = MagicMock(id="call_loop")
    tool_call.function.name = "search_note"
    tool_call.function.arguments = '{"keyword": "MCP"}'
    mock_create.return_value = MagicMock(
        choices=[MagicMock(message=_fake_llm_message("", tool_calls=[tool_call]))]
    )
    failures: list[str] = []

    answer = await agent_client.run_agent(
        user_query="无限调用", max_steps=2, failures=failures
    )

    assert answer is None
    assert mock_create.call_count == 2
    # 步数耗尽属于"版本行为"，必须与 llm_* 基础设施故障区分开：
    # 前者应由断言判失败，后者应上报为环境错误
    assert failures == ["max_steps_exhausted"]


# ============================================================================
# 5. 版本化参数：系统提示 / 工具白名单 / 轨迹采集
# ============================================================================
@pytest.mark.asyncio
@patch(LLM_CREATE, new_callable=AsyncMock)
async def test_run_agent_injects_system_prompt_and_filters_tools(mock_create):
    """版本策略参数必须真正作用到 LLM 请求，而不是"接收后忽略"。

    场景：传入 system_prompt 且 allowed_tools 只保留 search_note。
    预期行为：首条 message 为 system；下发给大模型的 tools 只剩 search_note。
    为什么需要：这两个参数是 promptfoo 多版本评测的差异来源。
    如果它们被静默忽略，所有版本都会跑成同一份基线，
    评测报告里的"版本差异"就全是假的。
    """
    mock_create.return_value = MagicMock(choices=[MagicMock(message=_fake_llm_message("完成"))])

    answer = await agent_client.run_agent(
        user_query="随便聊聊",
        max_steps=1,
        system_prompt="你是评测专用 Agent，必须先查证再回答",
        allowed_tools={"search_note"},
    )

    assert answer == "完成"
    sent_messages = mock_create.call_args[1]["messages"]
    sent_tools = mock_create.call_args[1]["tools"]
    # 系统提示必须在首条，否则模型会把它当成普通用户输入
    assert sent_messages[0] == {"role": "system", "content": "你是评测专用 Agent，必须先查证再回答"}
    assert [tool["function"]["name"] for tool in sent_tools] == ["search_note"]


@pytest.mark.asyncio
@patch("src.agent_client._execute_tool", new_callable=AsyncMock)
@patch(LLM_CREATE, new_callable=AsyncMock)
async def test_run_agent_trace_marks_success_and_mcp_error(mock_create, mock_execute):
    """轨迹采集必须区分"成功"与 MCP 框架返回的错误文本。

    场景：两轮工具调用，第一次返回正常文本，第二次返回 FastMCP 的
          "Error executing tool ...: Execution failed: ..."。
    预期行为：trace 记录两条，ok 分别为 True / False，且保留工具名与参数。
    为什么需要：评测报告里的工具失败率直接取自 ok 字段。
    只认 "Error:" 前缀会把 MCP 包装过的错误误判为成功，
    导致版本质量被系统性高估——这正是评测最怕的"假绿"。
    """
    def tool_call(call_id: str, name: str, arguments: str):
        call = MagicMock(id=call_id)
        call.function.name = name
        call.function.arguments = arguments
        return call

    responses = [
        MagicMock(choices=[MagicMock(message=_fake_llm_message("", tool_calls=[
            tool_call("c1", "search_note", '{"keyword": "MCP"}')
        ]))]),
        MagicMock(choices=[MagicMock(message=_fake_llm_message("", tool_calls=[
            tool_call("c2", "delete_note", '{"id": 3}')
        ]))]),
        MagicMock(choices=[MagicMock(message=_fake_llm_message("完成"))]),
    ]
    mock_create.side_effect = responses
    mock_execute.side_effect = [
        "Found 1 notes: [{'id': 1}]",
        "Error executing tool delete_note: Execution failed: 无法删除 ID 为 3 的笔记，权限不足(mock模拟)",
    ]

    trace: list[dict] = []
    answer = await agent_client.run_agent(user_query="先搜后删", max_steps=3, trace=trace)

    assert answer == "完成"
    assert [item["tool"] for item in trace] == ["search_note", "delete_note"]
    assert [item["ok"] for item in trace] == [True, False]
    assert trace[1]["arguments"] == '{"id": 3}'
    assert "权限不足" in trace[1]["result"]

