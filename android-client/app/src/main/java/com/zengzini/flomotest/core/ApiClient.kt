package com.zengzini.flomotest.core

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.DeserializationStrategy
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.net.SocketTimeoutException
import java.util.concurrent.TimeUnit

/**
 * 服务端 JSON 接口的唯一入口。
 *
 * 三条红线（见 DEV-PLAN §2）：
 * 1. 只有这里能创建/持有 OkHttpClient，其它类一律不得直接发请求；
 * 2. 地址合法性只在这里校验一次，上层不做重复判断；
 * 3. 所有异常在出口处转成 [ApiError]，不向上泄漏 OkHttp/序列化异常。
 */
class ApiClient(
    baseUrl: String,
    private val http: OkHttpClient = httpClientForTesting ?: sharedHttpClient,
) : TestPlatformApi {
    /** 去掉尾部斜杠，避免拼出 `//healthz` 这种双斜杠路径 */
    val baseUrl: String = baseUrl.trim().trimEnd('/')

    init {
        requireValidBaseUrl(this.baseUrl)
    }

    /** 存活探针，同时带回用例总数，用于设置页"检测连接" */
    suspend fun health(): HealthDto = get("/healthz", HealthDto.serializer())

    override suspend fun listCases(
        query: String,
        category: String,
        level: String,
        page: Int,
    ): CaseListPageDto = get(
        path = buildString {
            append("/api/cases?page=").append(page)
            if (query.isNotBlank()) append("&q=").append(encode(query))
            if (category.isNotBlank()) append("&category=").append(encode(category))
            if (level.isNotBlank()) append("&level=").append(encode(level))
        },
        deserializer = CaseListPageDto.serializer(),
    )

    private fun encode(value: String): String =
        java.net.URLEncoder.encode(value, "UTF-8")

    override suspend fun getCase(id: String): CaseDetailDto =
        get("/api/cases/${encode(id)}", CaseDetailDto.serializer())

    /** 发起执行：服务端 201 立即返回 run_id，不等执行完成 */
    override suspend fun createRun(caseIds: List<String>, mode: String): CreateRunResponse = post(
        path = "/api/runs",
        bodyJson = json.encodeToString(
            CreateRunRequest.serializer(),
            CreateRunRequest(caseIds = caseIds, mode = mode),
        ),
        deserializer = CreateRunResponse.serializer(),
    )

    /** 模型账户余额。服务端查不到时返回 200 + state=unknown，不会抛 */
    override suspend fun getBalance(): BalanceDto = get("/api/balance", BalanceDto.serializer())

    /** 执行进度：轮询这个接口，`finished=true` 后应停止 */
    override suspend fun getRunProgress(runId: Int): RunProgressDto =
        get("/api/runs/$runId", RunProgressDto.serializer())

    /** 执行记录列表（最新在前） */
    override suspend fun listRuns(page: Int): RunListPageDto =
        get("/api/runs?page=$page", RunListPageDto.serializer())

    /** 结果详情：概览 + 逐条结果 */
    override suspend fun getRunResults(runId: Int): RunResultsDto =
        get("/api/runs/$runId/results", RunResultsDto.serializer())

    // ---------------------------------------------------------------- 内部实现

    /** 拼路径 → 发请求 → 解码；错误映射统一在 [execute] 里做，这里只管组装 */
    private suspend fun <T> get(
        path: String,
        deserializer: DeserializationStrategy<T>,
    ): T = execute(
        request = Request.Builder().url(baseUrl + path).get().build(),
        deserializer = deserializer,
    )

    /**
     * POST 只服务创建执行一个接口，但和 [get] 一样走 [execute]：
     * 状态码、错误体解析、超时映射只有一份实现，避免两个方法各错一次。
     */
    private suspend fun <T> post(
        path: String,
        bodyJson: String,
        deserializer: DeserializationStrategy<T>,
    ): T = execute(
        request = Request.Builder()
            .url(baseUrl + path)
            .post(bodyJson.toRequestBody(JSON_MEDIA_TYPE))
            .build(),
        deserializer = deserializer,
    )

    private suspend fun <T> execute(
        request: Request,
        deserializer: DeserializationStrategy<T>,
    ): T = withContext(Dispatchers.IO) {
        try {
            http.newCall(request).execute().use { response ->
                val bodyText = response.body?.string().orEmpty()
                if (!response.isSuccessful) {
                    // 错误体约定为 {"error": "...", "code": "..."}；解析失败也不能再抛，否则真实状态码丢失
                    val (error, code) = parseErrorBody(bodyText)
                    throw ApiError.Http(response.code, code, error)
                }
                json.decodeFromString(deserializer, bodyText)
            }
        } catch (e: ApiError) {
            // 已是收敛后的异常，原样抛出，避免被下面的 catch 二次包装
            throw e
        } catch (e: SocketTimeoutException) {
            throw ApiError.Timeout(e)
        } catch (e: IOException) {
            throw ApiError.Network(e)
        } catch (e: Exception) {
            // 字段缺失、类型不匹配、非法 JSON 都落这里
            throw ApiError.Decoding(e)
        }
    }

    private fun parseErrorBody(body: String): Pair<String?, String?> = try {
        val obj = json.parseToJsonElement(body).jsonObject
        obj["error"]?.jsonPrimitive?.contentOrNull to obj["code"]?.jsonPrimitive?.contentOrNull
    } catch (_: Exception) {
        null to null
    }

    companion object {
        /**
         * UI 测试专用钩子：只替换底层 OkHttpClient，ViewModel / 解码 / 错误映射全部走线上路径。
         *
         * 这是刻意的最小侵入——若在 ViewModel 层塞假数据，UI 测试跑的就是另一套代码，
         * 线上解码错误照样漏网。release 下它恒为 null，零开销。
         */
        @Volatile
        var httpClientForTesting: OkHttpClient? = null

        private val JSON_MEDIA_TYPE = "application/json; charset=utf-8".toMediaType()

        private val json = Json {
            ignoreUnknownKeys = true // 服务端加字段时老客户端不该崩
            coerceInputValues = true
            // 老记录里 trace/diffs 可能显式为 null：按"缺省"处理，走字段默认值，
            // 否则一条 null 就会让整页结果解析失败
            explicitNulls = false
        }

        private val sharedHttpClient: OkHttpClient by lazy {
            OkHttpClient.Builder()
                .connectTimeout(5, TimeUnit.SECONDS)
                .readTimeout(30, TimeUnit.SECONDS) // 创建执行接口会等待执行器，给足时间
                .writeTimeout(15, TimeUnit.SECONDS)
                .build()
        }

        /**
         * 地址校验只在建客户端时做一次。
         * 刻意不校验「能否连通」——那是网络层的事，不是字符串的事。
         */
        fun requireValidBaseUrl(url: String) {
            if (!url.startsWith("http://") && !url.startsWith("https://")) {
                throw ApiError.InvalidUrl("服务地址需以 http:// 或 https:// 开头")
            }
            val hostPart = url.removePrefix("http://").removePrefix("https://")
            if (hostPart.isBlank() || hostPart.startsWith(":")) {
                throw ApiError.InvalidUrl("服务地址缺少主机名")
            }
        }
    }
}
