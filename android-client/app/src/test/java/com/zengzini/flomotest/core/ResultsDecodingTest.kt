package com.zengzini.flomotest.core

import kotlinx.coroutines.test.runTest
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Before
import org.junit.Test

/** T3.1 验收测试：结果概览解码与整批异常标记 */
class ResultsDecodingTest {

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

    private fun client() = ApiClient(server.url("/").toString())

    @Test
    fun `正常结果解析 summary 四格所需字段`() = runTest {
        server.enqueue(
            MockResponse().setResponseCode(200).setBody(
                """
                {"summary":{"total":3,"passed":2,"failed":1,"p0_failed":1,
                "p0_failed_cases":["c1"],"pass_rate":67,"elapsed_ms":4200,
                "mode":"offline","finished":true,"error":null},"results":[]}
                """.trimIndent(),
            ),
        )

        val results = client().getRunResults(1)

        assertEquals(3, results.summary.total)
        assertEquals(2, results.summary.passed)
        assertEquals(67, results.summary.passRate)
        assertEquals(1, results.summary.p0Failed)
        assertEquals(listOf("c1"), results.summary.p0FailedCases)
        assertEquals(4200, results.summary.elapsedMs)
        assertNull(results.summary.error)
    }

    @Test
    fun `整批环境异常时 error 非空 指标应降级`() = runTest {
        server.enqueue(
            MockResponse().setResponseCode(200).setBody(
                """{"summary":{"total":2,"passed":0,"failed":2,"p0_failed":0,
                "pass_rate":0,"mode":"real","finished":true,
                "error":"模型余额不足，整批未执行"},"results":[]}""",
            ),
        )

        val results = client().getRunResults(2)

        assertNotNull(results.summary.error)
        assertEquals(0, results.summary.passRate)
        assertEquals("real", results.summary.mode)
    }

    @Test
    fun `历史记录缺字段时降级为默认值而不是抛异常`() = runTest {
        server.enqueue(
            MockResponse().setResponseCode(200)
                .setBody("""{"summary":{"total":1,"passed":1},"results":[]}"""),
        )

        val results = client().getRunResults(3)

        assertEquals(1, results.summary.total)
        assertNull(results.summary.passRate)
        assertEquals(0, results.summary.p0Failed)
        assertEquals(false, results.summary.finished)
    }

    @Test
    fun `逐条结果忽略未知字段 新增字段不影响解析`() = runTest {
        // T3.3 收窄为强类型后，这条的意图变为"服务端加字段不会打挂老客户端"：
        // 样本里的 future_field 是服务端将来可能加的字段，客户端应当忽略它
        server.enqueue(
            MockResponse().setResponseCode(200).setBody(
                """{"summary":{"total":1},"results":[
                {"case_id":"c1","steps":2,"future_field":{"nested":true},
                "trace":[{"step":1,"tool":"write_note","arguments":"{}","ok":true,"result":"ok"}],
                "diffs":[],"kinds":[],"kind_labels":[]}]}""",
            ),
        )

        val results = client().getRunResults(4)

        assertEquals(1, results.results.size)
        assertEquals(2, results.results.first().steps)
        assertEquals("write_note", results.results.first().trace.first().tool)
    }
}
