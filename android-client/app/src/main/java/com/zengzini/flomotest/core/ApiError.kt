package com.zengzini.flomotest.core

/**
 * 网络层统一异常。
 *
 * 不允许把 OkHttp 的 `IOException`、`SerializationException` 直接抛给 UI——
 * 那样每处调用点都要自己判断异常类型，文案也会散落各处。
 * 这里统一收敛成四类，每类自带面向用户的中文文案。
 */
sealed class ApiError(message: String, cause: Throwable? = null) : Exception(message, cause) {

    /** 连不上：地址写错、服务没起、不在同一网段 */
    class Network(cause: Throwable) : ApiError("网络不可达", cause)

    /** 连上了但超时：服务在跑但响应慢，或地址指向了不可达的主机 */
    class Timeout(cause: Throwable) : ApiError("连接超时", cause)

    /** 服务返回了非 2xx。`code` 取自响应体 `{"error":..., "code":...}`，可能为空 */
    class Http(
        val status: Int,
        val code: String?,
        val detail: String?,
    ) : ApiError("HTTP $status")

    /** 响应体不是预期 JSON，通常是版本不一致 */
    class Decoding(cause: Throwable) : ApiError("响应格式异常", cause)

    /** 地址本身不合法（缺协议头等），属于用户输入问题 */
    class InvalidUrl(detail: String) : ApiError(detail)

    /** 给 UI 直接展示的文案：能指明下一步该做什么 */
    fun userMessage(): String = when (this) {
        is Network -> "网络不可达：检查服务地址是否可访问、服务是否已启动"
        is Timeout -> "连接超时：服务响应过慢或地址不可达"
        is Http -> when (status) {
            402 -> "模型余额不足，无法执行"
            404 -> "接口不存在（$detail）"
            422 -> detail ?: "请求参数不合法"
            in 500..599 -> "服务内部错误（HTTP $status）"
            else -> detail ?: "请求失败（HTTP $status）"
        }
        is Decoding -> "响应格式异常：可能客户端与服务端版本不一致"
        is InvalidUrl -> message ?: "服务地址不合法"
    }
}
