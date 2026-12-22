package com.zengzini.flomotest.core

import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map

private val Context.settingsDataStore: DataStore<Preferences> by preferencesDataStore(name = "settings")

/**
 * 本地设置。目前只有一项：服务地址。
 *
 * 用 DataStore 而不是 SharedPreferences：读写都是挂起函数，不会在主线程做磁盘 IO；
 * 写入是原子的，不会出现半个地址。
 */
class SettingsStore(private val context: Context) {

    private val keyBaseUrl = stringPreferencesKey("server_base_url")

    val baseUrl: Flow<String> = context.settingsDataStore.data
        .map { it[keyBaseUrl] ?: DEFAULT_BASE_URL }

    suspend fun setBaseUrl(url: String) {
        context.settingsDataStore.edit { it[keyBaseUrl] = url.trim().trimEnd('/') }
    }

    companion object {
        /**
         * 10.0.2.2 是 Android 模拟器访问宿主机回环地址的固定别名。
         * 填 127.0.0.1 会连模拟器自己——这是新人最常踩的一个坑。
         */
        const val DEFAULT_BASE_URL = "http://10.0.2.2:8090"
    }
}
