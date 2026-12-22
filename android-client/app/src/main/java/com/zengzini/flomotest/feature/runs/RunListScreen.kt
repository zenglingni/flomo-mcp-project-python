package com.zengzini.flomotest.feature.runs

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.zengzini.flomotest.core.RunSummaryDto
import com.zengzini.flomotest.ui.components.EmptyState
import com.zengzini.flomotest.ui.components.SkeletonRow
import com.zengzini.flomotest.ui.theme.LocalExtendedColors
import com.zengzini.flomotest.ui.theme.MonoTextStyle
import com.zengzini.flomotest.ui.theme.Spacing

/**
 * 执行记录列表。
 *
 * 已有的执行记录是排查入口，所以默认按最新在前展示，并且
 * 只在有未结束记录时轮询——终端用户不需要"列表自己动"。
 */
@Composable
fun RunListScreen(
    onOpenRun: (Int) -> Unit = {},
    viewModel: RunListViewModel = viewModel(
        factory = RunListViewModel.factory(LocalContext.current),
    ),
) {
    var state by remember { mutableStateOf(RunListUiState()) }
    val lifecycle = LocalLifecycleOwner.current.lifecycle

    LaunchedEffect(viewModel) {
        lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) {
            viewModel.listFlow().collect { state = it }
        }
    }

    when {
        state.loading -> Column { repeat(5) { SkeletonRow() } }

        state.error != null -> EmptyState(
            title = "加载失败",
            description = state.error ?: "",
        )

        state.items.isEmpty() -> EmptyState(
            title = "还没有执行记录",
            description = "去用例页勾选用例并执行，这里会出现记录",
        )

        else -> LazyColumn(Modifier.fillMaxSize()) {
            items(state.items, key = { it.id }) { run ->
                RunRow(run = run, onClick = { onOpenRun(run.id) })
                HorizontalDivider(
                    color = MaterialTheme.colorScheme.outlineVariant,
                    thickness = 0.5.dp,
                )
            }
        }
    }
}

@Composable
private fun RunRow(run: RunSummaryDto, onClick: () -> Unit) {
    val extended = LocalExtendedColors.current
    val statusColor = when (run.status) {
        "passed" -> extended.success
        "failed", "error" -> MaterialTheme.colorScheme.error
        else -> MaterialTheme.colorScheme.onSurfaceVariant
    }
    val label = runStatusLabel(run.status)

    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clickable(onClick = onClick)
            .semantics {
                contentDescription =
                    "执行 ${run.id}，$label，共 ${run.total} 条，通过 ${run.passed}，失败 ${run.failed}"
            }
            .padding(horizontal = Spacing.l, vertical = Spacing.m),
        horizontalArrangement = Arrangement.spacedBy(Spacing.m),
    ) {
        Column(
            modifier = Modifier.weight(1f),
            verticalArrangement = Arrangement.spacedBy(Spacing.xs),
        ) {
            Row(horizontalArrangement = Arrangement.spacedBy(Spacing.s)) {
                Text(text = "#${run.id}", style = MonoTextStyle)
                Text(
                    text = label,
                    style = MaterialTheme.typography.bodySmall,
                    color = statusColor,
                )
                Text(
                    text = if (run.mode == "real") "真实" else "离线",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            Text(
                text = "通过 ${run.passed} · 失败 ${run.failed} · 共 ${run.total} 条",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Column(horizontalAlignment = androidx.compose.ui.Alignment.End) {
            Text(
                text = run.passRate?.let { "$it%" } ?: "—",
                style = MonoTextStyle,
                color = statusColor,
            )
            Text(
                text = run.startedAt?.take(16) ?: "排队中",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}
