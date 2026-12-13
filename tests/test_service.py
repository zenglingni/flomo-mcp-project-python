"""
@file test_service.py
@desc L2 Service 层单测。验证增删查改的边界与异常，不发起真实请求。
"""
import pytest
from src.flomo import FlomoClient

@pytest.mark.asyncio
async def test_write_note_success():
    client = FlomoClient(api_url="https://mock.test")
    res = await client.write_note("测试笔记")
    assert res["success"] is True

@pytest.mark.asyncio
async def test_write_note_empty_content():
    client = FlomoClient(api_url="https://mock.test")
    with pytest.raises(ValueError, match="invalid content"):
        await client.write_note("")

@pytest.mark.asyncio
async def test_delete_note_permission_denied():
    client = FlomoClient(api_url="https://mock.test")
    with pytest.raises(ValueError, match="权限不足"):
        await client.delete_note(3)

@pytest.mark.asyncio
async def test_read_note_not_found():
    client = FlomoClient(api_url="https://mock.test")
    with pytest.raises(ValueError, match="找不到 ID 为 99 的笔记"):
        await client.read_note(99)
