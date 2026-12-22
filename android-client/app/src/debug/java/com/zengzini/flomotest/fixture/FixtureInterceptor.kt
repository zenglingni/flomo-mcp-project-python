package com.zengzini.flomotest.fixture

import okhttp3.Interceptor
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import java.io.IOException

/**
 * 传输层 fixture：在 OkHttp 拦截器里直接返回响应，**不经过网络**。
 *
 * 关键点：它替换的是最底层，之上的 ApiClient 解码、错误映射、ViewModel 状态机、
 * Compose 渲染全部与线上同一份代码。这样 UI 测试失败时才真的能定位到产品代码。
 */
class FixtureInterceptor(
    private val scenario: FixtureScenario,
) : Interceptor {

    override fun intercept(chain: Interceptor.Chain): Response {
        val request = chain.request()

        // 网络异常必须在传输层抛 IOException，才能走到 ApiError.Network 的映射分支；
        // 返回 500 是另一种场景（服务端活着但报错），不能混用
        if (scenario == FixtureScenario.NetworkError) {
            throw IOException("fixture: 模拟网络不可达")
        }

        val fixture = Fixtures.respond(
            scenario = scenario,
            method = request.method,
            path = request.url.encodedPath,
            query = request.url.query,
        )

        return Response.Builder()
            .request(request)
            .protocol(Protocol.HTTP_1_1)
            .code(fixture.status)
            .message("fixture")
            .body(fixture.body.toResponseBody("application/json; charset=utf-8".toMediaType()))
            .build()
    }

    companion object {
        /** 装到 ApiClient 的测试钩子上；不设置任何超时之外的配置，保持与线上 client 行为一致 */
        fun install(scenario: FixtureScenario) {
            com.zengzini.flomotest.core.ApiClient.httpClientForTesting =
                OkHttpClient.Builder()
                    .addInterceptor(FixtureInterceptor(scenario))
                    .build()
        }

        fun reset() {
            com.zengzini.flomotest.core.ApiClient.httpClientForTesting = null
        }
    }
}
