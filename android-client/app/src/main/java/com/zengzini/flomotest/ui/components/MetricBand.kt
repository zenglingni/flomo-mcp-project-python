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
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import com.zengzini.flomotest.core.RunSummaryBlockDto
import com.zengzini.flomotest.ui.theme.LocalExtendedColors
import com.zengzini.flomotest.ui.theme.MonoTextStyle
import com.zengzini.flomotest.ui.theme.Radius
import com.zengzini.flomotest.ui.theme.Spacing

/**
 * 结果指标带：通过率 / P0 失败 / 耗时 / 模式。
 *
 * 整批环境异常（`summary.error != null`）时四格全部显示 `—`：
 * 那时的高失败率与耗时都不代表用例质量，展示具体数字会误导排查方向。
 */
@Composable
fun MetricBand(summary: RunSummaryBlockDto, modifier: Modifier = Modifier) {
    val degraded = summary.error != null
    val extended = LocalExtendedColors.current

    Surface(
        modifier = modifier
            .fillMaxWidth()
            .semantics {
                contentDescription = if (degraded) {
                    "指标已降级：本批执行环境异常"
                } else {
                    "通过率 ${summary.passRate?.let { "$it%" } ?: "未知"}，" +
                        "P0 失败 ${summary.p0Failed} 条，" +
                        "耗时 ${summary.elapsedMs?.let { "${it / 1000} 秒" } ?: "未知"}，" +
                        "模式 ${if (summary.mode == "real") "真实模型" else "离线"}"
                }
            },
        color = MaterialTheme.colorScheme.surfaceVariant,
        shape = MaterialTheme.shapes.medium,
    ) {
        Row(
            modifier = Modifier.padding(vertical = Spacing.m),
            horizontalArrangement = Arrangement.SpaceEvenly,
        ) {
            Cell(
                label = "通过率",
                value = if (degraded) "—" else summary.passRate?.let { "$it%" } ?: "—",
                highlight = !degraded && summary.passRate == 100,
                highlightColor = extended.success,
            )
            Cell(
                label = "P0 失败",
                value = if (degraded) "—" else "${summary.p0Failed}",
                highlightColor = MaterialTheme.colorScheme.error,
            )
            Cell(
                label = "耗时",
                value = if (degraded) "—" else summary.elapsedMs?.let { "${it / 1000}s" } ?: "—",
            )
            Cell(
                label = "模式",
                value = when {
                    degraded -> "—"
                    summary.mode == "real" -> "真实"
                    else -> "离线"
                },
            )
        }
    }
}

@Composable
private fun Cell(
    label: String,
    value: String,
    highlight: Boolean = false,
    highlightColor: androidx.compose.ui.graphics.Color = MaterialTheme.colorScheme.onSurface,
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
            color = if (highlight) highlightColor else MaterialTheme.colorScheme.onSurface,
            textAlign = TextAlign.Center,
        )
    }
}
