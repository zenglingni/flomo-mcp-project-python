package com.zengzini.flomotest.ui.theme

import androidx.compose.runtime.Immutable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color

/**
 * 设计令牌：颜色只从这里取，组件里禁止出现 `Color(0xFF...)` 字面量。
 *
 * 与 iOS 客户端 `Theme.swift`、`ui-prototype/ios` 保持同一套品牌色，
 * 三端看起来才是同一个产品。
 */

// ---- 浅色 ----
private val LightPrimary = Color(0xFF1D4E63)
private val LightPrimaryContainer = Color(0xFFD3E7EF)
private val LightOnPrimaryContainer = Color(0xFF0B2A36)
private val LightBackground = Color(0xFFF2F3F5)
private val LightSurface = Color(0xFFFFFFFF)
private val LightOnSurface = Color(0xFF191C1E)
private val LightOnSurfaceVariant = Color(0xFF5A6469)
private val LightOutline = Color(0xFF8A9499)
private val LightOutlineVariant = Color(0xFFDDE1E5)
private val LightSurfaceVariant = Color(0xFFE7EBED)

// ---- 深色 ----
private val DarkPrimary = Color(0xFF8CC3D8)
private val DarkPrimaryContainer = Color(0xFF14455A)
private val DarkOnPrimaryContainer = Color(0xFFD3E7EF)
private val DarkBackground = Color(0xFF101416)
private val DarkSurface = Color(0xFF1A1F22)
private val DarkOnSurface = Color(0xFFE2E6E8)
private val DarkOnSurfaceVariant = Color(0xFFAEB7BB)
private val DarkOutline = Color(0xFF6B7579)
private val DarkOutlineVariant = Color(0xFF2E363B)
private val DarkSurfaceVariant = Color(0xFF262D31)

// ---- 语义色（Material 3 没有 success/warning/info，用扩展色承载） ----
private val LightSuccess = Color(0xFF1B7A4B)
private val DarkSuccess = Color(0xFF4DD08C)
private val LightWarning = Color(0xFFA86400)
private val DarkWarning = Color(0xFFFFC14D)
private val LightInfo = Color(0xFF0A6ED1)
private val DarkInfo = Color(0xFF6FB8FF)

/**
 * 填充色与文字色**分开**。
 *
 * 语义色在深色下会被调亮（为了当文字用），直接拿来当按钮底色就成了"浅蓝底白字"，
 * 对比度反而更差。所以主按钮与异常格另给一对"两种外观都保持深底白字"的填充色。
 */
private val PrimaryFill = Color(0xFF1D4E63)
private val LightErrorFill = Color(0xFFC0392B)
private val DarkErrorFill = Color(0xFFB03A2E)

@Immutable
data class ExtendedColors(
    val success: Color,
    val warning: Color,
    val info: Color,
    val primaryFill: Color,
    val errorFill: Color,
)

internal val LightExtendedColors = ExtendedColors(
    success = LightSuccess,
    warning = LightWarning,
    info = LightInfo,
    primaryFill = PrimaryFill,
    errorFill = LightErrorFill,
)

internal val DarkExtendedColors = ExtendedColors(
    success = DarkSuccess,
    warning = DarkWarning,
    info = DarkInfo,
    primaryFill = PrimaryFill,
    errorFill = DarkErrorFill,
)

/** 主题色板；在 `FlomoTestTheme` 之外读不到，避免组件绕过主题直接取色。 */
internal object Palette {
    val light = androidx.compose.material3.lightColorScheme(
        primary = LightPrimary,
        onPrimary = Color.White,
        primaryContainer = LightPrimaryContainer,
        onPrimaryContainer = LightOnPrimaryContainer,
        secondary = Color(0xFF22657F),
        onSecondary = Color.White,
        background = LightBackground,
        onBackground = LightOnSurface,
        surface = LightSurface,
        onSurface = LightOnSurface,
        surfaceVariant = LightSurfaceVariant,
        onSurfaceVariant = LightOnSurfaceVariant,
        outline = LightOutline,
        outlineVariant = LightOutlineVariant,
        error = LightErrorFill,
        onError = Color.White,
    )

    val dark = androidx.compose.material3.darkColorScheme(
        primary = DarkPrimary,
        onPrimary = Color(0xFF0B2A36),
        primaryContainer = DarkPrimaryContainer,
        onPrimaryContainer = DarkOnPrimaryContainer,
        secondary = Color(0xFFA6D0E0),
        onSecondary = Color(0xFF0B2A36),
        background = DarkBackground,
        onBackground = DarkOnSurface,
        surface = DarkSurface,
        onSurface = DarkOnSurface,
        surfaceVariant = DarkSurfaceVariant,
        onSurfaceVariant = DarkOnSurfaceVariant,
        outline = DarkOutline,
        outlineVariant = DarkOutlineVariant,
        error = Color(0xFFFF8172),
        onError = Color(0xFF3A0905),
    )
}

val LocalExtendedColors = staticCompositionLocalOf { LightExtendedColors }
