package com.zengzini.flomotest.feature.settings

import android.content.Context
import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.zengzini.flomotest.core.ApiClient
import com.zengzini.flomotest.core.ApiError
import com.zengzini.flomotest.core.SettingsStore
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/**
 * 设置页状态。
 *
 * `message` 与 `isError` 分开而不是用可空的「错误」：
 * 成功提示（"已保存"）也需要展示，混在一起会让 UI 判断变得别扭。
 */
data class SettingsUiState(
    val baseUrl: String = SettingsStore.DEFAULT_BASE_URL,
    val checking: Boolean = false,
    val message: String? = null,
    val isError: Boolean = false,
)

class SettingsViewModel(
    private val store: SettingsStore,
    private val apiFactory: (String) -> ApiClient = { ApiClient(it) },
) : ViewModel() {

    private val _state = MutableStateFlow(SettingsUiState())
    val state: StateFlow<SettingsUiState> = _state.asStateFlow()

    init {
        // 地址以本地存储为准；用户编辑过程中改的是 state，保存后才落盘
        viewModelScope.launch {
            store.baseUrl.collect { saved ->
                _state.update { if (it.checking) it else it.copy(baseUrl = saved) }
            }
        }
    }

    fun onBaseUrlChange(value: String) {
        _state.update { it.copy(baseUrl = value, message = null) }
    }

    fun save() {
        val url = _state.value.baseUrl.trim()
        viewModelScope.launch {
            try {
                ApiClient.requireValidBaseUrl(url)
                store.setBaseUrl(url)
                _state.update { it.copy(baseUrl = url, message = "已保存", isError = false) }
            } catch (e: ApiError) {
                _state.update { it.copy(message = e.userMessage(), isError = true) }
            }
        }
    }

    /** 探活：成功展示用例总数，失败展示可操作的错误文案 */
    fun checkConnection() {
        val url = _state.value.baseUrl.trim()
        viewModelScope.launch {
            _state.update { it.copy(checking = true, message = null) }
            var ok = true
            val text = try {
                val health = apiFactory(url).health()
                "连接正常 · 用例 ${health.cases} 条"
            } catch (e: ApiError) {
                ok = false
                e.userMessage()
            } catch (e: Exception) {
                ok = false
                "检测失败：${e.message ?: "未知错误"}"
            }
            _state.update {
                it.copy(checking = false, message = text, isError = !ok)
            }
        }
    }

    companion object {
        fun factory(context: Context): ViewModelProvider.Factory = viewModelFactory {
            initializer {
                SettingsViewModel(SettingsStore(context.applicationContext))
            }
        }
    }
}
