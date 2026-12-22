package com.zengzini.flomotest.core

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement

/**
 * 接口数据结构。
 *
 * 约定：所有字段都给默认值（等价于 iOS 端的 `decodeIfPresent`），
 * 服务端历史上改过字段；老客户端遇到缺字段应降级展示，而不是整页白屏。
 */

/** `GET /healthz` → `{"status":"ok","db":"ok","cases":11}` */
@Serializable
data class HealthDto(
    val status: String = "",
    val db: String = "",
    val cases: Int = 0,
)

/** 列表项。注意：刻意不回传完整 `input`（单条可达 2000 字），只给 80 字预览 */
@Serializable
data class CaseBriefDto(
    val id: String = "",
    val name: String = "",
    val category: String = "",
    val severity: String = "",
    @SerialName("expected_tools") val expectedTools: List<String> = emptyList(),
    @SerialName("input_preview") val inputPreview: String = "",
    @SerialName("updated_at") val updatedAt: String = "",
    val enabled: Boolean = true,
)

/** `GET /api/cases` 的分页信封 */
@Serializable
data class CaseListPageDto(
    val items: List<CaseBriefDto> = emptyList(),
    val total: Int = 0,
    val page: Int = 1,
    val pages: Int = 1,
)

/** `GET /api/cases/{id}`：在列表字段基础上补全 input / expected_output / max_steps */
@Serializable
data class CaseDetailDto(
    val id: String = "",
    val name: String = "",
    val category: String = "",
    val severity: String = "",
    @SerialName("expected_tools") val expectedTools: List<String> = emptyList(),
    @SerialName("updated_at") val updatedAt: String = "",
    val enabled: Boolean = true,
    val input: String = "",
    @SerialName("expected_output") val expectedOutput: String = "",
    @SerialName("max_steps") val maxSteps: Int = 0,
)

/** `POST /api/runs` 请求体 */
@Serializable
data class CreateRunRequest(
    @SerialName("case_ids") val caseIds: List<String>,
    val mode: String,
)

/** `POST /api/runs` 201 响应：`accepted` 是真正入库的用例数（停用的会被剔除） */
@Serializable
data class CreateRunResponse(
    @SerialName("run_id") val runId: Int = 0,
    val accepted: Int = 0,
    val mode: String = "",
)

/**
 * `GET /api/runs/{id}` 进度。
 *
 * `done` 与 `total` 分开：正序进度条用 `done/total`，
 * 而通过率要用 `pass_rate`（服务端算好，客户端不重复计算，避免两端口径不一致）。
 *
 * 注意 `current` 是**对象**（`{"case_id":..,"name":..}`），只有存在 `running` 行时非 null。
 * 曾误声明为 `String?`：离线批秒级完成，首轮轮询时 `current` 恒为 null 所以看不出问题；
 * 真实模式单条要跑几秒，首个轮询必然拿到对象，整页直接解成"响应格式异常"。
 */
@Serializable
data class RunProgressDto(
    val id: Int = 0,
    val status: String = "",
    val mode: String = "",
    val total: Int = 0,
    val done: Int = 0,
    val passed: Int = 0,
    val failed: Int = 0,
    @SerialName("elapsed_ms") val elapsedMs: Int? = null,
    val current: RunningCaseDto? = null,
    val error: String? = null,
    val finished: Boolean = false,
    @SerialName("pass_rate") val passRate: Int? = null,
    @SerialName("p0_failed") val p0Failed: Int? = null,
    @SerialName("current_case") val currentCase: String? = null,
) {
    /** 正在执行的用例名：`current_case` 缺失时退到 `current.name`，两个字段服务端都会给 */
    val runningCaseName: String?
        get() = current?.name?.takeIf { it.isNotBlank() } ?: currentCase
}

/** 执行中的那一条用例；`name` 对已删除用例会是「（用例已删除）」 */
@Serializable
data class RunningCaseDto(
    @SerialName("case_id") val caseId: String = "",
    val name: String = "",
)

/** `GET /api/runs` 列表项 */
@Serializable
data class RunSummaryDto(
    val id: Int = 0,
    val status: String = "",
    val mode: String = "",
    val total: Int = 0,
    val passed: Int = 0,
    val failed: Int = 0,
    @SerialName("pass_rate") val passRate: Int? = null,
    @SerialName("elapsed_ms") val elapsedMs: Int? = null,
    @SerialName("started_at") val startedAt: String? = null,
    val finished: Boolean = false,
)

@Serializable
data class RunListPageDto(
    val items: List<RunSummaryDto> = emptyList(),
    val total: Int = 0,
    val page: Int = 1,
    val pages: Int = 1,
)

/**
 * `GET /api/runs/{id}/results` 的概览块。
 *
 * `error` 非空表示**整批环境异常**（如模型余额不足导致全批失败），
 * 此时界面必须把四个指标全部降级为 `—`，否则 0% 通过率会被误读成"用例真的失败了"。
 */
@Serializable
data class RunSummaryBlockDto(
    val total: Int = 0,
    val passed: Int = 0,
    val failed: Int = 0,
    @SerialName("p0_failed") val p0Failed: Int = 0,
    @SerialName("p0_failed_cases") val p0FailedCases: List<String> = emptyList(),
    @SerialName("pass_rate") val passRate: Int? = null,
    @SerialName("elapsed_ms") val elapsedMs: Int? = null,
    val mode: String = "",
    val finished: Boolean = false,
    val error: String? = null,
)

/** 结果概览 + 逐条结果 */
@Serializable
data class RunResultsDto(
    val summary: RunSummaryBlockDto = RunSummaryBlockDto(),
    val results: List<CaseResultDto> = emptyList(),
)

/**
 * 单条用例结果。
 *
 * 字段类型按服务端真实返回收窄（`steps` 是计数不是列表、`trace`/`diffs` 是对象列表）。
 * 已删除用例的历史记录里 `name` 会是「（用例已删除）」且 `trace` 为空，不能当成解析失败。
 */
@Serializable
data class CaseResultDto(
    @SerialName("case_id") val caseId: String = "",
    val name: String = "",
    val severity: String = "",
    val status: String = "",
    val success: Boolean = false,
    @SerialName("latency_ms") val latencyMs: Int? = null,
    val steps: Int = 0,
    val answer: String = "",
    val trace: List<TraceStepDto> = emptyList(),
    @SerialName("expected_tools") val expectedTools: List<String> = emptyList(),
    val diffs: List<ToolDiffDto> = emptyList(),
    /** 机器可读的判定类型：missing / extra / args_mismatch / no_answer … */
    val kinds: List<String> = emptyList(),
    /** 与 kinds 对齐的中文标签，界面直接展示它，不自己翻译 */
    @SerialName("kind_labels") val kindLabels: List<String> = emptyList(),
    val suggestion: String = "",
    val stdout: String = "",
)

@Serializable
data class TraceStepDto(
    val step: Int = 0,
    val tool: String = "",
    val arguments: String = "",
    val ok: Boolean = false,
    val result: String = "",
)

/** 期望工具与实际工具的对齐结果；`kind` = ok / missing / extra / args_mismatch */
@Serializable
data class ToolDiffDto(
    val expected: String = "",
    val actual: String = "",
    val kind: String = "",
)

/**
 * `GET /api/balance`。
 *
 * `total` 用 [JsonElement] 而不是 String：服务端可能给数字也可能给带单位的字符串，
 * 强类型解析会在其中一种上直接抛异常，而余额只是附加信息，不该让页面挂掉。
 */
@Serializable
data class BalanceDto(
    /** ok / insufficient / nokey / unknown */
    val state: String = "unknown",
    val available: Boolean = false,
    val total: JsonElement? = null,
    val currency: String = "CNY",
    val error: String? = null,
    @SerialName("blocks_execution") val blocksExecution: Boolean = false,
) {
    /** 余额展示文案；拿不到数字就显示状态说明 */
    val displayTotal: String
        get() {
            val raw = total?.let { element ->
                runCatching { element.toString().trim('"') }.getOrNull()
            }
            return when {
                state == "nokey" -> "未配置 Key"
                state == "unknown" -> "查询失败"
                raw.isNullOrBlank() -> "—"
                else -> "$currency $raw"
            }
        }
}
