package com.zengzini.flomotest.ui.components

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.background
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.zengzini.flomotest.core.CaseBriefDto
import com.zengzini.flomotest.ui.theme.MonoTextStyle
import com.zengzini.flomotest.ui.theme.Spacing

/**
 * 用例行。
 *
 * 几条刻意的取舍：
 * - **不画 chevron**：加了会挤掉右侧日期，且行本身可点已足够暗示；
 * - **停用用例整行降透明度**，而不是加一个"已停用"标签：标签会占掉一行宽度，
 *   而透明度是"次要信息"的通用表达；
 * - 无障碍标签一次说完"名称 + 分类 + 级别 + 工具数 + 是否停用"，
 *   避免 TalkBack 逐段朗读拼不成一句完整的话。
 */
@Composable
fun CaseRow(
    item: CaseBriefDto,
    selected: Boolean = false,
    onToggleSelect: () -> Unit = {},
    onClick: () -> Unit = {},
    modifier: Modifier = Modifier,
) {
    val statusColor: Color = if (item.enabled) {
        MaterialTheme.colorScheme.primary
    } else {
        MaterialTheme.colorScheme.outline
    }
    val summary = buildString {
        append(item.name)
        append("，分类 ").append(item.category)
        append("，级别 ").append(item.severity)
        append("，期望工具 ").append(item.expectedTools.size).append(" 个")
        if (!item.enabled) append("，已停用")
    }

    Row(
        modifier = modifier
            .fillMaxWidth()
            .clickable(onClick = onClick)
            .alpha(if (item.enabled) 1f else 0.55f)
            .semantics { contentDescription = summary }
            .padding(horizontal = Spacing.l, vertical = Spacing.m),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        // 勾选框独立于整行点击：点框是"选中执行"，点行是"看详情"，两个意图不该抢同一个手势
        androidx.compose.material3.Checkbox(
            checked = selected,
            onCheckedChange = { onToggleSelect() },
            modifier = Modifier.semantics { contentDescription = "选择 ${item.name}" },
        )
        // 左侧状态点：颜色 + 位置两条通道，不单靠颜色
        androidx.compose.foundation.layout.Box(
            Modifier
                .size(8.dp)
                .background(statusColor, CircleShape),
        )
        Column(
            modifier = Modifier
                .weight(1f)
                .padding(start = Spacing.m),
        ) {
            Text(
                text = item.name,
                style = MaterialTheme.typography.titleSmall,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            Text(
                text = "${item.category} · ${item.severity} · ${item.expectedTools.size} 个工具",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
        Text(
            text = item.updatedAt.take(10),
            style = MonoTextStyle,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}
