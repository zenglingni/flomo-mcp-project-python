import SwiftUI

/// 状态徽标（通过 / 未通过 / 异常 / 缺失…）。
///
/// 抽成组件：同一个语义在批次概览、逐条结果、结果详情里都要出现，
/// 三处各写一份配色，改一次就会漏一处，最后同一个"未通过"出现两种红。
struct StatusBadge: View {
    let text: String
    let color: Color

    var body: some View {
        Text(text)
            .font(.caption.weight(.semibold))
            .foregroundStyle(color)
            .padding(.horizontal, 8)
            .padding(.vertical, 3)
            .background(color.opacity(0.12), in: Capsule())
    }
}

#Preview {
    HStack {
        StatusBadge(text: "通过", color: Theme.pass)
        StatusBadge(text: "未通过", color: Theme.fail)
        StatusBadge(text: "多余（只读，不阻断）", color: Theme.warn)
    }
    .padding()
}
