"""
@file test_delete_note.py
@desc L1 Controller 层单测：验证 delete_note 工具的路由分发、参数透传与异常包装。

核心原理：
业务代码里的 delete_note 通过 `FlomoClient(api_url)` 动态查找模块全局变量，
因此只要 patch "src.server.FlomoClient"，就能把 Service 层整体替换成假对象，
做到毫秒级、零网络、零子进程的精准测试。
"""
import os
import sys

# 💡 与其它测试保持一致：确保直接 python 运行时也能找到 src 包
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
    """单独跑本文件时 FLOMO_API_URL 可能未设置，统一打桩，避免 get_client() 提前抛配置错误。"""
    monkeypatch.setattr(server_module, "api_url", "https://mock.test")


@pytest.mark.asyncio
@patch("src.server.FlomoClient")
async def test_delete_note_success(mock_client_cls):
    """正常删除：Controller 把 id 透传给 Service，并将 message 原样返回。"""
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
    """id 不存在：Service 抛出 ValueError，Controller 包装为统一 Execution failed 异常。"""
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
    """权限不足：Service 的权限异常同样被包装，且不会吞掉原始原因。"""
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
    """非业务异常（如网络错误）：Controller 统一兜底成 ValueError，不向协议层抛出原始异常。"""
    mock_client_cls.return_value.delete_note = AsyncMock(
        side_effect=RuntimeError("connect timeout")
    )

    with pytest.raises(ValueError) as exc_info:
        await delete_note(7)

    assert "Execution failed: connect timeout" == str(exc_info.value)


if __name__ == "__main__":
    # 💡 支持 `python tests/test_delete_note.py` 直接运行，无需手动拼 pytest 命令
    raise SystemExit(pytest.main([__file__, "-v"]))
