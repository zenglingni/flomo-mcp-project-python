"""
@file test_controller.py
@desc L1 Controller 层单测。
"""
import os
from unittest.mock import AsyncMock, patch

import pytest

# 设置测试环境变量
os.environ["FLOMO_API_URL"] = "https://mock.test"

from src.server import delete_note, mcp, read_note, search_note, write_note


@pytest.mark.asyncio
async def test_controller_tools_registration():
    # 验证 FastMCP 是否正确注册了 4 个工具
    tools = await mcp.list_tools()
    assert len(tools) == 4
    assert tools[0].name == "write_note"

@pytest.mark.asyncio
# 💡 替换为原生的 patch 装饰器
@patch("src.server.FlomoClient.write_note")
async def test_controller_write_note_success(mock_write):
    # 伪造 Service 层的返回
    mock_write.return_value = {"success": True}
    
    # 执行 Controller 逻辑
    res = await write_note("hello")
    assert "Write success" in res
    
    # 断言 Service 被正确调用
    mock_write.assert_called_once_with("hello")

@pytest.mark.asyncio
# 💡 替换为原生的 patch 装饰器（直接替换模块里的 api_url 变量）
@patch("src.server.api_url", "")
async def test_controller_write_note_missing_api_url():
    with pytest.raises(ValueError, match="未配置 FLOMO_API_URL"):
        await write_note("hello")


# ============================================================================
# 其余三个工具：验证参数透传与返回值拼装
# ============================================================================
@pytest.mark.asyncio
@patch("src.server.FlomoClient")
async def test_controller_search_note_returns_data(mock_client_cls):
    """search_note 不能只回条数，必须把命中的数据一起交给大模型。"""
    mock_client_cls.return_value.search_note = AsyncMock(
        return_value={
            "keyword": "MCP",
            "total": 1,
            "data": [{"id": 1, "content": "今天学习了 MCP 协议 #AI", "tag": "AI"}],
        }
    )

    res = await search_note("MCP")

    assert "Found 1 notes" in res
    assert "今天学习了 MCP 协议" in res
    mock_client_cls.return_value.search_note.assert_awaited_once_with("MCP")


@pytest.mark.asyncio
@patch("src.server.FlomoClient")
async def test_controller_read_note_success(mock_client_cls):
    mock_client_cls.return_value.read_note = AsyncMock(
        return_value={"id": 1, "content": "demo"}
    )

    res = await read_note(1)

    assert res == "Note Details: {'id': 1, 'content': 'demo'}"
    mock_client_cls.return_value.read_note.assert_awaited_once_with(1)


@pytest.mark.asyncio
@patch("src.server.FlomoClient")
async def test_controller_delete_note_success(mock_client_cls):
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
    mock_client_cls.return_value.write_note = AsyncMock(side_effect=RuntimeError("webhook 500"))

    with pytest.raises(ValueError, match="Execution failed: webhook 500"):
        await write_note("hello")


@pytest.mark.asyncio
@patch("src.server.FlomoClient")
async def test_controller_search_note_service_error(mock_client_cls):
    mock_client_cls.return_value.search_note = AsyncMock(
        side_effect=ValueError("keyword is required")
    )

    with pytest.raises(ValueError, match="Execution failed: keyword is required"):
        await search_note("")


@pytest.mark.asyncio
@patch("src.server.FlomoClient")
async def test_controller_read_note_service_error(mock_client_cls):
    mock_client_cls.return_value.read_note = AsyncMock(
        side_effect=ValueError("找不到 ID 为 99 的笔记")
    )

    with pytest.raises(ValueError, match="Execution failed: 找不到 ID 为 99 的笔记"):
        await read_note(99)
