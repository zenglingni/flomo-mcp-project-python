package com.zengzini.flomotest.feature.runs

import android.content.Context
import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.zengzini.flomotest.core.ApiClient
import com.zengzini.flomotest.core.ApiError
import com.zengzini.flomotest.core.RunProgressDto
import com.zengzini.flomotest.core.RunResultsDto
import com.zengzini.flomotest.core.SettingsStore
import com.zengzini.flomotest.core.TestPlatformApi
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.isActive
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.launch

sealed interface RunDetailUiState {
    data object Loading : RunDetailUiState
    data class Progress(val progress: RunProgressDto) : RunDetailUiState
    data class Failed(val message: String) : RunDetailUiState
}

/**
 * 执行进度。
 *
 * 用**冷流**而不是在 ViewModel 里 `launch` 一个死循环：
 * 页面用 `repeatOnLifecycle(STARTED)` 收集，退到后台自动停止请求；
 * 若把轮询放在 viewModelScope，用户切走后还会每秒打一次服务端。
 */
class RunDetailViewModel(
    private val runId: Int,
    private val baseUrlProvider: suspend () -> String,
    private val apiFactory: (String) -> TestPlatformApi = { ApiClient(it) },
    private val intervalMs: Long = 1500,
) : ViewModel() {

    private val _results = MutableStateFlow<RunResultsDto?>(null)

    /** 结果概览；执行结束后加载一次即可，不参与轮询 */
    val results: StateFlow<RunResultsDto?> = _results.asStateFlow()

    fun loadResults() {
        viewModelScope.launch {
            try {
                _results.value = apiFactory(baseUrlProvider()).getRunResults(runId)
            } catch (_: Exception) {
                // 结果拉取失败不覆盖进度页：进度信息本身仍然有效
            }
        }
    }

    fun progressFlow(): Flow<RunDetailUiState> = flow {
        while (currentCoroutineContext().isActive) {
            val state = try {
                RunDetailUiState.Progress(apiFactory(baseUrlProvider()).getRunProgress(runId))
            } catch (e: ApiError) {
                emit(RunDetailUiState.Failed(e.userMessage()))
                return@flow
            } catch (e: Exception) {
                emit(RunDetailUiState.Failed("加载失败：${e.message ?: "未知错误"}"))
                return@flow
            }
            emit(state)
            if ((state as RunDetailUiState.Progress).progress.finished) return@flow
            delay(intervalMs)
        }
    }

    companion object {
        fun factory(context: Context, runId: Int): ViewModelProvider.Factory =
            viewModelFactory {
                initializer {
                    val store = SettingsStore(context.applicationContext)
                    RunDetailViewModel(runId, baseUrlProvider = { store.baseUrl.first() })
                }
            }
    }
}

/** 状态中文标签：界面不暴露 `passed`/`failed` 这类内部代号 */
fun runStatusLabel(status: String): String = when (status) {
    "passed" -> "全部通过"
    "failed" -> "存在失败"
    "running" -> "执行中"
    "queued" -> "排队中"
    "error" -> "执行异常"
    "stopped" -> "已停止"
    else -> status
}
