package com.zengzini.flomotest.feature.cases

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import com.zengzini.flomotest.ui.theme.Spacing

/** 与服务端 `category` / `level` 取值一致；点已选中的 chip 即取消该维度 */
val CASE_CATEGORIES = listOf("核心功能", "边界场景", "异常场景")
val CASE_LEVELS = listOf("P0", "P1", "P2")

/**
 * 筛选面板。
 *
 * 一处与 iOS 端的差异：iOS 原型里分类可多选，但服务端 `/api/cases` 的
 * `category` / `level` 都是单值参数。这里按**单选**实现——
 * 与其在客户端拼一个服务端不支持的"多选"假象，不如让交互与接口能力一致。
 * 多选需要服务端改造，已记入 spec §6 偏差表。
 */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
fun FilterSheet(
    current: CaseFilters,
    onDismiss: () -> Unit,
    onApply: (category: String, level: String) -> Unit,
    onReset: () -> Unit,
) {
    var category by remember { mutableStateOf(current.category) }
    var level by remember { mutableStateOf(current.level) }

    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = Spacing.l)
                .padding(bottom = Spacing.xl),
            verticalArrangement = Arrangement.spacedBy(Spacing.m),
        ) {
            Text(
                text = "筛选",
                style = MaterialTheme.typography.titleMedium,
                modifier = Modifier.semantics { heading() },
            )

            Text(
                text = "分类",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            FlowRow(horizontalArrangement = Arrangement.spacedBy(Spacing.s)) {
                CASE_CATEGORIES.forEach { item ->
                    FilterChip(
                        selected = category == item,
                        onClick = { category = if (category == item) "" else item },
                        label = { Text(item) },
                    )
                }
            }

            Text(
                text = "级别",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            FlowRow(horizontalArrangement = Arrangement.spacedBy(Spacing.s)) {
                CASE_LEVELS.forEach { item ->
                    FilterChip(
                        selected = level == item,
                        onClick = { level = if (level == item) "" else item },
                        label = { Text(item) },
                    )
                }
            }

            Row(horizontalArrangement = Arrangement.spacedBy(Spacing.s)) {
                OutlinedButton(
                    onClick = {
                        category = ""
                        level = ""
                        onReset()
                    },
                    modifier = Modifier.weight(1f),
                ) {
                    Text("重置")
                }
                Button(
                    onClick = { onApply(category, level) },
                    modifier = Modifier.weight(1f),
                ) {
                    Text("应用")
                }
            }
        }
    }
}
