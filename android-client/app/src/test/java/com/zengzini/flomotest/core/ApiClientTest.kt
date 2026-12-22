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
}
