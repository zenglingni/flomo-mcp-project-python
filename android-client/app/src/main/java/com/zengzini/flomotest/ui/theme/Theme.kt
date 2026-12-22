package com.zengzini.flomotest.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.unit.dp

/**
 * 应用主题。
 *
 * 刻意**不启用** Material You 动态取色：那会让品牌色随用户壁纸变化，
 * 三端（Web/iOS/Android）就不再是同一个产品。深色模式仍完整支持。
 */
@Composable
fun FlomoTestTheme(
    darkTheme: Boolean = isSystemInDarkTheme(),
    content: @Composable () -> Unit,
) {
    val colorScheme = if (darkTheme) Palette.dark else Palette.light
    val extended = if (darkTheme) DarkExtendedColors else LightExtendedColors

    CompositionLocalProvider(LocalExtendedColors provides extended) {
        MaterialTheme(
            colorScheme = colorScheme,
            typography = AppTypography,
            content = content,
        )
    }
}

/** 间距令牌：8dp 栅格，与 UI 设计文档 §2.3 对应 */
object Spacing {
    val xs = 4.dp
    val s = 8.dp
    val m = 12.dp
    val l = 16.dp
    val xl = 24.dp
}

/** 圆角令牌 */
object Radius {
    val card = 12.dp
    val chip = 8.dp
}
