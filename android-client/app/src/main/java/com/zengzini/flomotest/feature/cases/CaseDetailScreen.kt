package com.zengzini.flomotest.feature.cases

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.zengzini.flomotest.core.CaseDetailDto
import com.zengzini.flomotest.ui.components.EmptyState
import com.zengzini.flomotest.ui.components.SkeletonRow
import com.zengzini.flomotest.ui.theme.MonoTextStyle
import com.zengzini.flomotest.ui.theme.Spacing

/**
 * 用例详情（只读）。
 *
 * 内容顺序按「判断这条用例对不对」的实际阅读顺序排：
 * 先看名称与级别 → 再看期望工具（判定依据） → 最后看输入与期望输出。
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun CaseDetailScreen(
    caseId: String,
    onBack: () -> Unit,
    viewModel: CaseDetailViewModel = viewModel(
        factory = CaseDetailViewModel.factory(LocalContext.current, caseId),
    ),
) {
    val state by viewModel.state.collectAsStateWithLifecycle()

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("用例详情") },
                navigationIcon = {
                    IconButton(onClick = onBack) {
                        Icon(
                            Icons.AutoMirrored.Filled.ArrowBack,
                            contentDescription = "返回",
                        )
                    }
                },
            )
        },
    ) { padding ->
        when (val current = state) {
            CaseDetailUiState.Loading -> Column(Modifier.padding(padding)) {
                repeat(4) { SkeletonRow() }
            }

            is CaseDetailUiState.Failed -> EmptyState(
                title = "加载失败",
                description = current.message,
                modifier = Modifier.padding(padding),
                actionLabel = "重试",
                onAction = viewModel::retry,
            )

            is CaseDetailUiState.Content -> DetailContent(
                detail = current.case,
                modifier = Modifier.padding(padding),
            )
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun DetailContent(detail: CaseDetailDto, modifier: Modifier = Modifier) {
    Column(
        modifier = modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(Spacing.l),
        verticalArrangement = Arrangement.spacedBy(Spacing.l),
    ) {
        Text(
            text = detail.name,
            style = MaterialTheme.typography.headlineSmall,
            modifier = Modifier.semantics { heading() },
        )
        Text(
            text = "${detail.category} · ${detail.severity} · 更新于 ${detail.updatedAt.take(10)}",
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        if (!detail.enabled) {
            Text(
                text = "该用例已停用，执行时会跳过",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.error,
            )
        }

        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)

        Section("期望工具（${detail.expectedTools.size}）") {
            if (detail.expectedTools.isEmpty()) {
                Text(
                    text = "空期望：不允许任何工具调用",
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            } else {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(Spacing.s)) {
                    detail.expectedTools.forEach { tool ->
                        Surface(
                            color = MaterialTheme.colorScheme.primaryContainer,
                            shape = MaterialTheme.shapes.small,
                        ) {
                            Text(
                                text = tool,
                                style = MonoTextStyle,
                                color = MaterialTheme.colorScheme.onPrimaryContainer,
                                modifier = Modifier.padding(
                                    horizontal = Spacing.s,
                                    vertical = Spacing.xs,
                                ),
                            )
                        }
                    }
                }
            }
        }

        Section("输入指令") {
            Text(text = detail.input, style = MaterialTheme.typography.bodyMedium)
        }

        Section("期望结果") {
            Text(text = detail.expectedOutput, style = MaterialTheme.typography.bodyMedium)
        }

        Section("最大步数") {
            Text(text = "${detail.maxSteps}", style = MonoTextStyle)
        }
    }
}

@Composable
private fun Section(title: String, content: @Composable () -> Unit) {
    Column(
        modifier = Modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(Spacing.s),
    ) {
        Text(
            text = title,
            style = MaterialTheme.typography.titleSmall,
            modifier = Modifier.semantics { heading() },
        )
        content()
    }
}
