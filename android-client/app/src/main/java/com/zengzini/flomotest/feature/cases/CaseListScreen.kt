package com.zengzini.flomotest.feature.cases

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.FilterList
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material3.Button
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.zengzini.flomotest.ui.components.CaseRow
import com.zengzini.flomotest.ui.components.EmptyState
import com.zengzini.flomotest.ui.components.SkeletonRow
import com.zengzini.flomotest.ui.theme.Spacing

/**
 * 用例列表。
 *
 * 五态各自呈现不同内容：
 * - Loading → 骨架屏（不用转圈，首屏感知更快）
 * - Content → 计数 + 行列表
 * - Empty（无筛选）→ "还没有用例"，不给按钮（点了也没用）
 * - Empty（有筛选）→ "没有匹配"，给"清除筛选"
 * - Failed → 错误文案 + 重试
 *
 * 勾选与查看详情是两个独立意图：勾选框负责选中，点整行进详情。
 */
@Composable
fun CaseListScreen(
    onOpenDetail: (String) -> Unit = {},
    onOpenRun: (Int) -> Unit = {},
    viewModel: CaseListViewModel = viewModel(
        factory = CaseListViewModel.factory(LocalContext.current),
    ),
) {
    val state by viewModel.state.collectAsStateWithLifecycle()
    val query by viewModel.query.collectAsStateWithLifecycle()
    val selected by viewModel.selected.collectAsStateWithLifecycle()
    val submit by viewModel.submit.collectAsStateWithLifecycle()
    val balance by viewModel.balance.collectAsStateWithLifecycle()

    var showFilter by rememberSaveable { mutableStateOf(false) }
    var showModeSheet by rememberSaveable { mutableStateOf(false) }

    // 提交成功后导航：放在 LaunchedEffect 里，避免组合期触发导航
    LaunchedEffect(submit) {
        val current = submit
        if (current is RunSubmitUiState.Started) {
            showModeSheet = false
            viewModel.consumeSubmitResult()
            onOpenRun(current.runId)
        }
    }

    Column(Modifier.fillMaxSize()) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = Spacing.s, vertical = Spacing.s),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            OutlinedTextField(
                value = query,
                onValueChange = viewModel::onQueryChange,
                modifier = Modifier
                    .weight(1f)
                    .padding(start = Spacing.s),
                singleLine = true,
                placeholder = { Text("搜索用例名称或输入") },
                leadingIcon = { Icon(Icons.Outlined.Search, contentDescription = null) },
                trailingIcon = {
                    if (query.isNotEmpty()) {
                        IconButton(onClick = { viewModel.onQueryChange("") }) {
                            Icon(Icons.Outlined.Close, contentDescription = "清空搜索")
                        }
                    }
                },
            )
            IconButton(onClick = { showFilter = true }) {
                Icon(Icons.Outlined.FilterList, contentDescription = "筛选")
            }
        }
        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)

        Column(Modifier.weight(1f)) {
            when (val current = state) {
                CaseListUiState.Loading -> Column {
                    repeat(6) { SkeletonRow() }
                }

                is CaseListUiState.Content -> LazyColumn(Modifier.fillMaxSize()) {
                    item {
                        Text(
                            text = "共 ${current.total} 条",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.padding(
                                start = Spacing.l,
                                top = Spacing.m,
                                bottom = Spacing.xs,
                            ),
                        )
                    }
                    items(current.items, key = { it.id }) { case ->
                        CaseRow(
                            item = case,
                            selected = case.id in selected,
                            onToggleSelect = { viewModel.toggleSelect(case.id) },
                            onClick = { onOpenDetail(case.id) },
                        )
                        HorizontalDivider(
                            color = MaterialTheme.colorScheme.outlineVariant,
                            thickness = 0.5.dp,
                        )
                    }
                }

                is CaseListUiState.Empty -> EmptyState(
                    title = if (current.filters.isActive) "没有匹配的用例" else "还没有用例",
                    description = if (current.filters.isActive) {
                        "试试换个关键词，或清除筛选条件"
                    } else {
                        "请先在 Web 端创建用例，这里会自动同步"
                    },
                    actionLabel = if (current.filters.isActive) "清除筛选" else null,
                    onAction = if (current.filters.isActive) viewModel::clearFilters else null,
                )

                is CaseListUiState.Failed -> EmptyState(
                    title = "加载失败",
                    description = current.message,
                    actionLabel = "重试",
                    onAction = viewModel::retry,
                )
            }
        }

        // 有勾选才出现执行栏：不占常驻空间，也让"选中→执行"的因果关系显性
        if (selected.isNotEmpty() || submit is RunSubmitUiState.Failed) {
            Surface(tonalElevation = 3.dp) {
                Column {
                    if (submit is RunSubmitUiState.Failed) {
                        Text(
                            text = (submit as RunSubmitUiState.Failed).message,
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.error,
                            modifier = Modifier.padding(
                                start = Spacing.l,
                                end = Spacing.l,
                                top = Spacing.s,
                            ),
                        )
                    }
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(Spacing.m),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(Spacing.s),
                    ) {
                        Text(
                            text = "已选 ${selected.size} 条",
                            style = MaterialTheme.typography.bodyMedium,
                            modifier = Modifier.weight(1f),
                        )
                        Button(
                            onClick = {
                                viewModel.loadBalance()
                                showModeSheet = true
                            },
                            enabled = selected.isNotEmpty() &&
                                submit !is RunSubmitUiState.Submitting,
                        ) {
                            Text("执行")
                        }
                    }
                }
            }
        }
    }

    if (showModeSheet) {
        ModeConfirmSheet(
            selectedCount = selected.size,
            balance = balance,
            submitting = submit is RunSubmitUiState.Submitting,
            onDismiss = { showModeSheet = false },
            onConfirm = { mode -> viewModel.submitRun(mode) },
        )
    }

    if (showFilter) {
        val filters = when (val s = state) {
            is CaseListUiState.Content -> s.filters
            is CaseListUiState.Empty -> s.filters
            is CaseListUiState.Failed -> s.filters
            CaseListUiState.Loading -> CaseFilters()
        }
        FilterSheet(
            current = filters,
            onDismiss = { showFilter = false },
            onApply = { category, level ->
                showFilter = false
                viewModel.onFilterChange(category, level)
            },
            onReset = {
                showFilter = false
                viewModel.clearFilters()
            },
        )
    }
}
