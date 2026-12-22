package com.zengzini.flomotest.ui.components

import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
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
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.zengzini.flomotest.ui.theme.Radius
import com.zengzini.flomotest.ui.theme.Spacing

/**
 * 骨架屏占位行。
 *
 * 用呼吸动画而不是转圈：用户看到的是"内容正在出现"的形状，
 * 首屏感知更快。系统开启「移除动画」时 Compose 的 infiniteTransition 仍会跑，
 * 所以透明度下限留了 0.35，读屏与静态截图都能看出这是占位。
 */
@Composable
fun SkeletonRow(modifier: Modifier = Modifier) {
    val transition = rememberInfiniteTransition(label = "skeleton")
    val alpha by transition.animateFloat(
        initialValue = 0.35f,
        targetValue = 0.75f,
        animationSpec = infiniteRepeatable(tween(1200), RepeatMode.Reverse),
        label = "alpha",
    )
    val color = MaterialTheme.colorScheme.surfaceVariant.copy(alpha = alpha)

    Row(
        modifier = modifier
            .fillMaxWidth()
            .padding(horizontal = Spacing.l, vertical = Spacing.m),
        horizontalArrangement = Arrangement.spacedBy(Spacing.m),
    ) {
        Column(
            modifier = Modifier.weight(1f),
            verticalArrangement = Arrangement.spacedBy(Spacing.s),
        ) {
            Box(
                Modifier
                    .fillMaxWidth(0.62f)
                    .height(14.dp)
                    .background(color, RoundedCornerShape(Radius.chip)),
            )
            Box(
                Modifier
                    .fillMaxWidth(0.42f)
                    .height(11.dp)
                    .background(color, RoundedCornerShape(Radius.chip)),
            )
        }
        Box(
            Modifier
                .width(56.dp)
                .height(11.dp)
                .background(color, RoundedCornerShape(Radius.chip)),
        )
    }
}
