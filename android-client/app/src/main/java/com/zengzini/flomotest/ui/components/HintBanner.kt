package com.zengzini.flomotest.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.zengzini.flomotest.ui.theme.LocalExtendedColors
import com.zengzini.flomotest.ui.theme.Radius
import com.zengzini.flomotest.ui.theme.Spacing

/** 横幅级别：决定底色与左侧色条，文案始终用文字表达，不靠颜色单独表意 */
enum class BannerKind { Error, Warning, Info }

/**
 * 页面级提示横幅。
 *
 * 与指标带降级是**配套**关系：整批环境异常时，指标带把误导性数字抹掉，
 * 横幅负责告诉用户"为什么这批结果不可信"。只降级不解释，用户会以为 App 坏了。
 */
@Composable
fun HintBanner(
    title: String,
    message: String,
    kind: BannerKind = BannerKind.Error,
    modifier: Modifier = Modifier,
) {
    val extended = LocalExtendedColors.current
    val accent: Color = when (kind) {
        BannerKind.Error -> extended.errorFill
        BannerKind.Warning -> extended.warning
        BannerKind.Info -> extended.info
    }
    val container: Color = when (kind) {
        BannerKind.Error -> MaterialTheme.colorScheme.errorContainer
        BannerKind.Warning -> MaterialTheme.colorScheme.tertiaryContainer
        BannerKind.Info -> MaterialTheme.colorScheme.primaryContainer
    }

    Surface(
        modifier = modifier
            .fillMaxWidth()
            // 朗读时合成一句：标题 + 正文，而不是被逐段滑过
            .semantics { contentDescription = "$title。$message" },
        color = container,
        shape = RoundedCornerShape(Radius.card),
    ) {
        Row(
            modifier = Modifier.padding(Spacing.m),
            horizontalArrangement = Arrangement.spacedBy(Spacing.m),
        ) {
            // 左侧色条：与文字并行的第二通道。固定宽度高度——用占比写法的空 Surface 高度会塌成 0
            Box(
                modifier = Modifier
                    .width(4.dp)
                    .height(40.dp)
                    .background(accent, RoundedCornerShape(Radius.chip)),
            )
            Column(verticalArrangement = Arrangement.spacedBy(Spacing.xs)) {
                Text(
                    text = title,
                    style = MaterialTheme.typography.titleSmall,
                    color = MaterialTheme.colorScheme.onSurface,
                )
                if (message.isNotBlank()) {
                    Text(
                        text = message,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        }
    }
}
