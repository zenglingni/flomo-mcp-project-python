package com.zengzini.flomotest.ui.components

import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import com.zengzini.flomotest.ui.theme.LocalExtendedColors
import com.zengzini.flomotest.ui.theme.Radius
import com.zengzini.flomotest.ui.theme.Spacing

/**
 * 状态徽标。
 *
 * 颜色 + 文字双通道：色盲用户与 TalkBack 都能拿到状态，不靠颜色单独表意。
 */
@Composable
fun StatusBadge(
    status: String,
    modifier: Modifier = Modifier,
    labelOverride: String? = null,
) {
    val extended = LocalExtendedColors.current
    val (label, color) = when (status) {
        "passed" -> "通过" to extended.success
        "failed" -> "未通过" to MaterialTheme.colorScheme.error
        "skipped" -> "已跳过" to MaterialTheme.colorScheme.onSurfaceVariant
        "running" -> "执行中" to extended.info
        "error" -> "异常" to MaterialTheme.colorScheme.error
        else -> status to MaterialTheme.colorScheme.onSurfaceVariant
    }
    val text = labelOverride ?: label

    Surface(
        modifier = modifier.semantics { contentDescription = "状态：$text" },
        color = color.copy(alpha = 0.14f),
        shape = RoundedCornerShape(Radius.chip),
    ) {
        Text(
            text = text,
            style = MaterialTheme.typography.labelSmall,
            color = color,
            modifier = Modifier.padding(horizontal = Spacing.s, vertical = Spacing.xs),
        )
    }
}
