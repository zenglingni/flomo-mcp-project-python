package com.zengzini.flomotest.core

import kotlinx.coroutines.test.runTest
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/**
 * T3.3 验收测试：逐条结果解码。
 *
 * 样本来自服务端真实返回（run 25 的失败条与 run 25 里已删除用例的历史条），
 * 字段类型一旦猜错——例如把 steps 当成列表——整页就会白屏，所以钉在单测里。
 */
class CaseResultDecodingTest {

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

    private fun enqueue(body: String) {
        server.enqueue(MockResponse().setResponseCode(200).setBody(body))
    }

    @Test
    fun `真实失败样本 steps为计数 trace与diffs为对象列表`() = runTest {
        enqueue(
            """
            {"summary":{"total":1,"failed":1},
             "results":[{"case_id":"DE-01","name":"TEST / 测试写入笔记","severity":"P0",
             "status":"failed","success":false,"latency_ms":4008,"steps":0,
             "answer":"","trace":[],"expected_tools":["write_note"],
             "diffs":[{"expected":"write_note","actual":"","kind":"missing"}],
             "kinds":["missing","no_answer"],
             "kind_labels":["缺失 write_note","没有最终回答"],
             "suggestion":"如果写入内容没有用「」包裹，回放规则无法解析，请在用例输入中补上引号。",
             "stdout":"回放工具轨迹："}]}
            """.trimIndent(),
        )

        val result = client().getRunResults(25).results.first()

        assertEquals("DE-01", result.caseId)
        assertFalse(result.success)
        assertEquals(0, result.steps)
        assertTrue(result.trace.isEmpty())
        assertEquals(1, result.diffs.size)
        assertEquals("missing", result.diffs.first().kind)
        assertEquals("write_note", result.diffs.first().expected)
        assertEquals(listOf("缺失 write_note", "没有最终回答"), result.kindLabels)
        assertTrue(result.suggestion.contains("引号"))
    }

    @Test
    fun `通过样本 trace含参数与结果`() = runTest {
        enqueue(
            """
            {"summary":{"total":1},
             "results":[{"case_id":"DE-02","name":"搜索未命中","severity":"P1",
             "status":"passed","success":true,"latency_ms":286,"steps":1,
             "answer":"未找到相关笔记。",
             "trace":[{"step":1,"tool":"search_note",
             "arguments":"{\"query\":\"not-exists-xyz\",\"limit\":5}",
             "ok":true,"result":"[]"}],
             "expected_tools":["search_note"],
             "diffs":[{"expected":"search_note","actual":"search_note","kind":"ok"}],
             "kinds":[],"kind_labels":[],"suggestion":"","stdout":"..."}]}
            """.trimIndent(),
        )

        val result = client().getRunResults(50).results.first()

        assertTrue(result.success)
        assertEquals(1, result.steps)
        assertEquals(1, result.trace.size)
        assertEquals("search_note", result.trace.first().tool)
        assertTrue(result.trace.first().ok)
        assertTrue(result.trace.first().arguments.contains("not-exists-xyz"))
        assertEquals("ok", result.diffs.first().kind)
    }

    @Test
    fun `已删除用例的历史记录缺字段不白屏`() = runTest {
        // name 为占位文案、trace/diffs/answer 全空——这是正常数据，不是异常
        enqueue(
            """
            {"summary":{"total":1},
             "results":[{"case_id":"DE-05","name":"（用例已删除）","severity":"P1",
             "status":"failed","success":false,"latency_ms":2592,"steps":0,
             "answer":"","trace":[],"expected_tools":["create_tag"],
             "diffs":[],"kinds":[],"kind_labels":[],"suggestion":"","stdout":""}]}
            """.trimIndent(),
        )

        val result = client().getRunResults(25).results.first()

        assertEquals("（用例已删除）", result.name)
        assertTrue(result.trace.isEmpty())
        assertTrue(result.diffs.isEmpty())
        assertTrue(result.answer.isEmpty())
    }

    @Test
    fun `trace显式为null时按空列表处理`() = runTest {
        // 老版本服务端可能写 null；靠 explicitNulls=false 走默认值
        enqueue(
            """{"summary":{},"results":[{"case_id":"c1","trace":null,"diffs":null,
            "expected_tools":null,"kinds":null,"kind_labels":null}]}""",
        )

        val result = client().getRunResults(1).results.first()

        assertTrue(result.trace.isEmpty())
        assertTrue(result.diffs.isEmpty())
        assertTrue(result.expectedTools.isEmpty())
    }

    @Test
    fun `缺整个results字段时为空列表`() = runTest {
        enqueue("""{"summary":{"total":0}}""")

        assertTrue(client().getRunResults(1).results.isEmpty())
    }
}
