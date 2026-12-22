package com.zengzini.flomotest.feature.result

import com.zengzini.flomotest.MainDispatcherRule
import com.zengzini.flomotest.core.ApiError
import com.zengzini.flomotest.core.CaseDetailDto
import com.zengzini.flomotest.core.CaseListPageDto
import com.zengzini.flomotest.core.CaseResultDto
import com.zengzini.flomotest.core.RunResultsDto
import com.zengzini.flomotest.core.TestPlatformApi
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

/** T3.3：单条结果定位与缺失分支 */
class CaseResultViewModelTest {

    @get:Rule
    val mainRule = MainDispatcherRule()

    private class FakeApi(private val results: RunResultsDto) : TestPlatformApi {
        var error: ApiError? = null

        override suspend fun listCases(query: String, category: String, level: String, page: Int) =
            CaseListPageDto()

        override suspend fun getCase(id: String) = CaseDetailDto(id = id)

        override suspend fun getRunResults(runId: Int): RunResultsDto {
            error?.let { throw it }
            return results
        }
    }

    private fun vm(api: TestPlatformApi, caseId: String) = CaseResultViewModel(
        runId = 1,
        caseId = caseId,
        baseUrlProvider = { "http://test.local" },
        apiFactory = { api },
    )

    private val sample = RunResultsDto(
        results = listOf(
            CaseResultDto(caseId = "c1", name = "写入笔记", success = true, status = "passed"),
            CaseResultDto(caseId = "c2", name = "搜索未命中", success = false, status = "failed"),
        ),
    )

    @Test
    fun `按caseId定位到对应结果`() = runTest {
        val vm = vm(FakeApi(sample), "c2")
        advanceUntilIdle()

        val state = vm.state.value
        assertTrue("实际=$state", state is CaseResultUiState.Content)
        assertEquals("搜索未命中", (state as CaseResultUiState.Content).result.name)
        assertEquals(false, state.result.success)
    }

    @Test
    fun `用例不在本批执行中时给出明确说明`() = runTest {
        val vm = vm(FakeApi(sample), "not-exist")
        advanceUntilIdle()

        val state = vm.state.value
        assertTrue(state is CaseResultUiState.Failed)
        assertTrue((state as CaseResultUiState.Failed).message.contains("不在本次执行"))
    }

    @Test
    fun `失败后重试可恢复`() = runTest {
        val api = FakeApi(sample).apply {
            error = ApiError.Network(java.io.IOException("boom"))
        }
        val vm = vm(api, "c1")
        advanceUntilIdle()
        assertTrue(vm.state.value is CaseResultUiState.Failed)

        api.error = null
        vm.retry()
        advanceUntilIdle()

        val state = vm.state.value as CaseResultUiState.Content
        assertEquals("写入笔记", state.result.name)
    }
}
