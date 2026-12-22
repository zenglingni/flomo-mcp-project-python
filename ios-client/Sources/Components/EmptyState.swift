import SwiftUI

/// 空态 / 失败态的公共容器：一句原因 + 一个可执行动作。
///
/// 为什么不配插画
/// -------------
/// 原型 P1 的标注写明"不配图、不放插画，避免看起来像坏了"。列表页的空白区域
/// 本可以多显示两条用例，插画只会把"该怎么办"挤下去。
struct EmptyState: View {
    let title: String
    let message: String
    /// 按钮文案；为 `nil` 时不渲染按钮
    var actionTitle: String?
    /// 实心（主）还是描边（次）：空列表的"重新加载"要显眼，搜索无结果的"清除搜索"是次要动作
    var isPrimaryAction: Bool = true
    var action: (() -> Void)?

    var body: some View {
        VStack(spacing: Theme.Spacing.tight) {
            Text(title)
                .font(.callout.weight(.semibold))
                .foregroundStyle(Theme.ink)

            Text(message)
                .font(.caption)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .lineSpacing(3)

            if let actionTitle, let action {
                Group {
                    if isPrimaryAction {
                        Button(actionTitle, action: action)
                            .buttonStyle(.borderedProminent)
                            .tint(Theme.inkFill)
                    } else {
                        Button(actionTitle, action: action)
                            .buttonStyle(.bordered)
                            .tint(Theme.inkFill)
                    }
                }
                .controlSize(.large)
                .padding(.top, Theme.Spacing.tight)
            }
        }
        .frame(maxWidth: .infinity)
        .padding(.horizontal, 44)
    }
}

#Preview {
    VStack {
        EmptyState(
            title: "还没有用例",
            message: "用例维护在 Web 端完成。请先在电脑上创建用例，再回到这里刷新。",
            actionTitle: "重新加载",
            action: {}
        )
        EmptyState(
            title: "没有匹配的用例",
            message: "当前关键词「量子计算」没有结果。可以换个关键词，或清除搜索。",
            actionTitle: "清除搜索",
            isPrimaryAction: false,
            action: {}
        )
    }
    .background(Theme.canvas)
}
