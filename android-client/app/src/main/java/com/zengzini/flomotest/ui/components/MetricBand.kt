package com.zengzini.flomotest.ui.components

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import com.zengzini.flomotest.core.RunSummaryBlockDto
import com.zengzini.flomotest.ui.theme.LocalExtendedColors
import com.zengzini.flomotest.ui.theme.MonoTextStyle
import com.zengzini.flomotest.ui.theme.Spacing

/**
 * 指标带展示模型。
 *
 * 抽成纯函数的理由：降级规则（哪些格抹掉、哪些格保留）是业务判断，
 * 放在 Composable 里只能靠截图验证，抽出来就能用单测钉死口径。
 */
data class MetricBandModel(
    val passRateText: String,
    val p0FailedText: String,
    val elapsedText: String,
    val modeText: String,
    /** true 表示本批环境异常，指标带需要配合横幅解释 */
    val degraded: Boolean,
    val accessibilityText: String,
)

/**
 * A6 口径：整批环境异常时，**通过率与 P0 失败**降级为 `—`，
 * **耗时与模式保留真实值**。
 *
 * 理由：通过率 0%、P0 失败 6 条在余额不足时是假信号，会让人误以为用例全坏了；
 * 而"这批跑了 11 秒、是真实模式"是事实，保留它有助于判断"是不是真的发起过调用"。
 */
fun metricBandModel(summary: RunSummaryBlockDto): MetricBandModel {
    val degraded = summary.error != null
    val modeLabel = when (summary.mode) {
        "real" -> "真实"
        "offline" -> "离线"
        else -> summary.mode.ifBlank { "—" }
    }
    val elapsedLabel = summary.elapsedMs?.let { "${it / 1000}s" } ?: "—"

    return MetricBandModel(
        passRateText = if (degraded) "—" else summary.passRate?.let { "$it%" } ?: "—",
        p0FailedText = if (degraded) "—" else "${summary.p0Failed}",
        elapsedText = elapsedLabel,
        modeText = modeLabel,
        degraded = degraded,
        accessibilityText = if (degraded) {
            "本批执行环境异常，通过率与 P0 失败不具参考性；耗时 $elapsedLabel，模式 $modeLabel"
        } else {
            "通过率 ${summary.passRate?.let { "$it%" } ?: "未知"}，" +
                "P0 失败 ${summary.p0Failed} 条，耗时 $elapsedLabel，模式 $modeLabel"
        },
    )
}

/** 结果指标带：通过率 / P0 失败 / 耗时 / 模式 */
@Composable
fun MetricBand(summary: RunSummaryBlockDto, modifier: Modifier = Modifier) {
    val model = metricBandModel(summary)
    val extended = LocalExtendedColors.current

    Surface(
        modifier = modifier
            .fillMaxWidth()
            .semantics { contentDescription = model.accessibilityText },
        color = MaterialTheme.colorScheme.surfaceVariant,
        shape = MaterialTheme.shapes.medium,
    ) {
        Row(
            modifier = Modifier.padding(vertical = Spacing.m),
            horizontalArrangement = Arrangement.SpaceEvenly,
        ) {
            Cell(
                label = "通过率",
                value = model.passRateText,
                valueColor = when {
                    model.degraded -> MaterialTheme.colorScheme.onSurfaceVariant
                    summary.passRate == 100 -> extended.success
                    else -> MaterialTheme.colorScheme.onSurface
                },
            )
            Cell(
                label = "P0 失败",
                value = model.p0FailedText,
                valueColor = when {
                    model.degraded -> MaterialTheme.colorScheme.onSurfaceVariant
                    summary.p0Failed > 0 -> MaterialTheme.colorScheme.error
                    else -> MaterialTheme.colorScheme.onSurface
                },
            )
            Cell(label = "耗时", value = model.elapsedText)
            Cell(label = "模式", value = model.modeText)
        }
    }
}

@Composable
private fun Cell(
    label: String,
    value: String,
    valueColor: Color = MaterialTheme.colorScheme.onSurface,
) {
    Column(horizontalAlignment = androidx.compose.ui.Alignment.CenterHorizontally) {
        Text(
            text = label,
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Text(
            text = value,
            style = MonoTextStyle,
            color = valueColor,
            textAlign = TextAlign.Center,
        )
    }
}
