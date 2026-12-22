package com.zengzini.flomotest.feature.result

import android.content.Context
import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.zengzini.flomotest.core.ApiClient
import com.zengzini.flomotest.core.ApiError
import com.zengzini.flomotest.core.CaseResultDto
import com.zengzini.flomotest.core.SettingsStore
import com.zengzini.flomotest.core.TestPlatformApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch

sealed interface CaseResultUiState {
    data object Loading : CaseResultUiState
    data class Content(val result: CaseResultDto) : CaseResultUiState
    data class Failed(val message: String) : CaseResultUiState
}

/**
 * 单条用例结果。
 *
 * 数据来源选择「按 runId 重拉整批再按 caseId 取一条」，而不是把结果对象沿导航传过来：
 * 传对象需要序列化大字段（stdout 可达几千字），且返回后无法刷新；
 * 重拉一次的开销可接受，还顺带拿到了最新数据。
 */
class CaseResultViewModel(
    private val runId: Int,
    private val caseId: String,
    private val baseUrlProvider: suspend () -> String,
    private val apiFactory: (String) -> TestPlatformApi = { ApiClient(it) },
) : ViewModel() {

    private val _state = MutableStateFlow<CaseResultUiState>(CaseResultUiState.Loading)
    val state: StateFlow<CaseResultUiState> = _state.asStateFlow()

    init {
        load()
    }

    fun retry() = load()

    private fun load() {
        viewModelScope.launch {
            _state.value = CaseResultUiState.Loading
            try {
                val results = apiFactory(baseUrlProvider()).getRunResults(runId)
                val match = results.results.firstOrNull { it.caseId == caseId }
                _state.value = if (match != null) {
                    CaseResultUiState.Content(match)
                } else {
                    CaseResultUiState.Failed("该用例不在本次执行中：可能已被移除或未参与执行")
                }
            } catch (e: ApiError) {
                _state.value = CaseResultUiState.Failed(e.userMessage())
            } catch (e: Exception) {
                _state.value = CaseResultUiState.Failed("加载失败：${e.message ?: "未知错误"}")
            }
        }
    }

    companion object {
        fun factory(context: Context, runId: Int, caseId: String): ViewModelProvider.Factory =
            viewModelFactory {
                initializer {
                    val store = SettingsStore(context.applicationContext)
                    CaseResultViewModel(
                        runId = runId,
                        caseId = caseId,
                        baseUrlProvider = { store.baseUrl.first() },
                    )
                }
            }
    }
}
