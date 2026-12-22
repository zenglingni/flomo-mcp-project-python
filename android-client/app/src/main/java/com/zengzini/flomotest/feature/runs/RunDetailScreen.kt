package com.zengzini.flomotest.feature.runs

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.clickable
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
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
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.repeatOnLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.zengzini.flomotest.core.CaseResultDto
import com.zengzini.flomotest.core.RunProgressDto
import com.zengzini.flomotest.core.RunSummaryBlockDto
import com.zengzini.flomotest.ui.components.EmptyState
import com.zengzini.flomotest.ui.components.BannerKind
import com.zengzini.flomotest.ui.components.HintBanner
import com.zengzini.flomotest.ui.components.MetricBand
import com.zengzini.flomotest.ui.components.SkeletonRow
import com.zengzini.flomotest.ui.components.StatusBadge
import com.zengzini.flomotest.ui.theme.LocalExtendedColors
import com.zengzini.flomotest.ui.theme.MonoTextStyle
import com.zengzini.flomotest.ui.theme.Spacing

/**
 * 执行进度页。
 *
 * 轮询放在 `repeatOnLifecycle(STARTED)` 里：页面不可见时不再请求。
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun RunDetailScreen(
    runId: Int,
    onBack: () -> Unit,
    onOpenCaseResult: (String) -> Unit = {},
    viewModel: RunDetailViewModel = viewModel(
        factory = RunDetailViewModel.factory(LocalContext.current, runId),
    ),
) {
    var state by remember { mutableStateOf<RunDetailUiState>(RunDetailUiState.Loading) }
    val results by viewModel.results.collectAsStateWithLifecycle()
    val lifecycle = LocalLifecycleOwner.current.lifecycle

    LaunchedEffect(viewModel) {
        lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) {
            viewModel.progressFlow().collect { state = it }
        }
    }

    // 执行结束后拉一次结果概览（指标带用），失败不影响进度展示
    val finished = (state as? RunDetailUiState.Progress)?.progress?.finished == true
    LaunchedEffect(finished) {
        if (finished) viewModel.loadResults()
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("执行 #$runId") },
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
            RunDetailUiState.Loading -> Column(Modifier.padding(padding)) {
                repeat(3) { SkeletonRow() }
            }

            is RunDetailUiState.Failed -> EmptyState(
                title = "加载失败",
                description = current.message,
                modifier = Modifier.padding(padding),
            )

            is RunDetailUiState.Progress -> ProgressContent(
                progress = current.progress,
                summary = results?.summary,
                caseResults = results?.results ?: emptyList(),
                onOpenCaseResult = onOpenCaseResult,
                modifier = Modifier.padding(padding),
            )
        }
    }
}

@Composable
private fun ProgressContent(
    progress: RunProgressDto,
    summary: RunSummaryBlockDto?,
    caseResults: List<CaseResultDto>,
    onOpenCaseResult: (String) -> Unit,
    modifier: Modifier = Modifier,
) {
    val extended = LocalExtendedColors.current
    val ratio = if (progress.total <= 0) 0f else progress.done.toFloat() / progress.total

    Column(
        modifier = modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(Spacing.l),
        verticalArrangement = Arrangement.spacedBy(Spacing.l),
    ) {
        Text(
            text = runStatusLabel(progress.status),
            style = MaterialTheme.typography.headlineSmall,
            color = when (progress.status) {
                "passed" -> extended.success
                "failed", "error" -> MaterialTheme.colorScheme.error
                else -> MaterialTheme.colorScheme.onSurface
            },
        )

        // A6：整批环境异常时给页面级解释。指标带把误导性数字降级，横幅负责说明"为什么不可信"，
        // 两者配套——只降级不解释，用户会以为页面坏了。
        val batchError = summary?.error
        if (batchError != null || progress.status == "error") {
            HintBanner(
                title = "本批执行环境异常",
                message = batchError
                    ?: "执行过程中发生异常，通过率与 P0 失败不具参考性，请检查模型配置与余额后重跑",
                kind = BannerKind.Error,
            )
        }

        Column(
            modifier = Modifier
                .fillMaxWidth()
                .semantics {
                    contentDescription =
                        "已完成 ${progress.done} 条，共 ${progress.total} 条"
                },
            verticalArrangement = Arrangement.spacedBy(Spacing.s),
        ) {
            LinearProgressIndicator(
                progress = { ratio },
                modifier = Modifier.fillMaxWidth(),
            )
            Text(
                text = "已完成 ${progress.done}/${progress.total} · 通过 ${progress.passed} · 失败 ${progress.failed}",
                style = MaterialTheme.typography.bodyMedium,
            )
        }

        progress.runningCaseName?.let { currentCase ->
            Surface(
                color = MaterialTheme.colorScheme.surfaceVariant,
                shape = MaterialTheme.shapes.small,
            ) {
                Text(
                    text = "正在执行：$currentCase",
                    style = MaterialTheme.typography.bodySmall,
                    modifier = Modifier.padding(Spacing.m),
                )
            }
        }

        // 结果概览到了就用它（含整批异常标记），没到则用进度数据先占位
        if (progress.finished) {
            MetricBand(
                summary = summary ?: RunSummaryBlockDto(
                    total = progress.total,
                    passed = progress.passed,
                    failed = progress.failed,
                    p0Failed = progress.p0Failed ?: 0,
                    passRate = progress.passRate,
                    elapsedMs = progress.elapsedMs,
                    mode = progress.mode,
                    finished = true,
                ),
            )
        }

        if (progress.finished) {
            Text(
                text = "执行已结束",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }

        // 逐条结果：失败的排在前面，排查时不用翻过一屏的"通过"
        if (caseResults.isNotEmpty()) {
            Text(
                text = "逐条结果（${caseResults.size}）",
                style = MaterialTheme.typography.titleSmall,
            )
            caseResults.sortedBy { it.success }.forEach { item ->
                CaseResultRow(result = item, onClick = { onOpenCaseResult(item.caseId) })
            }
        }
    }
}

@Composable
private fun CaseResultRow(result: CaseResultDto, onClick: () -> Unit) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clickable(onClick = onClick)
            .semantics {
                contentDescription = buildString {
                    append(result.caseId).append(" ").append(result.name)
                    append("，").append(if (result.success) "通过" else "未通过")
                    append("，").append(result.latencyMs?.let { "${it / 1000.0} 秒" } ?: "未知耗时")
                    if (result.kindLabels.isNotEmpty()) {
                        append("，").append(result.kindLabels.joinToString("、"))
                    }
                }
            }
            .padding(vertical = Spacing.s),
        horizontalArrangement = Arrangement.spacedBy(Spacing.m),
    ) {
        Column(modifier = Modifier.weight(1f)) {
            Text(
                text = result.name,
                style = MaterialTheme.typography.bodyMedium,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            Text(
                text = "${result.caseId} · ${result.severity}",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            if (result.kindLabels.isNotEmpty()) {
                Text(
                    text = result.kindLabels.joinToString("、"),
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.error,
                )
            }
        }
        StatusBadge(status = result.status)
    }
}

@Composable
private fun Metric(label: String, value: String) {
    Column {
        Text(
            text = label,
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Text(text = value, style = MonoTextStyle)
    }
}
