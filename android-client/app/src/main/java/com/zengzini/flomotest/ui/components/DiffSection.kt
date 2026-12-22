package com.zengzini.flomotest.ui.components

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import com.zengzini.flomotest.core.CaseResultDto
import com.zengzini.flomotest.core.ToolDiffDto
import com.zengzini.flomotest.ui.theme.LocalExtendedColors
import com.zengzini.flomotest.ui.theme.MonoTextStyle
import com.zengzini.flomotest.ui.theme.Radius
import com.zengzini.flomotest.ui.theme.Spacing

/** 差异类型 → 中文标注。服务端 kind_labels 是给整条的，这里给单个 diff 用 */
fun diffKindLabel(kind: String): String = when (kind) {
    "ok" -> "一致"
    "missing" -> "缺失"
    "extra" -> "多余"
    "args_mismatch" -> "参数不同"
    "extra_readonly" -> "多余·只读"
    else -> kind
}

/**
 * 工具轨迹对比：期望段在上、实际段在下。
 *
 * 布局上刻意分两段而不是逐行 diff 表格——手机屏窄，左右对照会被挤成两行，
 * 上下分段才能让"期望"和"实际"各自完整可读。
 */
@Composable
fun DiffSection(result: CaseResultDto, modifier: Modifier = Modifier) {
    val extended = LocalExtendedColors.current

    Column(
        modifier = modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(Spacing.m),
    ) {
        Segment(title = "期望工具", tools = result.expectedTools)

        Segment(
            title = "实际调用",
            tools = result.trace.map { it.tool },
            emptyText = "本次没有调用任何工具",
        )

        if (result.diffs.isNotEmpty()) {
            Text(text = "差异", style = MaterialTheme.typography.titleSmall)
            result.diffs.forEach { diff ->
                DiffRow(diff = diff)
            }
        } else if (!result.success) {
            Text(
                text = "没有可对比的工具轨迹：该用例未产生有效调用",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }

        // 整条判定原因（服务端已给中文标签，直接展示）
        if (result.kindLabels.isNotEmpty()) {
            Text(
                text = "判定：${result.kindLabels.joinToString("、")}",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.error,
            )
        }
    }
}

@Composable
private fun DiffRow(diff: ToolDiffDto) {
    val extended = LocalExtendedColors.current
    val label = diffKindLabel(diff.kind)
    val tint = when (diff.kind) {
        "ok" -> extended.success
        "missing" -> MaterialTheme.colorScheme.error
        else -> extended.warning
    }

    Row(
        modifier = Modifier
            .fillMaxWidth()
            .semantics {
                contentDescription = "${diff.expected} 与 ${diff.actual}，$label"
            },
        horizontalArrangement = Arrangement.spacedBy(Spacing.s),
    ) {
        Surface(
            color = tint.copy(alpha = 0.14f),
            shape = RoundedCornerShape(Radius.chip),
        ) {
            Text(
                text = label,
                style = MaterialTheme.typography.labelSmall,
                color = tint,
                modifier = Modifier.padding(horizontal = Spacing.s, vertical = Spacing.xs),
            )
        }
        Text(
            text = "${diff.expected} → ${diff.actual}",
            style = MonoTextStyle,
            color = MaterialTheme.colorScheme.onSurface,
        )
    }
}

@Composable
private fun Segment(title: String, tools: List<String>, emptyText: String = "无") {
    Column(verticalArrangement = Arrangement.spacedBy(Spacing.xs)) {
        Text(
            text = title,
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        if (tools.isEmpty()) {
            Text(
                text = emptyText,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        } else {
            tools.forEach { tool ->
                Text(text = tool, style = MonoTextStyle)
            }
        }
    }
}
