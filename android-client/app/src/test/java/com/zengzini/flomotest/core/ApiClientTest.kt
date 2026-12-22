package com.zengzini.flomotest.core

import kotlinx.coroutines.test.runTest
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test

/**
 * T0.3 验收测试：网络层契约。
 *
 * 覆盖三类真实会发生的失败：服务正常、服务报错、地址写错。
 * 用 MockWebServer 而不是手写 socket：它能真实走一遍 OkHttp 的解析与超时逻辑，
 * 换成假的 OkHttpClient 就测不到「错误体解析」「状态码映射」这些真正容易错的地方。
 */
class ApiClientTest {

    private lateinit var server: MockWebServer

    @Before
    fun setUp() {
        server = MockWebServer()
        server.start()
    }

    @After
    fun tearDown() {
        server.shutdown()
    }

    /**
     * 读 `specs/api-json/samples` 下的契约样本（由 `app/build.gradle.kts` 挂进 test resources）。
     *
     * 不手抄 JSON：抄一份就等于多一个会过期的副本，服务端真改了字段，抄的那份照样绿。
     */
    private fun sample(name: String): String =
        javaClass.classLoader?.getResource(name)?.readText()
            ?: error("找不到契约样本 $name：检查 app/build.gradle.kts 的 test resources 是否包含 specs/api-json/samples")

    @Test
    fun `health 解析 status db cases`() = runTest {
        server.enqueue(
            MockResponse()
                .setResponseCode(200)
                .setBody("""{"status":"ok","db":"ok","cases":11}"""),
        )

        val health = ApiClient(server.url("/").toString()).health()

        assertEquals("ok", health.status)
        assertEquals("ok", health.db)
        assertEquals(11, health.cases)
        assertEquals("/healthz", server.takeRequest().path)
    }

    @Test
    fun `health 缺字段时降级为默认值而不是抛异常`() = runTest {
        // 老版本服务端没有 db 字段的场景
        server.enqueue(MockResponse().setResponseCode(200).setBody("""{"status":"ok","cases":3}"""))

        val health = ApiClient(server.url("/").toString()).health()

        assertEquals(3, health.cases)
        assertEquals("", health.db)
    }

    @Test
    fun `非 2xx 抛 Http 并带回 status 与 code`() = runTest {
        server.enqueue(
            MockResponse()
                .setResponseCode(422)
                .setBody("""{"error":"用例不存在","code":"invalid_case"}"""),
        )

        try {
            ApiClient(server.url("/").toString()).health()
            fail("应当抛出 ApiError.Http")
        } catch (e: ApiError.Http) {
            assertEquals(422, e.status)
            assertEquals("invalid_case", e.code)
            assertEquals("用例不存在", e.detail)
        }
    }

    @Test
    fun `错误体不是 JSON 时仍保留状态码`() = runTest {
        server.enqueue(MockResponse().setResponseCode(500).setBody("<html>oops</html>"))

        try {
            ApiClient(server.url("/").toString()).health()
            fail("应当抛出 ApiError.Http")
        } catch (e: ApiError.Http) {
            assertEquals(500, e.status)
            assertEquals(null, e.code)
        }
    }

    @Test
    fun `响应体不是合法 JSON 抛 Decoding`() = runTest {
        server.enqueue(MockResponse().setResponseCode(200).setBody("not-json"))

        try {
            ApiClient(server.url("/").toString()).health()
            fail("应当抛出 ApiError.Decoding")
        } catch (e: ApiError.Decoding) {
            assertTrue(e.cause != null)
        }
    }

    @Test
    fun `地址缺协议头直接抛 InvalidUrl 且不发请求`() = runTest {
        try {
            ApiClient("10.0.2.2:8090")
            fail("应当抛出 ApiError.InvalidUrl")
        } catch (e: ApiError.InvalidUrl) {
            assertTrue(e.userMessage().contains("http"))
        }
        assertEquals(0, server.requestCount)
    }

    @Test
    fun `尾部斜杠被去掉 拼接不产生双斜杠`() = runTest {
        server.enqueue(MockResponse().setResponseCode(200).setBody("""{"status":"ok","db":"ok","cases":1}"""))

        ApiClient(server.url("/").toString()).health()

        assertEquals("/healthz", server.takeRequest().path)
    }

    @Test
    fun `连不上时抛 Network 而不是原始 IOException`() = runTest {
        val url = server.url("/").toString()
        server.shutdown() // 关掉服务端模拟"服务没起"

        try {
            ApiClient(url).health()
            fail("应当抛出 ApiError.Network")
        } catch (e: ApiError.Network) {
            // 意图：不把原始 IOException 直接抛给 UI，但原因链必须保留
            val chain = generateSequence(e as Throwable?) { it.cause }.toList()
            assertTrue("链=$chain", chain.any { it is java.io.IOException })
        }
    }

    @Test
    fun `Network 包装把原始异常放在直接 cause 上`() {
        val io = java.io.IOException("boom")
        val wrapped = ApiError.Network(io)
        assertEquals("直接 cause 应为原始 IOException", io, wrapped.cause)
    }

    /**
     * 回归：真实模式第一轮轮询必然出现 `current` 对象。
     *
     * 样本直接取自 `specs/api-json/samples/run_progress_running.json`——由真实服务端抓取，
     * 与服务端契约测试（`test_platform/tests/test_contract_snapshot.py`）读的是同一份文件。
     * 曾经 `current` 被声明成 `String?`：离线批跑完得太快从没拿到过非 null 值，
     * 一上线模式就整页「响应格式异常」。
     */
    @Test
    fun `执行中进度 current 是对象 能正常解析`() = runTest {
        server.enqueue(MockResponse().setResponseCode(200).setBody(sample("run_progress_running.json")))

        val progress = ApiClient(server.url("/").toString()).getRunProgress(58)

        assertEquals("running", progress.status)
        assertEquals(false, progress.finished)
        assertEquals("执行中 current 必须解成对象", true, progress.current != null)
        assertTrue("current.caseId 不应为空", progress.current!!.caseId.isNotBlank())
        assertTrue("current.name 不应为空", progress.current!!.name.isNotBlank())
        // 未结束时 pass_rate 必须是 null，否则界面会显示 0%
        assertEquals(null, progress.passRate)
        assertEquals(progress.current?.name, progress.runningCaseName)
    }

    @Test
    fun `current_case 缺失时用 current 里的名字兜底`() = runTest {
        // 这条是人为构造的边界（服务端两个字段都会给），不是契约样本，故不走 samples
        server.enqueue(
            MockResponse().setResponseCode(200).setBody(
                """{"id":56,"status":"running","total":1,"done":0,"finished":false,
                "current":{"case_id":"DE-02","name":"搜索未命中"}}""",
            ),
        )

        val progress = ApiClient(server.url("/").toString()).getRunProgress(56)

        assertEquals("搜索未命中", progress.runningCaseName)
    }

    @Test
    fun `终态进度 current 为 null 不抛异常`() = runTest {
        server.enqueue(MockResponse().setResponseCode(200).setBody(sample("run_progress_finished.json")))

        val progress = ApiClient(server.url("/").toString()).getRunProgress(58)

        assertEquals(true, progress.finished)
        assertEquals(null, progress.current)
        assertEquals(null, progress.runningCaseName)
        assertTrue("终态必须给整数通过率", progress.passRate is Int)
    }

    @Test
    fun `结果详情能解出契约样本里的逐条结果`() = runTest {
        server.enqueue(MockResponse().setResponseCode(200).setBody(sample("run_results.json")))

        val results = ApiClient(server.url("/").toString()).getRunResults(58)

        assertTrue("样本里必须有结果行", results.results.isNotEmpty())
        assertEquals(true, results.summary.finished)
        val first = results.results.first()
        assertTrue(first.caseId.isNotBlank())
        assertTrue("trace 应被解析成对象列表", first.trace.isNotEmpty())
        assertEquals(first.trace.first().tool, first.expectedTools.firstOrNull() ?: first.trace.first().tool)
    }

    @Test
    fun `用例列表样本可解码 且不含完整 input`() = runTest {
        server.enqueue(MockResponse().setResponseCode(200).setBody(sample("cases_list.json")))

        val page = ApiClient(server.url("/").toString()).listCases("", "", "", 1)

        assertTrue(page.items.isNotEmpty())
        val first = page.items.first()
        assertTrue(first.id.isNotBlank())
        assertTrue("列表项必须带预览", first.inputPreview.isNotEmpty())
    }

    @Test
    fun `用例详情样本可解码 含 input 与 max_steps`() = runTest {
        server.enqueue(MockResponse().setResponseCode(200).setBody(sample("case_detail.json")))

        val detail = ApiClient(server.url("/").toString()).getCase("DE-02")

        assertTrue(detail.id.isNotBlank())
        assertTrue("详情必须有完整输入", detail.input.isNotEmpty())
        assertTrue("详情必须有期望结果", detail.expectedOutput.isNotEmpty())
        assertTrue("详情必须给最大步数", detail.maxSteps > 0)
    }

    @Test
    fun `执行记录列表样本可解码`() = runTest {
        server.enqueue(MockResponse().setResponseCode(200).setBody(sample("runs_list.json")))

        val page = ApiClient(server.url("/").toString()).listRuns(1)

        assertTrue(page.items.isNotEmpty())
        val first = page.items.first()
        assertTrue(first.id > 0)
        assertTrue("记录项必须有状态与模式", first.status.isNotEmpty() && first.mode.isNotEmpty())
    }

    @Test
    fun `余额样本可解码并拼出展示文案`() = runTest {
        server.enqueue(MockResponse().setResponseCode(200).setBody(sample("balance.json")))

        val balance = ApiClient(server.url("/").toString()).getBalance()

        assertTrue(balance.state.isNotBlank())
        assertTrue("余额展示应带币种", balance.displayTotal.isNotEmpty())
    }

    @Test
    fun `创建执行 201 样本可解码`() = runTest {
        server.enqueue(MockResponse().setResponseCode(201).setBody(sample("run_create.json")))

        val response = ApiClient(server.url("/").toString()).createRun(listOf("DE-02"), "offline")

        assertTrue(response.runId > 0)
        assertTrue("accepted 必须与服务端入库数一致", response.accepted > 0)
        assertEquals("offline", response.mode)
    }
}
