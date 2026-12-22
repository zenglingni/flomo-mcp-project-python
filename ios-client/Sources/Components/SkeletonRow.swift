import SwiftUI

/// 骨架行：尺寸与真实行完全一致（72pt 双行），数据到达后列表不跳动。
///
/// 为什么不用全屏转圈遮罩
/// --------------------
/// 转圈会把整页遮住，用户失去"这里会有多少条"的空间预期，加载完成时布局再整体塌一下。
/// 骨架屏先把位置占住，观感是"内容正在填进来"，而不是"页面卡住了"。
struct SkeletonRow: View {
    /// 系统开启"减弱动态效果"时不做呼吸闪烁：持续闪烁对前庭敏感用户是负担
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var dimmed = false

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Circle()
                .fill(Theme.canvas)
                .frame(width: 8, height: 8)
                .padding(.top, 6)

            VStack(alignment: .leading, spacing: 8) {
                bar(width: 150, height: 13)
                bar(width: 200, height: 10)
            }

            Spacer(minLength: 0)
        }
        .padding(.vertical, 11)
        .padding(.horizontal, 14)
        .frame(minHeight: 72)
        .opacity(dimmed ? 1 : 0.55)
        .animation(
            reduceMotion ? nil : .easeInOut(duration: 0.9).repeatForever(autoreverses: true),
            value: dimmed
        )
        .onAppear { dimmed = true }
        // 骨架是装饰，不该被 VoiceOver 逐个读出"空白占位"
        .accessibilityHidden(true)
    }

    private func bar(width: CGFloat, height: CGFloat) -> some View {
        RoundedRectangle(cornerRadius: 6)
            .fill(Theme.canvas)
            .frame(width: width, height: height)
    }
}

#Preview {
    List {
        ForEach(0..<5, id: \.self) { _ in SkeletonRow() }
    }
    .listStyle(.plain)
}
