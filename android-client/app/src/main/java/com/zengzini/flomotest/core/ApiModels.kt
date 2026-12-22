package com.zengzini.flomotest.core

import kotlinx.serialization.Serializable

/**
 * 接口数据结构。
 *
 * 约定：所有字段都用 `decodeIfPresent` 的等价物（可空 + 默认值），
 * 因为服务端历史上改过字段；老客户端遇到缺字段应当降级展示，而不是整页白屏。
 */

/** `GET /healthz` → `{"status":"ok","db":"ok","cases":11}` */
@Serializable
data class HealthDto(
    val status: String = "",
    val db: String = "",
    val cases: Int = 0,
)
