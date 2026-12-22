package com.zengzini.flomotest.feature.runs

import com.zengzini.flomotest.MainDispatcherRule
import com.zengzini.flomotest.core.ApiError
import com.zengzini.flomotest.core.CaseDetailDto
import com.zengzini.flomotest.core.CaseListPageDto
import com.zengzini.flomotest.core.RunProgressDto
import com.zengzini.flomotest.core.TestPlatformApi
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import java.io.IOException

/** T2.3 验收测试：轮询节奏与终止条件 */
class RunDetailViewModelTest {

    @get:Rule
    val mainRule = MainDispatcherRule()

    private class FakeApi(
        private val responses: MutableList<RunProgressDto>,
        var error: ApiError? = null,
    ) : TestPlatformApi {
        var calls = 0
        /** 第 N 次调用开始失败，默认永不失败 */
        var failAfter: Int = Int.MAX_VALUE

        override suspend fun listCases(query: String, category: String, level: String, page: Int) =
            CaseListPageDto()

        override suspend fun getCase(id: String) = CaseDetailDto(id = id)

        override suspend fun getRunProgress(runId: Int): RunProgressDto {
            calls++
            error?.let { throw it }
            if (calls >= failAfter) throw ApiError.Network(IOException("boom"))
            // 用完之后一直返回最后一个，模拟"服务端状态不变"
            return if (responses.size > 1) responses.removeAt(0) else responses.first()
        }
    }

    private fun vm(api: TestPlatformApi) = RunDetailViewModel(
        runId = 1,
        baseUrlProvider = { "http://test.local" },
        apiFactory = { api },
        intervalMs = 1500,
    )

    @Test
    fun `未结束会持续轮询 结束后立即停止`() = runTest {
        val api = FakeApi(
            mutableListOf(
                RunProgressDto(id = 1, status = "running", total = 2, done = 0, finished = false),
                RunProgressDto(id = 1, status = "running", total = 2, done = 1, finished = false),
                RunProgressDto(id = 1, status = "passed", total = 2, done = 2, finished = true),
            ),
        )

        val states = vm(api).progressFlow().toList()

        assertEquals(3, states.size)
        assertEquals(3, api.calls)
        assertTrue((states.last() as RunDetailUiState.Progress).progress.finished)
    }

    @Test
    fun `已结束的执行只请求一次`() = runTest {
        val api = FakeApi(
            mutableListOf(RunProgressDto(id = 1, status = "passed", done = 1, total = 1, finished = true)),
        )

        val states = vm(api).progressFlow().toList()

        assertEquals(1, states.size)
        assertEquals(1, api.calls)
    }

    @Test
    fun `中途网络失败给出文案并终止轮询`() = runTest {
        val api = FakeApi(
            mutableListOf(RunProgressDto(id = 1, status = "running", finished = false)),
        ).apply { failAfter = 2 }

        val states = vm(api).progressFlow().toList()

        assertEquals("第一轮成功、第二轮失败", 2, api.calls)
        assertEquals(2, states.size)
        val failed = states.last() as RunDetailUiState.Failed
        assertTrue(failed.message.contains("不可达"))
    }
}
