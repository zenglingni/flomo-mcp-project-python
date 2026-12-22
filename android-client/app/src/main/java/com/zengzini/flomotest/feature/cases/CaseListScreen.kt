package com.zengzini.flomotest.feature.cases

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
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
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
 * - Content → 分组头部 + 行列表
 * - Empty（无筛选）→ "还没有用例"，不给按钮（点了也没用）
 * - Empty（有筛选）→ "没有匹配"，给"清除筛选"
 * - Failed → 错误文案 + 重试
 */
@Composable
fun CaseListScreen(
    onOpenDetail: (String) -> Unit = {},
    viewModel: CaseListViewModel = viewModel(
        factory = CaseListViewModel.factory(LocalContext.current),
    ),
) {
    val state by viewModel.state.collectAsStateWithLifecycle()
    val query by viewModel.query.collectAsStateWithLifecycle()
    var showFilter by rememberSaveable { mutableStateOf(false) }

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
                    CaseRow(item = case, onClick = { onOpenDetail(case.id) })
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
