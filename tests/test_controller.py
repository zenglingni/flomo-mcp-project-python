"""
@file test_controller.py
@desc L1 Controller 层单测。
"""
import pytest
import os
from unittest.mock import patch

# 设置测试环境变量
os.environ["FLOMO_API_URL"] = "https://mock.test"

from src.server import mcp, write_note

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