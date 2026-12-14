"""
@file test_delete_note.py
@desc L1 Controller 层单测：验证 delete_note 工具的路由分发、参数透传与异常包装。

核心原理：
业务代码里的 delete_note 通过 `FlomoClient(api_url)` 动态查找模块全局变量，
因此只要 patch "src.server.FlomoClient"，就能把 Service 层整体替换成假对象，
做到毫秒级、零网络、零子进程的精准测试。

测试策略：mock（unittest.mock.patch + AsyncMock），完全不启动子进程、不发起 HTTP。
          选它的原因是本文件聚焦"Controller 只做路由与异常包装"这一条职责，
          不需要真实验证内存库是否真的删掉了数据（那是 L2 tests/test_service.py 的事），
          mock 剥掉 Service 后，失败原因只可能来自 Controller 自身，定位成本最低。
覆盖范围：
1. 正常删除：id 透传 + message 原样返回 + Service 用模块级 api_url 构造。
2. 业务异常：笔记不存在、权限不足，统一包装成 Execution failed 且保留原因。
3. 非法参数：None 不做类型校验，原样透传给 Service 由它兜底。
4. 非业务异常：网络类 RuntimeError 被统一兜底成 ValueError，不污染协议层。
依赖：pytest（asyncio 标记、monkeypatch）、unittest.mock（patch、AsyncMock）；
      被替换的模块路径：src.server.FlomoClient（整类）、src.server.api_url（模块级变量）。
"""
import os
import sys

# 💡 与其它测试保持一致：确保直接 python 运行时也能找到 src 包
# （pytest 通过 pytest.ini 的 pythonpath=. 已解决，这里是给 `python tests/xxx.py` 兜底）
current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(current_dir)
if project_root not in sys.path:
    sys.path.insert(0, project_root)

from unittest.mock import AsyncMock, patch

import pytest

import src.server as server_module
from src.server import delete_note


@pytest.fixture(autouse=True)
def stub_api_url(monkeypatch):
    """单独跑本文件时 FLOMO_API_URL 可能未设置，统一打桩，避免 get_client() 提前抛配置错误。

    用 autouse 是因为本文件所有用例都要走 get_client()，逐个用例打桩只会重复噪音。
    打桩对象是 src.server 的模块级变量而非 os.environ：变量在调用时才被读取，
    monkeypatch 又会在用例结束后自动还原，不会像改 os.environ 那样留下进程级副作用。
    """
    monkeypatch.setattr(server_module, "api_url", "https://mock.test")


@pytest.mark.asyncio
@patch("src.server.FlomoClient")
async def test_delete_note_success(mock_client_cls):
    """正常删除：Controller 把 id 透传给 Service，并将 message 原样返回。

    场景：Service 返回 {"success": True, "message": "..."}。
    预期行为：工具返回值严格等于 message；delete_note 被以待删除 id 调用一次；
              FlomoClient 用模块级 api_url 构造一次。
    为什么需要：它同时锁住三件事——返回值拼装方式（只取 message）、参数透传、
    以及"客户端构造入口唯一"（配置校验只在 get_client 一处）。
    任一处被重构走样，MCP 侧返回给大模型的文本或配置来源就会悄悄改变。
    """
    mock_client_cls.return_value.delete_note = AsyncMock(
        return_value={"success": True, "message": "笔记 (ID: 1) 已成功删除(mock模拟)"}
    )

    result = await delete_note(1)

    assert result == "笔记 (ID: 1) 已成功删除(mock模拟)"
    mock_client_cls.return_value.delete_note.assert_awaited_once_with(1)
    # 断言：Service 实例必须使用模块级的 FLOMO_API_URL 构造
    mock_client_cls.assert_called_once_with("https://mock.test")


@pytest.mark.asyncio
@patch("src.server.FlomoClient")
async def test_delete_note_not_found(mock_client_cls):
    """id 不存在：Service 抛出 ValueError，Controller 包装为统一 Execution failed 异常。

    场景：删除 id=99 时 Service 报"找不到笔记"。
    预期行为：ValueError 文本同时包含 "Execution failed" 与原始原因。
    为什么需要：防"包装时把原因吞掉"。只写一句 Execution failed 会让大模型无从纠错，
    只能盲目重试同样的错误 id。
    """
    # 待优化点：这里用 `in` 做子串断言，包装前缀被改成别的措辞（如 "Exec failed"）仍可能漏检，
    # 与同类用例的断言强度不一致。
    mock_client_cls.return_value.delete_note = AsyncMock(
        side_effect=ValueError("找不到 ID 为 99 的笔记，无法删除")
    )

    with pytest.raises(ValueError) as exc_info:
        await delete_note(99)

    assert "Execution failed" in str(exc_info.value)
    assert "找不到 ID 为 99 的笔记" in str(exc_info.value)


@pytest.mark.asyncio
@patch("src.server.FlomoClient")
async def test_delete_note_permission_denied(mock_client_cls):
    """权限不足：Service 的权限异常同样被包装，且不会吞掉原始原因。

    场景：删除 id=3（Service 里被故意设成不可删除）触发权限拦截。
    预期行为：ValueError 文本包含 "Execution failed" 与"权限不足"。
    为什么需要：权限类错误是最需要被大模型如实告知用户的一类错误，
    这条用例保证它不会被降级成一句笼统的失败提示。
    """
    mock_client_cls.return_value.delete_note = AsyncMock(
        side_effect=ValueError("无法删除 ID 为 3 的笔记，权限不足(mock模拟)")
    )

    with pytest.raises(ValueError) as exc_info:
        await delete_note(3)

    assert "Execution failed" in str(exc_info.value)
    assert "权限不足" in str(exc_info.value)


@pytest.mark.asyncio
@patch("src.server.FlomoClient")
async def test_delete_note_invalid_id_passthrough(mock_client_cls):
    """
    现状固化：Controller 层没有做类型校验，非法 id（如 None）会原样透传给 Service。
    也就是说参数合法性完全由 Service 层兜底，Controller 只负责路由。

    场景：直接传 None 调用工具（绕过 MCP 的 JSON Schema 校验，例如单测或直连调用）。
    预期行为：None 被原样传给 Service；异常文本精确等于 "Execution failed: note id is required"。
    为什么需要：它是一份"行为契约快照"。一旦有人给 Controller 加一层类型校验，
    这条用例会立刻变红，提醒同步更新契约——而不是让静默的行为漂移上线。
    """
    mock_client_cls.return_value.delete_note = AsyncMock(
        side_effect=ValueError("note id is required")
    )

    with pytest.raises(ValueError) as exc_info:
        await delete_note(None)

    # 断言：None 确实一路传到了 Service，没有被 Controller 拦截
    mock_client_cls.return_value.delete_note.assert_awaited_once_with(None)
    assert "Execution failed: note id is required" == str(exc_info.value)


@pytest.mark.asyncio
@patch("src.server.FlomoClient")
async def test_delete_note_unknown_error_wrapped(mock_client_cls):
    """非业务异常（如网络错误）：Controller 统一兜底成 ValueError，不向协议层抛出原始异常。

    场景：Service 抛 RuntimeError("connect timeout")。
    预期行为：对外只看到 ValueError，且文本精确等于 "Execution failed: connect timeout"。
    为什么需要：MCP 框架靠 ValueError 生成 isError 响应；如果 RuntimeError 直接冒泡，
    连接可能被判定为协议故障而断开，Agent 端就只能看到"管道断了"这种无从排查的错误。
    """
    mock_client_cls.return_value.delete_note = AsyncMock(
        side_effect=RuntimeError("connect timeout")
    )

    with pytest.raises(ValueError) as exc_info:
        await delete_note(7)

    assert "Execution failed: connect timeout" == str(exc_info.value)


if __name__ == "__main__":
    # 💡 支持 `python tests/test_delete_note.py` 直接运行，无需手动拼 pytest 命令
    # 待优化点：本文件与 tests/test_controller.py 对 delete_note 有重复覆盖，
    # 两份断言需同步维护；建议只保留一处作为契约来源。
    raise SystemExit(pytest.main([__file__, "-v"]))
