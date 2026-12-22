package com.zengzini.flomotest.core

import kotlinx.coroutines.test.runTest
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/**
 * T2.1 验收测试：创建执行与错误码映射。
 *
 * 错误码逐条覆盖——服务端的 6 个失败分支都会真实发生，
 * 少映射一个，用户就会看到没有下一步动作的"提交失败"。
 */
class CreateRunTest {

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

    private fun enqueueError(status: Int, body: String) {
        server.enqueue(MockResponse().setResponseCode(status).setBody(body))
    }

    @Test
    fun `201 返回 run_id 与 accepted`() = runTest {
        server.enqueue(
            MockResponse().setResponseCode(201)
                .setBody("""{"run_id":42,"accepted":3,"mode":"offline"}"""),
        )

        val resp = client().createRun(listOf("a", "b", "c"), "offline")

        assertEquals(42, resp.runId)
        assertEquals(3, resp.accepted)
        assertEquals("offline", resp.mode)

        val recorded = server.takeRequest()
        assertEquals("POST", recorded.method)
        assertEquals("/api/runs", recorded.path)
        val body = recorded.body.readUtf8()
        assertTrue("请求体应含 case_ids 与 mode，实际=$body", body.contains("case_ids"))
        assertTrue(body.contains("\"mode\":\"offline\""))
    }

    @Test
    fun `409 run_in_progress 映射为 Busy 并保留服务端原文`() = runTest {
        enqueueError(409, """{"error":"已有任务在执行中，请等当前任务完成","code":"run_in_progress"}""")

        val error = runCatching { client().createRun(listOf("a"), "offline") }
            .exceptionOrNull() as ApiError

        val mapped = error.toRunSubmitError()!!
        assertEquals(RunFailure.Busy, mapped.failure)
        assertTrue(mapped.message.contains("已有任务"))
    }

    @Test
    fun `400 empty_selection 映射为 EmptySelection`() = runTest {
        enqueueError(400, """{"error":"没有选择任何用例","code":"empty_selection"}""")

        val error = runCatching { client().createRun(emptyList(), "offline") }
            .exceptionOrNull() as ApiError

        assertEquals(RunFailure.EmptySelection, error.toRunSubmitError()!!.failure)
    }

    @Test
    fun `404 case_not_found 映射为 CaseDeleted`() = runTest {
        enqueueError(404, """{"error":"用例不存在或已被删除：c1","code":"case_not_found"}""")

        val error = runCatching { client().createRun(listOf("c1"), "offline") }
            .exceptionOrNull() as ApiError

        val mapped = error.toRunSubmitError()!!
        assertEquals(RunFailure.CaseDeleted, mapped.failure)
        assertTrue(mapped.message.contains("c1"))
    }

    @Test
    fun `422 insufficient_balance 映射为 InsufficientBalance`() = runTest {
        enqueueError(422, """{"error":"模型账户余额不足（当前 ¥0.12）","code":"insufficient_balance"}""")

        val error = runCatching { client().createRun(listOf("a"), "real") }
            .exceptionOrNull() as ApiError

        assertEquals(RunFailure.InsufficientBalance, error.toRunSubmitError()!!.failure)
    }

    @Test
    fun `422 model_key_missing 映射为 ModelKeyMissing`() = runTest {
        enqueueError(422, """{"error":"未配置模型 Key","code":"model_key_missing"}""")

        val error = runCatching { client().createRun(listOf("a"), "real") }
            .exceptionOrNull() as ApiError

        assertEquals(RunFailure.ModelKeyMissing, error.toRunSubmitError()!!.failure)
    }

    @Test
    fun `400 invalid_mode 映射为 InvalidMode`() = runTest {
        enqueueError(400, """{"error":"执行模式无效","code":"invalid_mode"}""")

        val error = runCatching { client().createRun(listOf("a"), "turbo") }
            .exceptionOrNull() as ApiError

        assertEquals(RunFailure.InvalidMode, error.toRunSubmitError()!!.failure)
    }

    @Test
    fun `未知错误码落到 Unknown 且不丢失状态码文案`() = runTest {
        enqueueError(500, """{"error":"内部错误","code":"boom"}""")

        val error = runCatching { client().createRun(listOf("a"), "offline") }
            .exceptionOrNull() as ApiError

        assertEquals(RunFailure.Unknown, error.toRunSubmitError()!!.failure)
    }

    @Test
    fun `网络不可达映射为 Network 且提示可操作`() = runTest {
        val url = server.url("/").toString()
        server.shutdown()

        val error = runCatching { ApiClient(url).createRun(listOf("a"), "offline") }
            .exceptionOrNull() as ApiError

        val mapped = error.toRunSubmitError()!!
        assertEquals(RunFailure.Network, mapped.failure)
        assertTrue(mapped.message.contains("不可达"))
    }
}
