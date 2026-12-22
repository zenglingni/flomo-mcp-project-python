package com.zengzini.flomotest.feature.cases

import com.zengzini.flomotest.MainDispatcherRule
import com.zengzini.flomotest.core.ApiError
import com.zengzini.flomotest.core.BalanceDto
import com.zengzini.flomotest.core.CaseBriefDto
import com.zengzini.flomotest.core.CaseListPageDto
import com.zengzini.flomotest.core.CreateRunResponse
import com.zengzini.flomotest.core.TestPlatformApi
import kotlinx.coroutines.delay
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import java.io.IOException

/**
 * T1.1 验收测试：列表状态机。
 *
 * 用假 [CasesApi] 而不是 MockWebServer：这里要验证的是**时序**（防抖、乱序），
 * 虚拟时间能精确推进；真实网络的时间不可控，测试会变成碰运气。
 */
class CaseListViewModelTest {

    @get:Rule
    val mainRule = MainDispatcherRule()

    private class FakeApi(
        var response: CaseListPageDto = page("用例A"),
        var error: ApiError? = null,
        /** 每次调用依次取一个延迟，用于构造乱序响应 */
        var latencies: MutableList<Long> = mutableListOf(),
    ) : TestPlatformApi {
        var calls = 0
        var lastQuery = ""
        var lastCategory = ""
        var lastLevel = ""

        var createResponse = CreateRunResponse(runId = 1, accepted = 1, mode = "offline")
        var createError: ApiError? = null
        var lastCaseIds: List<String> = emptyList()
        var lastMode = ""
        var balance = BalanceDto()

        override suspend fun listCases(
            query: String,
            category: String,
            level: String,
            page: Int,
        ): CaseListPageDto {
            calls++
            lastQuery = query
            lastCategory = category
            lastLevel = level
            val wait = if (latencies.isEmpty()) 0L else latencies.removeAt(0)
            if (wait > 0) delay(wait)
            error?.let { throw it }
            return response
        }

        override suspend fun getCase(id: String): com.zengzini.flomotest.core.CaseDetailDto =
            com.zengzini.flomotest.core.CaseDetailDto(id = id)

        override suspend fun createRun(caseIds: List<String>, mode: String): CreateRunResponse {
            lastCaseIds = caseIds
            lastMode = mode
            createError?.let { throw it }
            return createResponse
        }

        override suspend fun getBalance(): BalanceDto = balance
    }

    private fun vm(api: TestPlatformApi) = CaseListViewModel(
        baseUrlProvider = { "http://test.local" },
        apiFactory = { api },
        debounceMs = 300,
    )

    @Test
    fun `初始化后加载成功进入 Content`() = runTest {
        val api = FakeApi(response = page("用例A", "用例B", total = 2))
        val vm = vm(api)

        advanceUntilIdle()

        val state = vm.state.value
        assertTrue("实际=${state}", state is CaseListUiState.Content)
        state as CaseListUiState.Content
        assertEquals(2, state.items.size)
        assertEquals(2, state.total)
    }

    @Test
    fun `无数据显示 Empty 且筛选未激活`() = runTest {
        val vm = vm(FakeApi(response = CaseListPageDto(items = emptyList(), total = 0)))

        advanceUntilIdle()

        val state = vm.state.value
        assertTrue("实际=$state", state is CaseListUiState.Empty)
        assertEquals(false, (state as CaseListUiState.Empty).filters.isActive)
    }

    @Test
    fun `带筛选的空结果 Empty 中筛选为激活态`() = runTest {
        val vm = vm(FakeApi(response = CaseListPageDto(items = emptyList(), total = 0)))
        advanceUntilIdle()

        vm.onFilterChange(category = "边界场景", level = "P1")
        advanceUntilIdle()

        val state = vm.state.value as CaseListUiState.Empty
        assertEquals(true, state.filters.isActive)
        assertEquals("边界场景", state.filters.category)
        assertEquals("P1", state.filters.level)
    }

    @Test
    fun `网络错误进入 Failed 并给出可操作文案`() = runTest {
        val api = FakeApi().apply { error = ApiError.Network(IOException("boom")) }
        val vm = vm(api)

        advanceUntilIdle()

        val state = vm.state.value
        assertTrue("实际=$state", state is CaseListUiState.Failed)
        assertTrue((state as CaseListUiState.Failed).message.contains("网络不可达"))
    }

    @Test
    fun `搜索防抖 300ms 内连续输入只发一次请求`() = runTest {
        val api = FakeApi()
        val vm = vm(api)
        advanceUntilIdle()
        val baseline = api.calls // 初始化那一次

        vm.onQueryChange("写")
        advanceTimeBy(100)
        vm.onQueryChange("写入")
        advanceTimeBy(100)
        vm.onQueryChange("写入笔")
        advanceTimeBy(299)
        assertEquals("防抖期内不应新增请求", baseline, api.calls)

        advanceUntilIdle()
        assertEquals(baseline + 1, api.calls)
        assertEquals("写入笔", api.lastQuery)
    }

    @Test
    fun `切换查询时旧请求被取消 只展示最新结果`() = runTest {
        // 第 1 次（初始化）立即返回；第 2 次慢 500ms；第 3 次立即返回
        val api = FakeApi(latencies = mutableListOf(0L, 500L, 0L))
        val vm = vm(api)
        advanceUntilIdle()

        api.response = page("旧结果")
        vm.onQueryChange("a")
        advanceTimeBy(310) // 慢请求已发出，挂起中

        api.response = page("新结果")
        vm.onQueryChange("ab")
        advanceTimeBy(310) // 旧请求被 cancel，新请求返回
        advanceUntilIdle()

        val state = vm.state.value as CaseListUiState.Content
        assertEquals("新结果", state.items.first().name)
        assertEquals("ab", api.lastQuery)
    }

    @Test
    fun `清空筛选后重新加载且条件为空`() = runTest {
        val api = FakeApi()
        val vm = vm(api)
        advanceUntilIdle()

        vm.onFilterChange(category = "边界场景", level = "P0")
        advanceUntilIdle()
        vm.clearFilters()
        advanceUntilIdle()

        assertEquals("", api.lastCategory)
        assertEquals("", api.lastLevel)
        assertEquals("", api.lastQuery)
    }

    @Test
    fun `勾选后提交执行成功 清空选中并带回 runId`() = runTest {
        val api = FakeApi().apply {
            createResponse = CreateRunResponse(runId = 7, accepted = 2, mode = "offline")
        }
        val vm = vm(api)
        advanceUntilIdle()

        vm.toggleSelect("a")
        vm.toggleSelect("b")
        assertEquals(setOf("a", "b"), vm.selected.value)

        vm.submitRun("offline")
        advanceUntilIdle()

        val state = vm.submit.value as RunSubmitUiState.Started
        assertEquals(7, state.runId)
        assertEquals(2, state.accepted)
        assertTrue("提交成功后应清空勾选", vm.selected.value.isEmpty())
        assertEquals(listOf("a", "b"), api.lastCaseIds)
        assertEquals("offline", api.lastMode)
    }

    @Test
    fun `空选中提交直接失败并提示去勾选`() = runTest {
        val api = FakeApi()
        val vm = vm(api)
        advanceUntilIdle()

        vm.submitRun("offline")
        advanceUntilIdle()

        val state = vm.submit.value as RunSubmitUiState.Failed
        assertTrue(state.message.contains("勾选"))
        assertEquals("不应发起请求", 0, api.lastCaseIds.size)
    }

    @Test
    fun `提交失败映射服务端原文而不是笼统的提交失败`() = runTest {
        val api = FakeApi().apply {
            createError = ApiError.Http(422, "insufficient_balance", "模型账户余额不足（当前 ¥0.12）")
        }
        val vm = vm(api)
        advanceUntilIdle()

        vm.toggleSelect("a")
        vm.submitRun("real")
        advanceUntilIdle()

        val state = vm.submit.value as RunSubmitUiState.Failed
        assertTrue("实际=${state.message}", state.message.contains("余额不足"))
    }

    private companion object {
        fun page(vararg names: String, total: Int = names.size) = CaseListPageDto(
            items = names.map { CaseBriefDto(id = it, name = it) },
            total = total,
            page = 1,
            pages = 1,
        )
    }
}
