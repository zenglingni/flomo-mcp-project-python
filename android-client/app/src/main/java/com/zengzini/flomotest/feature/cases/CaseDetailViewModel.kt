package com.zengzini.flomotest.feature.cases

import android.content.Context
import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.zengzini.flomotest.core.ApiClient
import com.zengzini.flomotest.core.ApiError
import com.zengzini.flomotest.core.CaseDetailDto
import com.zengzini.flomotest.core.CasesApi
import com.zengzini.flomotest.core.SettingsStore
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch

/** 详情页三态：详情是只读单条数据，不需要 Empty */
sealed interface CaseDetailUiState {
    data object Loading : CaseDetailUiState
    data class Content(val case: CaseDetailDto) : CaseDetailUiState
    data class Failed(val message: String) : CaseDetailUiState
}

/**
 * 用例详情状态机。
 *
 * 用例可能已被删除（Web 端删了、本地列表是旧的），
 * 这种情况服务端返回 404 + `case_not_found`，文案直接告诉用户"返回列表刷新"，
 * 而不是笼统的"加载失败"。
 */
class CaseDetailViewModel(
    private val caseId: String,
    private val baseUrlProvider: suspend () -> String,
    private val apiFactory: (String) -> CasesApi = { ApiClient(it) },
) : ViewModel() {

    private val _state = MutableStateFlow<CaseDetailUiState>(CaseDetailUiState.Loading)
    val state: StateFlow<CaseDetailUiState> = _state.asStateFlow()

    init {
        load()
    }

    fun retry() = load()

    private fun load() {
        viewModelScope.launch {
            _state.value = CaseDetailUiState.Loading
            try {
                val api = apiFactory(baseUrlProvider())
                _state.value = CaseDetailUiState.Content(api.getCase(caseId))
            } catch (e: ApiError) {
                _state.value = CaseDetailUiState.Failed(e.userMessage())
            } catch (e: Exception) {
                _state.value = CaseDetailUiState.Failed("加载失败：${e.message ?: "未知错误"}")
            }
        }
    }

    companion object {
        fun factory(context: Context, caseId: String): ViewModelProvider.Factory =
            viewModelFactory {
                initializer {
                    val store = SettingsStore(context.applicationContext)
                    CaseDetailViewModel(caseId, baseUrlProvider = { store.baseUrl.first() })
                }
            }
    }
}
