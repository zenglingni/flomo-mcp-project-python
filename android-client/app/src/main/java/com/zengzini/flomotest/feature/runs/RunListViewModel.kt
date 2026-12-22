package com.zengzini.flomotest.feature.runs

import android.content.Context
import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.zengzini.flomotest.core.ApiClient
import com.zengzini.flomotest.core.ApiError
import com.zengzini.flomotest.core.RunSummaryDto
import com.zengzini.flomotest.core.SettingsStore
import com.zengzini.flomotest.core.TestPlatformApi
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.isActive

data class RunListUiState(
    val items: List<RunSummaryDto> = emptyList(),
    val loading: Boolean = true,
    val error: String? = null,
)

/**
 * 执行记录列表。
 *
 * **只在存在未结束记录时轮询**：列表里全是终态还每秒请求一次，
 * 既浪费流量也让「刷新」失去意义。全部终态后流自然结束。
 */
class RunListViewModel(
    private val baseUrlProvider: suspend () -> String,
    private val apiFactory: (String) -> TestPlatformApi = { ApiClient(it) },
    private val pollIntervalMs: Long = 2000,
) : ViewModel() {

    fun listFlow(): Flow<RunListUiState> = flow {
        while (currentCoroutineContext().isActive) {
            val state = try {
                val page = apiFactory(baseUrlProvider()).listRuns(page = 1)
                RunListUiState(items = page.items, loading = false)
            } catch (e: ApiError) {
                RunListUiState(loading = false, error = e.userMessage())
                // 网络错误时不要死循环重试，交给用户手动下拉/重进
            } catch (e: Exception) {
                RunListUiState(loading = false, error = "加载失败：${e.message ?: "未知错误"}")
            }
            emit(state)
            val hasUnfinished = state.items.any { !it.finished }
            if (!hasUnfinished || state.error != null) return@flow
            delay(pollIntervalMs)
        }
    }

    companion object {
        fun factory(context: Context): ViewModelProvider.Factory = viewModelFactory {
            initializer {
                val store = SettingsStore(context.applicationContext)
                RunListViewModel(baseUrlProvider = { store.baseUrl.first() })
            }
        }
    }
}
