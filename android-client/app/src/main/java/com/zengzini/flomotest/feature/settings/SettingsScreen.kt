package com.zengzini.flomotest.feature.settings

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.zengzini.flomotest.ui.theme.LocalExtendedColors
import com.zengzini.flomotest.ui.theme.Spacing

/**
 * 设置页：服务地址 + 连通性检测。
 *
 * 设计上的一个取舍：地址输入框下方直接给出「模拟器用 10.0.2.2」的提示，
 * 而不是藏在文档里——这是最高频的失败原因，值得常驻。
 */
@Composable
fun SettingsScreen(
    viewModel: SettingsViewModel = viewModel(
        factory = SettingsViewModel.factory(LocalContext.current),
    ),
) {
    val state by viewModel.state.collectAsStateWithLifecycle()
    val extended = LocalExtendedColors.current

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(Spacing.l),
        verticalArrangement = Arrangement.spacedBy(Spacing.m),
    ) {
        Text(
            text = "服务地址",
            style = MaterialTheme.typography.titleMedium,
            modifier = Modifier.semantics { heading() },
        )

        OutlinedTextField(
            value = state.baseUrl,
            onValueChange = viewModel::onBaseUrlChange,
            modifier = Modifier.fillMaxWidth(),
            singleLine = true,
            label = { Text("Base URL") },
            placeholder = { Text("http://10.0.2.2:8090") },
            isError = state.isError,
        )

        Text(
            text = "模拟器访问本机请用 10.0.2.2；真机请填 Mac 的局域网 IP（如 192.168.1.x）。",
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )

        Row(horizontalArrangement = Arrangement.spacedBy(Spacing.s)) {
            Button(onClick = viewModel::save, enabled = !state.checking) {
                Text("保存")
            }
            OutlinedButton(onClick = viewModel::checkConnection, enabled = !state.checking) {
                if (state.checking) {
                    CircularProgressIndicator(
                        modifier = Modifier.height(16.dp).padding(end = Spacing.s),
                        strokeWidth = 2.dp,
                    )
                    Text("检测中")
                } else {
                    Text("检测连接")
                }
            }
        }

        state.message?.let { text ->
            Text(
                text = text,
                style = MaterialTheme.typography.bodyMedium,
                color = if (state.isError) {
                    MaterialTheme.colorScheme.error
                } else {
                    extended.success
                },
            )
        }

        Spacer(Modifier.height(Spacing.xl))
    }
}
