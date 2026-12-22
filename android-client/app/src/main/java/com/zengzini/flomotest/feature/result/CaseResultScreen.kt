package com.zengzini.flomotest.feature.result

import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.KeyboardArrowUp
import androidx.compose.material.icons.filled.Share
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
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.zengzini.flomotest.core.CaseResultDto
import com.zengzini.flomotest.ui.components.DiffSection
import com.zengzini.flomotest.ui.components.EmptyState
import com.zengzini.flomotest.ui.components.SkeletonRow
import com.zengzini.flomotest.ui.components.StatusBadge
import com.zengzini.flomotest.ui.theme.MonoTextStyle
import com.zengzini.flomotest.ui.theme.Spacing

/**
 * P5 用例结果详情。
 *
 * 信息顺序按排查动作排：先看"挂没挂、挂在哪"（徽标 + 差异），
 * 再看"模型说了什么"（回答），最后才翻原始日志——所以日志默认折叠。
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun CaseResultScreen(
    runId: Int,
    caseId: String,
    onBack: () -> Unit,
    onShare: (CaseResultDto) -> Unit = {},
    viewModel: CaseResultViewModel = viewModel(
        factory = CaseResultViewModel.factory(LocalContext.current, runId, caseId),
    ),
) {
    val state by viewModel.state.collectAsStateWithLifecycle()
    val content = (state as? CaseResultUiState.Content)?.result

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(content?.name ?: "用例结果") },
                navigationIcon = {
                    IconButton(onClick = onBack) {
                        Icon(
                            Icons.AutoMirrored.Filled.ArrowBack,
                            contentDescription = "返回",
                        )
                    }
                },
                actions = {
                    if (content != null) {
                        IconButton(onClick = { onShare(content) }) {
                            Icon(Icons.Filled.Share, contentDescription = "分享结果")
                        }
                    }
                },
            )
        },
    ) { padding ->
        when (val current = state) {
            CaseResultUiState.Loading -> Column(Modifier.padding(padding)) {
                repeat(4) { SkeletonRow() }
            }

            is CaseResultUiState.Failed -> EmptyState(
                title = "加载失败",
                description = current.message,
                modifier = Modifier.padding(padding),
                actionLabel = "重试",
                onAction = viewModel::retry,
            )

            is CaseResultUiState.Content -> ResultBody(
                result = current.result,
                modifier = Modifier.padding(padding),
            )
        }
    }
}

@Composable
private fun ResultBody(result: CaseResultDto, modifier: Modifier = Modifier) {
    var showLog by rememberSaveable { mutableStateOf(false) }

    Column(
        modifier = modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(Spacing.l),
        verticalArrangement = Arrangement.spacedBy(Spacing.l),
    ) {
        // 头：徽标 + 级别 + 编号 + 耗时 + 步数
        Row(horizontalArrangement = Arrangement.spacedBy(Spacing.s)) {
            StatusBadge(status = result.status)
            Surface(
                color = MaterialTheme.colorScheme.surfaceVariant,
                shape = MaterialTheme.shapes.small,
            ) {
                Text(
                    text = result.severity,
                    style = MaterialTheme.typography.labelSmall,
                    modifier = Modifier.padding(horizontal = Spacing.s, vertical = Spacing.xs),
                )
            }
        }
        Text(
            text = result.name,
            style = MaterialTheme.typography.headlineSmall,
            modifier = Modifier.semantics { heading() },
        )
        Text(
            text = "${result.caseId} · 耗时 ${result.latencyMs?.let { "${it}ms" } ?: "—"} · ${result.steps} 步",
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )

        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)

        DiffSection(result = result)

        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)

        Section(title = "最终回答") {
            Text(
                text = result.answer.ifBlank { "没有产出最终回答" },
                style = MaterialTheme.typography.bodyMedium,
                color = if (result.answer.isBlank()) {
                    MaterialTheme.colorScheme.onSurfaceVariant
                } else {
                    MaterialTheme.colorScheme.onSurface
                },
            )
        }

        if (result.suggestion.isNotBlank()) {
            Section(title = "可能原因与下一步") {
                Text(text = result.suggestion, style = MaterialTheme.typography.bodyMedium)
            }
        }

        Section(title = "原始日志") {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .clickable { showLog = !showLog }
                    .padding(vertical = Spacing.s),
            ) {
                Text(
                    text = if (showLog) "收起日志" else "展开日志（${result.stdout.length} 字符）",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.primary,
                    modifier = Modifier.weight(1f),
                )
                Icon(
                    imageVector = if (showLog) {
                        Icons.Filled.KeyboardArrowUp
                    } else {
                        Icons.Filled.KeyboardArrowDown
                    },
                    contentDescription = if (showLog) "收起" else "展开",
                )
            }
            if (showLog) {
                Surface(
                    color = MaterialTheme.colorScheme.surfaceVariant,
                    shape = MaterialTheme.shapes.small,
                ) {
                    // 横向可滚 + 纵向限高：日志里有长行，不限高会把页面顶到几千 dp
                    Column(
                        modifier = Modifier
                            .heightIn(max = 260.dp)
                            .verticalScroll(rememberScrollState())
                            .horizontalScroll(rememberScrollState())
                            .padding(Spacing.m),
                    ) {
                        Text(
                            text = result.stdout.ifBlank { "（无日志）" },
                            style = MonoTextStyle,
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun Section(title: String, content: @Composable () -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(Spacing.s)) {
        Text(
            text = title,
            style = MaterialTheme.typography.titleSmall,
            modifier = Modifier.semantics { heading() },
        )
        content()
    }
}
