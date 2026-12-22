package com.zengzini.flomotest

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Description
import androidx.compose.material.icons.outlined.History
import androidx.compose.material.icons.outlined.Settings
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.navigation.NavGraph.Companion.findStartDestination
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import com.zengzini.flomotest.feature.cases.CaseDetailScreen
import com.zengzini.flomotest.feature.cases.CaseListScreen
import com.zengzini.flomotest.feature.result.CaseResultScreen
import com.zengzini.flomotest.feature.runs.RunDetailScreen
import com.zengzini.flomotest.feature.runs.RunListScreen
import com.zengzini.flomotest.feature.settings.SettingsScreen
import com.zengzini.flomotest.ui.theme.FlomoTestTheme

/**
 * 单 Activity + Compose。
 *
 * 三个 Tab 各自保留返回栈（`saveState`/`restoreState`）：从执行记录点进详情、
 * 切去用例页再切回来，应该还停在详情页——这是 Android 用户对底部导航的默认预期。
 */
class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            FlomoTestTheme {
                RootScaffold()
            }
        }
    }
}

private enum class Tab(
    val route: String,
    val label: String,
    val icon: ImageVector,
) {
    Cases("cases", "用例", Icons.Outlined.Description),
    Runs("runs", "执行记录", Icons.Outlined.History),
    Settings("settings", "设置", Icons.Outlined.Settings),
}

@Composable
private fun RootScaffold() {
    val navController = rememberNavController()
    val backStackEntry by navController.currentBackStackEntryAsState()
    val currentRoute = backStackEntry?.destination?.route

    Scaffold(
        bottomBar = {
            NavigationBar {
                Tab.entries.forEach { tab ->
                    NavigationBarItem(
                        selected = currentRoute?.startsWith(tab.route) == true,
                        onClick = {
                            navController.navigate(tab.route) {
                                popUpTo(navController.graph.findStartDestination().id) {
                                    saveState = true
                                }
                                launchSingleTop = true
                                restoreState = true
                            }
                        },
                        icon = { Icon(tab.icon, contentDescription = null) },
                        label = { Text(tab.label) },
                    )
                }
            }
        },
    ) { innerPadding ->
        NavHost(
            navController = navController,
            startDestination = Tab.Cases.route,
            modifier = Modifier.padding(innerPadding),
        ) {
            composable(Tab.Cases.route) {
                CaseListScreen(
                    onOpenDetail = { id -> navController.navigate("cases/detail/$id") },
                    onOpenRun = { id -> navController.navigate("runs/detail/$id") },
                )
            }
            composable("cases/detail/{caseId}") { entry ->
                CaseDetailScreen(
                    caseId = entry.arguments?.getString("caseId").orEmpty(),
                    onBack = { navController.popBackStack() },
                )
            }
            composable("runs/detail/{runId}") { entry ->
                val runId = entry.arguments?.getString("runId")?.toIntOrNull() ?: 0
                RunDetailScreen(
                    runId = runId,
                    onBack = { navController.popBackStack() },
                    onOpenCaseResult = { caseId ->
                        navController.navigate("runs/detail/$runId/case/$caseId")
                    },
                )
            }
            composable("runs/detail/{runId}/case/{caseId}") { entry ->
                val runId = entry.arguments?.getString("runId")?.toIntOrNull() ?: 0
                val caseId = entry.arguments?.getString("caseId").orEmpty()
                val context = LocalContext.current
                CaseResultScreen(
                    runId = runId,
                    caseId = caseId,
                    onBack = { navController.popBackStack() },
                    onShare = { result ->
                        // 走系统分享面板，不申请任何存储权限
                        val text = buildString {
                            appendLine("用例结果：${result.name}（${result.caseId}）")
                            appendLine("状态：${if (result.success) "通过" else "未通过"}")
                            appendLine("耗时：${result.latencyMs ?: 0}ms，步数：${result.steps}")
                            if (result.kindLabels.isNotEmpty()) {
                                appendLine("判定：${result.kindLabels.joinToString("、")}")
                            }
                            appendLine("回答：${result.answer.ifBlank { "（无）" }}")
                            if (result.suggestion.isNotBlank()) {
                                appendLine("建议：${result.suggestion}")
                            }
                        }
                        val intent = android.content.Intent(android.content.Intent.ACTION_SEND).apply {
                            type = "text/plain"
                            putExtra(android.content.Intent.EXTRA_TEXT, text)
                        }
                        context.startActivity(
                            android.content.Intent.createChooser(intent, "分享用例结果"),
                        )
                    },
                )
            }
            composable(Tab.Runs.route) {
                RunListScreen(onOpenRun = { id -> navController.navigate("runs/detail/$id") })
            }
            composable(Tab.Settings.route) { SettingsScreen() }
        }
    }
}

/** T0.1 的占位页：只验证导航与主题可用，不含业务 */
@Composable
private fun PlaceholderScreen(title: String, hint: String) {
    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        Text(
            text = "$title · $hint",
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}
