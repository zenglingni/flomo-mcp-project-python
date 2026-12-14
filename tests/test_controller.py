"""
@file test_controller.py
@desc L1 Controller 层单测：验证 src/server.py 注册的 4 个 MCP 工具的路由分发、参数透传、
      返回文本拼装与异常包装，全程不触碰真实网络与真实业务实现。
测试策略：用 unittest.mock 的 patch / AsyncMock 把 Service 层整体替换成假对象，让 Controller 的
      "取客户端 → 调 Service → 拼文本 / 包异常"这条链路可以在毫秒级、零 I/O 的前提下反复验证。
      之所以不选真实子进程或真实 HTTP：Controller 的职责边界只有"协议适配"，
      真正的 HTTP 与内存库行为已由 L2 tests/test_service.py 覆盖，这里再跑一遍 I/O 只会更慢更抖。
覆盖范围：
1. FastMCP 工具注册表：工具数量、名称与注册顺序。
2. write / search / read / delete 四个工具的参数透传与返回文本。
3. 未配置 FLOMO_API_URL 时的配置异常。
4. Service 抛业务异常 / 非业务异常时统一包装成 Execution failed。
依赖：pytest（asyncio 标记）、unittest.mock（patch、AsyncMock）；
      被替换的模块路径：src.server.FlomoClient（整类或单个方法）、src.server.api_url（模块级变量）。
"""
import os
from unittest.mock import AsyncMock, patch

import pytest

# 💡 api_url 是 src/server.py 的模块级变量，只在 import 时读一次 env，
# 所以必须在 import src.server 之前把环境变量铺好，否则 get_client() 会读到空串。
# 设置测试环境变量
os.environ["FLOMO_API_URL"] = "https://mock.test"

# 待优化点：上面这行改写的是整个进程的环境变量（模块级副作用），
# 同进程内其它依赖真实 FLOMO_API_URL 的用例会被悄悄影响；
# 更稳妥的写法是 autouse fixture + monkeypatch.setattr(server_module, "api_url", ...)。
from src.server import delete_note, mcp, read_note, search_note, write_note


@pytest.mark.asyncio
async def test_controller_tools_registration():
    """场景：不带入参，直接向 FastMCP 实例索取工具清单（等价于协议层的 tools/list）。

    预期行为：工具总数为 4，且第一个工具名为 write_note（注册顺序 = 代码定义顺序）。
    为什么需要：大模型只能看见 tools/list 里声明过的工具，一旦漏注册、改名或顺序被意外打乱，
    Agent 侧就会退化成 Unknown tool；这里用一次极廉价的断言把注册表钉死。
    """
    # 验证 FastMCP 是否正确注册了 4 个工具
    tools = await mcp.list_tools()
    assert len(tools) == 4
    assert tools[0].name == "write_note"

@pytest.mark.asyncio
# 💡 替换为原生的 patch 装饰器
# 💡 目标路径必须写成 src.server.FlomoClient：server.py 里是 `from flomo import FlomoClient`，
# 工具运行时解析的是 src.server 命名空间里的这个名字。若改成 patch src.flomo.FlomoClient，
# 只换了源模块的属性，server 里已绑定的引用不受影响，用例会"假绿"。
@patch("src.server.FlomoClient.write_note")
async def test_controller_write_note_success(mock_write):
    """场景：Service 的 write_note 返回 {"success": True}。

    预期行为：Controller 把返回值拼成含 "Write success" 的文本，并以原始 content 恰好调用 Service 一次。
    为什么需要：这是 MCP 工具最基础的成功路径，防两类回归——参数被改名/被包成 kwargs 导致透传断链，
    以及返回文案被改坏后大模型拿不到明确的成功信号。
    """
    # 伪造 Service 层的返回
    mock_write.return_value = {"success": True}
    
    # 执行 Controller 逻辑
    res = await write_note("hello")
    assert "Write success" in res
    
    # 断言 Service 被正确调用
    mock_write.assert_called_once_with("hello")

@pytest.mark.asyncio
# 💡 替换为原生的 patch 装饰器（直接替换模块里的 api_url 变量）
# 💡 这里 patch 的是变量而不是函数：get_client() 只在调用时才读 api_url，
# 把它改成空串即可稳定复现"环境变量未配置"分支，无需真的去动 os.environ。
@patch("src.server.api_url", "")
async def test_controller_write_note_missing_api_url():
    """场景：模块级 api_url 为空串（等价于用户忘记设置 FLOMO_API_URL）。

    预期行为：抛 ValueError，且文案包含"未配置 FLOMO_API_URL"这一可读提示。
    为什么需要：配置缺失是最常见的部署事故。四个工具共用 get_client() 做校验，
    这条用例保证校验不会被"顺手优化"掉，也不会退化成 KeyError / NoneType 之类的乱码异常。
    """
    with pytest.raises(ValueError, match="未配置 FLOMO_API_URL"):
        await write_note("hello")


# ============================================================================
# 其余三个工具：验证参数透传与返回值拼装
# 待优化点：delete_note 的成功/失败路径在 tests/test_delete_note.py 里还有一份更细的覆盖，
# 两个文件存在重复断言，改一处文案就得同步改两处。
# ============================================================================
@pytest.mark.asyncio
@patch("src.server.FlomoClient")
async def test_controller_search_note_returns_data(mock_client_cls):
    """search_note 不能只回条数，必须把命中的数据一起交给大模型。

    场景：Service 返回 {"keyword": "MCP", "total": 1, "data": [一条笔记]}。
    预期行为：返回文本里同时出现 "Found 1 notes" 与笔记正文。
    为什么需要：早期实现只回条数，大模型必须再调一次 read_note 才能拿到内容，
    既浪费一轮 token 又容易答非所问；这条用例把"数据要一起回"钉成契约。
    """
    # 💡 用 @patch 整类替换 FlomoClient：每次工具调用都会 FlomoClient(api_url) 新建实例，
    # patch 类之后 mock_client_cls.return_value 就是那个"每次新建出来的实例"。
    mock_client_cls.return_value.search_note = AsyncMock(
        return_value={
            "keyword": "MCP",
            "total": 1,
            "data": [{"id": 1, "content": "今天学习了 MCP 协议 #AI", "tag": "AI"}],
        }
    )

    res = await search_note("MCP")

    # 断言：条数与正文都要出现在返回文本里，否则大模型还得再调一次 read_note 才知道内容
    assert "Found 1 notes" in res
    assert "今天学习了 MCP 协议" in res
    # 断言：关键词原样透传给 Service，防"大小写/去空格"等隐式改写
    mock_client_cls.return_value.search_note.assert_awaited_once_with("MCP")


@pytest.mark.asyncio
@patch("src.server.FlomoClient")
async def test_controller_read_note_success(mock_client_cls):
    """场景：Service 的 read_note 返回一条存在的笔记。

    预期行为：返回文本固定为 "Note Details: <dict>"，且 id 原样透传。
    为什么需要：read_note 的返回是"整个 dict 直接格式化"，一旦 Service 改成返回对象或列表，
    这里会立刻暴露；同时也防止 id 被悄悄转成字符串再传给 Service。
    """
    mock_client_cls.return_value.read_note = AsyncMock(
        return_value={"id": 1, "content": "demo"}
    )

    res = await read_note(1)

    assert res == "Note Details: {'id': 1, 'content': 'demo'}"
    mock_client_cls.return_value.read_note.assert_awaited_once_with(1)


@pytest.mark.asyncio
@patch("src.server.FlomoClient")
async def test_controller_delete_note_success(mock_client_cls):
    """场景：Service 的 delete_note 返回成功文案。

    预期行为：Controller 只回传 message 字段本身（不额外包前缀），并透传 id。
    为什么需要：delete_note 是四个工具里唯一"只取 message"的拼装方式，
    防的是有人把它改成回整个 dict，让大模型读到一串难看的 Python repr。
    """
    mock_client_cls.return_value.delete_note = AsyncMock(
        return_value={"success": True, "message": "笔记 (ID: 1) 已成功删除"}
    )

    res = await delete_note(1)

    assert res == "笔记 (ID: 1) 已成功删除"
    mock_client_cls.return_value.delete_note.assert_awaited_once_with(1)


# ============================================================================
# 异常包装：Service 抛错时统一转成 Execution failed，保留原始原因
# ============================================================================
@pytest.mark.asyncio
@patch("src.server.FlomoClient")
async def test_controller_write_note_service_error(mock_client_cls):
    """场景：Service 抛非业务异常 RuntimeError("webhook 500")（如远端写入失败）。

    预期行为：Controller 统一包装成 ValueError("Execution failed: webhook 500")。
    为什么需要：MCP 框架只把 ValueError 之类转成 isError 响应。若原始异常直接冒出，
    协议层可能直接断连；这条用例保证"任何异常都先降级成可反哺给大模型的文本"。
    """
    mock_client_cls.return_value.write_note = AsyncMock(side_effect=RuntimeError("webhook 500"))

    with pytest.raises(ValueError, match="Execution failed: webhook 500"):
        await write_note("hello")


@pytest.mark.asyncio
@patch("src.server.FlomoClient")
async def test_controller_search_note_service_error(mock_client_cls):
    """场景：Service 对空关键词抛 ValueError（业务校验失败）。

    预期行为：仍包装成 "Execution failed: keyword is required"，原始原因一字不改地保留。
    为什么需要：包装时最容易的偷懒写法是 `raise ValueError("Execution failed")`，
    那样大模型就永远不知道自己错在参数上；这里专门锁住"原因必须透出"。
    """
    mock_client_cls.return_value.search_note = AsyncMock(
        side_effect=ValueError("keyword is required")
    )

    with pytest.raises(ValueError, match="Execution failed: keyword is required"):
        await search_note("")


@pytest.mark.asyncio
@patch("src.server.FlomoClient")
async def test_controller_read_note_service_error(mock_client_cls):
    """场景：读取一条不存在的笔记（Service 抛中文业务异常）。

    预期行为：包装后的 ValueError 文本包含原始中文提示"找不到 ID 为 99 的笔记"。
    为什么需要：中文异常文本是最容易被重构成英文/英文缩写的地方，
    这条用例同时守住"异常链不被吞掉"和"给用户看的提示仍是可读中文"。
    """
    # 待优化点：断言写死了 Service 的原文案，Service 改一个字本用例就会红，
    # 单测与实现文案耦合偏紧。
    mock_client_cls.return_value.read_note = AsyncMock(
        side_effect=ValueError("找不到 ID 为 99 的笔记")
    )

    with pytest.raises(ValueError, match="Execution failed: 找不到 ID 为 99 的笔记"):
        await read_note(99)
