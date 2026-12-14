"""
@file test_service.py
@desc L2 Service 层单测：覆盖增删查改的正常路径与各类异常边界。

网络隔离说明：真实写入分支用 respx 拦截 httpx 请求，全程不会访问真实 flomo。
"""
import httpx
import pytest
import respx

from src.flomo import FlomoClient


@pytest.fixture(autouse=True)
def restore_mock_db():
    """FlomoClient 的内存库是类级共享的，删除类用例会改动它，用例结束后必须还原。"""
    snapshot = [dict(item) for item in FlomoClient._mock_database]
    yield
    FlomoClient._mock_database[:] = [dict(item) for item in snapshot]


# ============================================================================
# write_note：Mock 分支 + 真实 HTTP 分支
# ============================================================================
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
async def test_write_note_missing_api_url():
    client = FlomoClient(api_url="")
    with pytest.raises(ValueError, match="FLOMO_API_URL 未配置"):
        await client.write_note("测试笔记")

@pytest.mark.asyncio
@respx.mock
async def test_write_note_real_http_success():
    """命中真实分支：respx 拦截 POST，断言返回体被原样透传。"""
    respx.post("https://flomoapp.com/iwh/xxx/").mock(
        return_value=httpx.Response(200, text="ok")
    )
    client = FlomoClient(api_url="https://flomoapp.com/iwh/xxx/")

    res = await client.write_note("真实写入")

    assert res["success"] is True
    assert res["rawResponse"] == "ok"

@pytest.mark.asyncio
@respx.mock
async def test_write_note_real_http_failure():
    """Webhook 返回非 2xx 时必须抛 RuntimeError，并带上状态码与响应体。"""
    respx.post("https://flomoapp.com/iwh/xxx/").mock(
        return_value=httpx.Response(500, text="boom")
    )
    client = FlomoClient(api_url="https://flomoapp.com/iwh/xxx/")

    with pytest.raises(RuntimeError, match="status:500"):
        await client.write_note("真实写入")


# ============================================================================
# search_note：命中 / 未命中 / 空关键词
# ============================================================================
@pytest.mark.asyncio
async def test_search_note_hit_by_content():
    client = FlomoClient(api_url="https://mock.test")
    res = await client.search_note("MCP")
    assert res["total"] == 1
    assert res["data"][0]["id"] == 1

@pytest.mark.asyncio
async def test_search_note_hit_by_tag():
    """关键词只出现在标签里也要能命中（对应 flomo 的 #tag 语义）。"""
    client = FlomoClient(api_url="https://mock.test")
    res = await client.search_note("生活")
    assert res["total"] == 1
    assert res["data"][0]["id"] == 2

@pytest.mark.asyncio
async def test_search_note_miss():
    client = FlomoClient(api_url="https://mock.test")
    res = await client.search_note("不存在的关键词")
    assert res["total"] == 0
    assert res["data"] == []

@pytest.mark.asyncio
async def test_search_note_empty_keyword():
    client = FlomoClient(api_url="https://mock.test")
    with pytest.raises(ValueError, match="keyword is required"):
        await client.search_note("")


# ============================================================================
# read_note / delete_note：正常路径与边界
# ============================================================================
@pytest.mark.asyncio
async def test_read_note_success():
    client = FlomoClient(api_url="https://mock.test")
    note = await client.read_note(1)
    assert note["id"] == 1
    assert "MCP" in note["content"]

@pytest.mark.asyncio
async def test_read_note_not_found():
    client = FlomoClient(api_url="https://mock.test")
    with pytest.raises(ValueError, match="找不到 ID 为 99 的笔记"):
        await client.read_note(99)

@pytest.mark.asyncio
async def test_delete_note_success_and_remove():
    """删除成功后，再读同一条必须报"找不到"，证明是真实移除而非只回文案。"""
    client = FlomoClient(api_url="https://mock.test")

    res = await client.delete_note(1)
    assert res["success"] is True

    with pytest.raises(ValueError, match="找不到 ID 为 1 的笔记"):
        await client.read_note(1)

@pytest.mark.asyncio
async def test_read_note_missing_id():
    client = FlomoClient(api_url="https://mock.test")
    with pytest.raises(ValueError, match="note id is required"):
        await client.read_note(0)

@pytest.mark.asyncio
async def test_delete_note_permission_denied():
    client = FlomoClient(api_url="https://mock.test")
    with pytest.raises(ValueError, match="权限不足"):
        await client.delete_note(3)

@pytest.mark.asyncio
async def test_delete_note_not_found():
    client = FlomoClient(api_url="https://mock.test")
    with pytest.raises(ValueError, match="无法删除"):
        await client.delete_note(99)

@pytest.mark.asyncio
async def test_delete_note_missing_id():
    client = FlomoClient(api_url="https://mock.test")
    with pytest.raises(ValueError, match="note id is required"):
        await client.delete_note(0)
