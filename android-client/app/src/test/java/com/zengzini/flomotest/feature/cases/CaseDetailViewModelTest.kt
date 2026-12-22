package com.zengzini.flomotest.feature.cases

import com.zengzini.flomotest.MainDispatcherRule
import com.zengzini.flomotest.core.ApiError
import com.zengzini.flomotest.core.CaseDetailDto
import com.zengzini.flomotest.core.CaseListPageDto
import com.zengzini.flomotest.core.CasesApi
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

/** T1.4 验收测试：详情页三态与「用例已被删除」的专门文案 */
class CaseDetailViewModelTest {

    @get:Rule
    val mainRule = MainDispatcherRule()

    private class FakeApi : CasesApi {
        var detail: CaseDetailDto? = null
        var error: ApiError? = null
        var calls = 0

        override suspend fun listCases(query: String, category: String, level: String, page: Int) =
            CaseListPageDto()

        override suspend fun getCase(id: String): CaseDetailDto {
            calls++
            error?.let { throw it }
            return detail ?: CaseDetailDto(id = id)
        }
    }

    private fun vm(api: CasesApi, id: String = "case-1") = CaseDetailViewModel(
        caseId = id,
        baseUrlProvider = { "http://test.local" },
        apiFactory = { api },
    )

    @Test
    fun `加载成功进入 Content 且字段完整`() = runTest {
        val api = FakeApi().apply {
            detail = CaseDetailDto(
                id = "case-1",
                name = "写入笔记",
                category = "核心功能",
                severity = "P0",
                expectedTools = listOf("write_note"),
                input = "写入「子倪加油」",
                expectedOutput = "笔记写入成功",
                maxSteps = 6,
                enabled = true,
            )
        }
        val vm = vm(api)
        advanceUntilIdle()

        val state = vm.state.value
        assertTrue("实际=$state", state is CaseDetailUiState.Content)
        state as CaseDetailUiState.Content
        assertEquals("写入笔记", state.case.name)
        assertEquals(listOf("write_note"), state.case.expectedTools)
        assertEquals(6, state.case.maxSteps)
    }

    @Test
    fun `用例不存在时给出返回列表刷新的提示`() = runTest {
        val api = FakeApi().apply {
            error = ApiError.Http(404, "case_not_found", "用例不存在")
        }
        val vm = vm(api)
        advanceUntilIdle()

        val state = vm.state.value
        assertTrue("实际=$state", state is CaseDetailUiState.Failed)
        assertTrue((state as CaseDetailUiState.Failed).message.contains("不存在"))
    }

    @Test
    fun `失败后重试可恢复为 Content`() = runTest {
        val api = FakeApi().apply { error = ApiError.Network(java.io.IOException("boom")) }
        val vm = vm(api)
        advanceUntilIdle()
        assertTrue(vm.state.value is CaseDetailUiState.Failed)

        api.error = null
        api.detail = CaseDetailDto(id = "case-1", name = "恢复后")
        vm.retry()
        advanceUntilIdle()

        val state = vm.state.value as CaseDetailUiState.Content
        assertEquals("恢复后", state.case.name)
        assertEquals(2, api.calls)
    }
}
