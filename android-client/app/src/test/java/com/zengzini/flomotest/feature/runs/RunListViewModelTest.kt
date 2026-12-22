package com.zengzini.flomotest.feature.runs

import com.zengzini.flomotest.MainDispatcherRule
import com.zengzini.flomotest.core.ApiError
import com.zengzini.flomotest.core.CaseDetailDto
import com.zengzini.flomotest.core.CaseListPageDto
import com.zengzini.flomotest.core.RunListPageDto
import com.zengzini.flomotest.core.RunSummaryDto
import com.zengzini.flomotest.core.TestPlatformApi
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import java.io.IOException

/** T2.4 验收测试：只在存在未结束记录时轮询 */
class RunListViewModelTest {

    @get:Rule
    val mainRule = MainDispatcherRule()

    private class FakeApi(private val pages: MutableList<RunListPageDto>) : TestPlatformApi {
        var calls = 0
        var error: ApiError? = null

        override suspend fun listCases(query: String, category: String, level: String, page: Int) =
            CaseListPageDto()

        override suspend fun getCase(id: String) = CaseDetailDto(id = id)

        override suspend fun listRuns(page: Int): RunListPageDto {
            calls++
            error?.let { throw it }
            return if (pages.size > 1) pages.removeAt(0) else pages.first()
        }
    }

    private fun vm(api: TestPlatformApi) = RunListViewModel(
        baseUrlProvider = { "http://test.local" },
        apiFactory = { api },
        pollIntervalMs = 2000,
    )

    @Test
    fun `全部终态时只请求一次`() = runTest {
        val api = FakeApi(
            mutableListOf(
                RunListPageDto(items = listOf(RunSummaryDto(id = 2, status = "passed", finished = true))),
            ),
        )

        val states = vm(api).listFlow().toList()

        assertEquals(1, api.calls)
        assertEquals(1, states.size)
    }

    @Test
    fun `存在未结束记录时轮询直到全部终态`() = runTest {
        val api = FakeApi(
            mutableListOf(
                RunListPageDto(
                    items = listOf(
                        RunSummaryDto(id = 3, status = "running", finished = false),
                        RunSummaryDto(id = 2, status = "passed", finished = true),
                    ),
                ),
                RunListPageDto(
                    items = listOf(
                        RunSummaryDto(id = 3, status = "passed", finished = true),
                        RunSummaryDto(id = 2, status = "passed", finished = true),
                    ),
                ),
            ),
        )

        val states = vm(api).listFlow().toList()

        assertEquals(2, api.calls)
        assertEquals(2, states.size)
        assertEquals("passed", states.last().items.first().status)
    }

    @Test
    fun `网络错误只报一次 不进入重试循环`() = runTest {
        val api = FakeApi(mutableListOf(RunListPageDto())).apply {
            error = ApiError.Network(IOException("boom"))
        }

        val states = vm(api).listFlow().toList()

        assertEquals(1, api.calls)
        assertTrue(states.single().error!!.contains("不可达"))
    }
}
