package com.zengzini.flomotest.core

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
