package com.zengzini.flomotest.feature.cases

import android.content.Context
import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.zengzini.flomotest.core.ApiClient
import com.zengzini.flomotest.core.ApiError
import com.zengzini.flomotest.core.CaseBriefDto
import com.zengzini.flomotest.core.CasesApi
import com.zengzini.flomotest.core.SettingsStore
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch

/** 列表筛选条件。空字符串表示"不限" */
data class CaseFilters(
    val query: String = "",
    val category: String = "",
    val level: String = "",
) {
    /** 用于区分"还没有用例"和"筛掉了全部"——两者该给完全不同的空态文案 */
    val isActive: Boolean
        get() = query.isNotBlank() || category.isNotBlank() || level.isNotBlank()
}

/**
 * 列表五态。
 *
 * 用 sealed 而不是 `data class + 布尔组合`：状态之间互斥，
 * 编译期就能保证不会出现「既有错误又有列表」这种画不出来的组合。
 */
sealed interface CaseListUiState {
    /** 首次加载 / 切筛选后的加载：展示骨架屏 */
    data object Loading : CaseListUiState

    data class Content(
        val items: List<CaseBriefDto>,
        val total: Int,
        val page: Int,
        val pages: Int,
        val filters: CaseFilters,
    ) : CaseListUiState

    data class Empty(val filters: CaseFilters) : CaseListUiState

    data class Failed(val message: String, val filters: CaseFilters) : CaseListUiState
}

/**
 * 用例列表状态机。
 *
 * 两个关键设计：
 * 1. **搜索防抖**：输入框每敲一个字都发请求会打爆服务端，300ms 内只发最后一次；
 * 2. **请求序号**：网络响应可能乱序到达（先发的后回），用自增序号丢弃过期结果，
 *    否则会出现「搜 ab 却显示 a 的结果」。
 */
class CaseListViewModel(
    private val baseUrlProvider: suspend () -> String,
    private val apiFactory: (String) -> CasesApi = { ApiClient(it) },
    private val debounceMs: Long = 300,
) : ViewModel() {

    private val _state = MutableStateFlow<CaseListUiState>(CaseListUiState.Loading)
    val state: StateFlow<CaseListUiState> = _state.asStateFlow()

    /**
     * 搜索词单独暴露给输入框。
     * 不放进 [CaseListUiState]：加载中状态没有 filters 字段，
     * 若从这里取值，一进 Loading 输入框就会被清空，用户正在敲的字会消失。
     */
    private val _query = MutableStateFlow("")
    val query: StateFlow<String> = _query.asStateFlow()

    private var filters = CaseFilters()
    private var loadJob: Job? = null
    private var seq = 0

    init {
        load(debounce = false)
    }

    fun onQueryChange(query: String) {
        _query.value = query
        filters = filters.copy(query = query)
        load(debounce = true)
    }

    fun onFilterChange(category: String, level: String) {
        filters = filters.copy(category = category, level = level)
        load(debounce = false)
    }

    fun clearFilters() {
        _query.value = ""
        filters = CaseFilters()
        load(debounce = false)
    }

    fun retry() = load(debounce = false)

    private fun load(debounce: Boolean) {
        loadJob?.cancel()
        loadJob = viewModelScope.launch {
            if (debounce) delay(debounceMs)
            fetch(page = 1)
        }
    }

    private suspend fun fetch(page: Int) {
        val current = ++seq
        val snapshot = filters
        _state.value = CaseListUiState.Loading
        try {
            val api = apiFactory(baseUrlProvider())
            val result = api.listCases(
                query = snapshot.query,
                category = snapshot.category,
                level = snapshot.level,
                page = page,
            )
            // 过期响应：已经有更新的请求发出，丢弃
            if (current != seq) return
            _state.value = if (result.items.isEmpty()) {
                CaseListUiState.Empty(snapshot)
            } else {
                CaseListUiState.Content(
                    items = result.items,
                    total = result.total,
                    page = result.page,
                    pages = result.pages,
                    filters = snapshot,
                )
            }
        } catch (e: ApiError) {
            if (current != seq) return
            _state.value = CaseListUiState.Failed(e.userMessage(), snapshot)
        } catch (e: Exception) {
            if (current != seq) return
            _state.value = CaseListUiState.Failed("加载失败：${e.message ?: "未知错误"}", snapshot)
        }
    }

    companion object {
        fun factory(context: Context): ViewModelProvider.Factory = viewModelFactory {
            initializer {
                val store = SettingsStore(context.applicationContext)
                CaseListViewModel(baseUrlProvider = { store.baseUrl.first() })
            }
        }
    }
}
