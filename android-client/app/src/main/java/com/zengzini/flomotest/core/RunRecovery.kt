package com.zengzini.flomotest.core

/**
 * 发起执行失败的分类。
 *
 * 服务端用 `code` 区分失败原因，客户端必须逐条映射成**可操作**的提示：
 * 「余额不足」要引导去充值或切离线，「已有任务在执行」要引导去看当前进度。
 * 全都显示"提交失败"等于把排查成本转嫁给用户。
 */
enum class RunFailure {
    Busy,
    EmptySelection,
    CaseDeleted,
    ModelKeyMissing,
    InsufficientBalance,
    InvalidMode,
    Network,
    Server,
    Unknown,
}

data class RunSubmitError(
    val failure: RunFailure,
    val message: String,
)

/**
 * 把网络层异常翻译成提交失败提示。
 *
 * 返回 `null` 表示这不是"提交执行"语境下的错误（例如 401），由调用方按通用错误处理。
 */
fun ApiError.toRunSubmitError(): RunSubmitError? = when (this) {
    is ApiError.Http -> {
        val failure = when (code) {
            "run_in_progress" -> RunFailure.Busy
            "empty_selection" -> RunFailure.EmptySelection
            "case_not_found" -> RunFailure.CaseDeleted
            "model_key_missing" -> RunFailure.ModelKeyMissing
            "insufficient_balance" -> RunFailure.InsufficientBalance
            "invalid_mode" -> RunFailure.InvalidMode
            else -> null
        }
        if (failure == null) {
            RunSubmitError(RunFailure.Unknown, userMessage())
        } else {
            RunSubmitError(failure, detail ?: userMessage())
        }
    }
    is ApiError.Network -> RunSubmitError(RunFailure.Network, userMessage())
    is ApiError.Timeout -> RunSubmitError(RunFailure.Network, userMessage())
    is ApiError.Decoding -> RunSubmitError(RunFailure.Server, userMessage())
    is ApiError.InvalidUrl -> RunSubmitError(RunFailure.Unknown, userMessage())
}
