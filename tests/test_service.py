"""
@file test_service.py
@desc L2 Service 层单测：覆盖 FlomoClient 增删查改的正常路径与各类异常边界。

网络隔离说明：真实写入分支用 respx 拦截 httpx 请求，全程不会访问真实 flomo。

测试策略：mock 与"真实 HTTP 拦截"混用——
    1. 列表/读/删走 mock 分支：只要 api_url 含 mock.test，FlomoClient 内部就直接返回内存库结果，
       不需要额外打桩，测的就是真实业务实现。
    2. write_note 的真实分支用 respx 拦截 httpx：为了让 return 语句、非 2xx 分支这些真实代码
       被真正执行到（覆盖率才有意义），同时保证不产生任何外网流量、不依赖网络是否可用。
    之所以不直接连真实 flomo：IWH Webhook 是单向往真实账号写数据的，测试会污染用户数据，
    而且网络抖动会让用例随机红。
覆盖范围：
1. write_note：mock 分支成功、空内容、未配置 api_url、真实 HTTP 200、真实 HTTP 500。
2. search_note：正文命中、标签命中、未命中、空关键词。
3. read_note / delete_note：正常读取、ID 不存在、删除后确实被移除、ID 为 0、权限不足。
依赖：pytest（asyncio 标记）、respx（拦截 httpx.AsyncClient 请求）、httpx（构造 Response）；
      本文件不打桩任何模块路径，直接使用真实的 src.flomo.FlomoClient。
"""
import httpx
import pytest
import respx

from src.flomo import FlomoClient


@pytest.fixture(autouse=True)
def restore_mock_db():
    """FlomoClient 的内存库是类级共享的，删除类用例会改动它，用例结束后必须还原。

    为什么必须快照 + 还原：_mock_database 挂在类上而非实例上（Controller 每次调用都会新建
    FlomoClient，只有共享才能串起"写→搜→删"）。代价是它的生命周期跨越整个 pytest 进程，
    删除类用例一旦真的 remove 了数据，后续用例（含 test_controller / test_e2e / test_agent
    拉起的子进程之外的同进程用例）就会看到被污染的库，出现"单跑通过、全量失败"的幽灵问题。
    dict(item) 是为了做一层浅拷贝：即使实现里原地改字段，也不会写回快照。
    用 autouse 而非显式调用，是为了防止新加的用例忘记还原。
    """
    snapshot = [dict(item) for item in FlomoClient._mock_database]
    yield
    FlomoClient._mock_database[:] = [dict(item) for item in snapshot]
    # 待优化点：只做了浅拷贝，若将来某个字段是 list（如 tags），原地 append 仍会穿透快照污染还原结果。


# ============================================================================
# write_note：Mock 分支 + 真实 HTTP 分支
# ============================================================================
@pytest.mark.asyncio
async def test_write_note_success():
    """场景：api_url 含 mock.test，写入一条合法内容。

    预期行为：返回 {"success": True}，即命中 mock 分支直接短路，不发任何 HTTP 请求。
    为什么需要：这是所有测试夹具与 Agent 演示的默认路径，
    一旦 mock 分支的判断条件被改动（比如改成精确匹配），其它 L1/L3 用例会集体连不上。
    """
    client = FlomoClient(api_url="https://mock.test")
    res = await client.write_note("测试笔记")
    assert res["success"] is True

@pytest.mark.asyncio
async def test_write_note_empty_content():
    """场景：content 为空串。

    预期行为：抛 ValueError("invalid content")。
    为什么需要：空笔记在 flomo 侧无意义，必须在最外层拦住；这条用例防"参数校验被重构丢失"，
    否则空内容会被真实提交，在用户账号里留下脏数据。
    """
    client = FlomoClient(api_url="https://mock.test")
    with pytest.raises(ValueError, match="invalid content"):
        await client.write_note("")

@pytest.mark.asyncio
async def test_write_note_missing_api_url():
    """场景：api_url 为空串（直接构造 Service，绕过 Controller 的 get_client 校验）。

    预期行为：抛 ValueError("FLOMO_API_URL 未配置")。
    为什么需要：Service 是被 Controller / Agent / 脚本共用的底层组件，不能只依赖上层做配置校验；
    这里保证"就算有人绕过 Controller 直接调 Service，也不会拿着空 URL 去发请求"。
    """
    client = FlomoClient(api_url="")
    with pytest.raises(ValueError, match="FLOMO_API_URL 未配置"):
        await client.write_note("测试笔记")

@pytest.mark.asyncio
@respx.mock
async def test_write_note_real_http_success():
    """命中真实分支：respx 拦截 POST，断言返回体被原样透传。

    场景：api_url 不含 mock.test，httpx 请求被 respx 假装成 200 + 文本 "ok"。
    预期行为：success 为 True，且 rawResponse 就是响应原文。
    为什么需要：rawResponse 是排查线上 webhook 问题时唯一的现场证据。
    用 respx 而不是真实网络，是因为一旦真连 flomo 就会往用户账号写测试数据，且用例随网络抖动。
    """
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
    """Webhook 返回非 2xx 时必须抛 RuntimeError，并带上状态码与响应体。

    场景：respx 假装服务端返回 500 + "boom"。
    预期行为：抛 RuntimeError，文本包含 "status:500"。
    为什么需要：非 2xx 若被当成成功静默返回，用户会以为笔记写进去了（实际丢了）；
    断言状态码则保证排障时能一眼看出是服务端拒绝还是网络异常。
    """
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
    """场景：关键词 "MCP" 只出现在种子数据 id=1 的正文里。

    预期行为：total 为 1，且第一条结果 id 为 1。
    为什么需要：正文匹配是搜索的主路径，防"只按标签匹配"这类实现退化。
    """
    # 待优化点：断言硬编码了种子数据（id=1 含 MCP），种子内容一改本用例就连带失败。
    client = FlomoClient(api_url="https://mock.test")
    res = await client.search_note("MCP")
    assert res["total"] == 1
    assert res["data"][0]["id"] == 1

@pytest.mark.asyncio
async def test_search_note_hit_by_tag():
    """关键词只出现在标签里也要能命中（对应 flomo 的 #tag 语义）。

    场景：关键词 "生活" 只出现在 id=2 的 tag 字段。
    预期行为：total 为 1，且命中 id=2。
    为什么需要：flomo 的标签是用户最常用的组织方式，只匹配正文会让标签检索全部失效；
    这条用例专门守住 `keyword in item["tag"]` 这一半条件。
    """
    client = FlomoClient(api_url="https://mock.test")
    res = await client.search_note("生活")
    assert res["total"] == 1
    assert res["data"][0]["id"] == 2

@pytest.mark.asyncio
async def test_search_note_miss():
    """场景：关键词在正文与标签里都不存在。

    预期行为：total 为 0，data 为空列表（而不是 None）。
    为什么需要：Controller 直接把 res["data"] 拼进字符串，若返回 None，
    大模型会读到 "None" 这种脏文本；这里锁住"空结果也是列表"的类型契约。
    """
    client = FlomoClient(api_url="https://mock.test")
    res = await client.search_note("不存在的关键词")
    assert res["total"] == 0
    assert res["data"] == []

@pytest.mark.asyncio
async def test_search_note_empty_keyword():
    """场景：关键词为空串。

    预期行为：抛 ValueError("keyword is required")。
    为什么需要：空关键词会命中库里全部数据，等于把用户所有笔记一次性塞进大模型上下文，
    既费 token 又可能泄露无关内容，必须在 Service 层挡住。
    """
    client = FlomoClient(api_url="https://mock.test")
    with pytest.raises(ValueError, match="keyword is required"):
        await client.search_note("")


# ============================================================================
# read_note / delete_note：正常路径与边界
# ============================================================================
@pytest.mark.asyncio
async def test_read_note_success():
    """场景：读取种子数据里存在的 id=1。

    预期行为：返回的 id 为 1，且正文包含 "MCP"。
    为什么需要：read 是 delete 之后验证"数据真的变了"的探针，
    同时守住"返回的是库里的原始对象"这一契约。
    """
    client = FlomoClient(api_url="https://mock.test")
    note = await client.read_note(1)
    assert note["id"] == 1
    assert "MCP" in note["content"]

@pytest.mark.asyncio
async def test_read_note_not_found():
    """场景：读取不存在的 id=99。

    预期行为：抛 ValueError，文本包含 "找不到 ID 为 99 的笔记"。
    为什么需要：这是"查到空要报错而不是返回 None"的关键契约。
    若返回 None，Controller 会把它格式化成 "Note Details: None" 交给大模型，
    导致模型顺着幻觉编造一条笔记内容。
    """
    client = FlomoClient(api_url="https://mock.test")
    with pytest.raises(ValueError, match="找不到 ID 为 99 的笔记"):
        await client.read_note(99)

@pytest.mark.asyncio
async def test_delete_note_success_and_remove():
    """删除成功后，再读同一条必须报"找不到"，证明是真实移除而非只回文案。

    场景：先删除 id=1，再读取 id=1。
    预期行为：删除返回 success；随后的读取抛"找不到"。
    为什么需要：这是整个文件里最关键的一条——只断言返回文案的话，
    即使实现里漏掉 `_mock_database.remove(note)`，"假删除"也能测试全绿，
    真实联调时才会发现笔记越删越多。它同时依赖上面的 autouse 快照还原机制。
    """
    client = FlomoClient(api_url="https://mock.test")

    res = await client.delete_note(1)
    assert res["success"] is True

    with pytest.raises(ValueError, match="找不到 ID 为 1 的笔记"):
        await client.read_note(1)

@pytest.mark.asyncio
async def test_read_note_missing_id():
    """场景：note_id 传 0（falsy 值）。

    预期行为：抛 ValueError("note id is required")。
    为什么需要：校验用的是 `if not note_id`，0 会被当成"未传"。
    这条用例把这个行为固化下来，避免有人改成 `is None` 后 0 一路穿到查找逻辑里变成一个怪异的"找不到"。
    """
    client = FlomoClient(api_url="https://mock.test")
    with pytest.raises(ValueError, match="note id is required"):
        await client.read_note(0)

@pytest.mark.asyncio
async def test_delete_note_permission_denied():
    """场景：删除 id=3（Service 里硬编码的"不可删除"数据）。

    预期行为：抛 ValueError，文本包含 "权限不足"。
    为什么需要：真实 flomo 侧也会有权限/风控拒绝，这条用例保证 Service 能把
    "不可删除"和"不存在"区分开抛出，而不是笼统回一句失败，便于上层给出不同提示。
    """
    # 待优化点：权限拦截被硬编码成 `note_id == 3`，属于实现里的演示逻辑；
    # 这条用例与实现细节强耦合，属于"为演示而测"。
    client = FlomoClient(api_url="https://mock.test")
    with pytest.raises(ValueError, match="权限不足"):
        await client.delete_note(3)

@pytest.mark.asyncio
async def test_delete_note_not_found():
    """场景：删除不存在的 id=99。

    预期行为：抛 ValueError，文本包含 "无法删除"。
    为什么需要：与 read 的"找不到"要措辞区分——删除失败要明确说"无法删除"，
    否则用户/大模型分不清是 id 写错还是权限问题。
    """
    client = FlomoClient(api_url="https://mock.test")
    with pytest.raises(ValueError, match="无法删除"):
        await client.delete_note(99)

@pytest.mark.asyncio
async def test_delete_note_missing_id():
    """场景：删除时 note_id 传 0。

    预期行为：抛 ValueError("note id is required")。
    为什么需要：与 read 同理，防校验条件被改成 `is None` 后 0 变成合法 id 继续往下走；
    另外也保证 delete 是最先校验参数、不会先去库里误删 id=0 的记录。
    """
    client = FlomoClient(api_url="https://mock.test")
    with pytest.raises(ValueError, match="note id is required"):
        await client.delete_note(0)
