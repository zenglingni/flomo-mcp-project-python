package com.zengzini.flomotest.feature.cases

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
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
import androidx.compose.ui.unit.dp
import com.zengzini.flomotest.ui.theme.Spacing

/**
 * 执行确认面板。
 *
 * 关键交互决策：**余额不足时直接把主按钮禁用**，而不是让用户点了再吃一个 422。
 * 真实模式会消耗模型额度，把一个注定失败的请求挡在点击之前，比事后报错负责。
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ModeConfirmSheet(
    selectedCount: Int,
    balance: BalanceUiState,
    submitting: Boolean,
    onDismiss: () -> Unit,
    onConfirm: (mode: String) -> Unit,
) {
    var mode by remember { mutableStateOf("offline") }

    val blocked = mode == "real" && when (val b = balance) {
        is BalanceUiState.Loaded -> b.balance.blocksExecution
        BalanceUiState.Loading -> true // 余额未知时不允许提交真实模式
        is BalanceUiState.Failed -> true // 查不到余额也不冒险
    }
    val canSubmit = !submitting && !blocked && selectedCount > 0

    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = Spacing.l)
                .padding(bottom = Spacing.xl),
            verticalArrangement = Arrangement.spacedBy(Spacing.m),
        ) {
            Text(
                text = "执行 $selectedCount 条用例",
                style = MaterialTheme.typography.titleMedium,
                modifier = Modifier.semantics { heading() },
            )

            Row(horizontalArrangement = Arrangement.spacedBy(Spacing.s)) {
                FilterChip(
                    selected = mode == "offline",
                    onClick = { mode = "offline" },
                    label = { Text("离线") },
                )
                FilterChip(
                    selected = mode == "real",
                    onClick = { mode = "real" },
                    label = { Text("真实模型") },
                )
            }

            Text(
                text = if (mode == "offline") {
                    "回放规则执行，不调用模型，不消耗额度"
                } else {
                    "调用真实模型，会消耗账户额度"
                },
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )

            if (mode == "real") {
                when (val b = balance) {
                    BalanceUiState.Loading -> Row(
                        horizontalArrangement = Arrangement.spacedBy(Spacing.s),
                    ) {
                        CircularProgressIndicator(
                            modifier = Modifier.padding(end = Spacing.xs),
                            strokeWidth = 2.dp,
                        )
                        Text("正在查询余额…", style = MaterialTheme.typography.bodySmall)
                    }

                    is BalanceUiState.Failed -> Text(
                        text = "余额查询失败：${b.message}",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.error,
                    )

                    is BalanceUiState.Loaded -> Text(
                        text = buildString {
                            append("当前余额：").append(b.balance.displayTotal)
                            if (b.balance.blocksExecution) append("（不足，已禁用提交）")
                        },
                        style = MaterialTheme.typography.bodySmall,
                        color = if (b.balance.blocksExecution) {
                            MaterialTheme.colorScheme.error
                        } else {
                            MaterialTheme.colorScheme.onSurfaceVariant
                        },
                    )
                }
            }

            Row(horizontalArrangement = Arrangement.spacedBy(Spacing.s)) {
                OutlinedButton(
                    onClick = onDismiss,
                    modifier = Modifier.weight(1f),
                    enabled = !submitting,
                ) {
                    Text("取消")
                }
                Button(
                    onClick = { onConfirm(mode) },
                    modifier = Modifier.weight(1f),
                    enabled = canSubmit,
                ) {
                    Text(if (submitting) "提交中…" else "开始执行")
                }
            }
        }
    }
}
