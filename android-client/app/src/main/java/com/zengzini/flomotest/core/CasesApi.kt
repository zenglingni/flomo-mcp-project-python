package com.zengzini.flomotest.core

import kotlinx.serialization.json.JsonElement

/**
 * 用例列表接口的抽象。
 *
 * 抽出这一层的唯一目的是让 ViewModel 可在 JVM 单测里换成假实现——
 * 直接依赖 [ApiClient]（final class）就必须起 MockWebServer，测不到
 * 「乱序响应丢弃」「防抖只发一次」这类时序行为。
 */
interface CasesApi {
    suspend fun listCases(
        query: String = "",
        category: String = "",
        level: String = "",
        page: Int = 1,
    ): CaseListPageDto

    suspend fun getCase(id: String): CaseDetailDto
}

/**
 * 列表页用到的全部接口。
 *
 * 新增方法给了默认实现（抛 `UnsupportedOperationException`）：
 * 只测列表逻辑的假实现不必被迫实现创建执行，需要时再覆写。
 */
interface TestPlatformApi : CasesApi {
    suspend fun createRun(caseIds: List<String>, mode: String): CreateRunResponse =
        throw UnsupportedOperationException("该假实现未支持 createRun")

    suspend fun getBalance(): BalanceDto =
        throw UnsupportedOperationException("该假实现未支持 getBalance")

    suspend fun getRunProgress(runId: Int): RunProgressDto =
        throw UnsupportedOperationException("该假实现未支持 getRunProgress")

    suspend fun listRuns(page: Int = 1): RunListPageDto =
        throw UnsupportedOperationException("该假实现未支持 listRuns")

    suspend fun getRunResults(runId: Int): RunResultsDto =
        throw UnsupportedOperationException("该假实现未支持 getRunResults")
}
