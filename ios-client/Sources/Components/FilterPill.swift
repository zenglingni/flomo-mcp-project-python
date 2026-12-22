import SwiftUI

/// 筛选胶囊（原型 P1 搜索框下方那排）。
///
/// 两种形态：
/// - 未选中：描边浅底 + 下拉箭头，点主体打开筛选面板；
/// - 已选中：主色底，点主体可以改选，点 `×` 取消筛选。
///
/// 主体与 `×` 是两个独立命中区：合成一个按钮的话，"改选"和"取消"只能二选一，
/// 而这两种操作在产品语义上是分开的。
///
/// 组件只负责画样子与分发点击，具体改哪个字段由调用方决定——
/// 同一个胶囊在列表页和将来的执行页语义不同，写死会在组件里长出一堆 if。
struct FilterPill: View {
    let title: String
    var isActive: Bool = false
    /// 未选中时显示下拉箭头；纯计数胶囊（如「全部 12 条」）传 `false`
    var showsChevron: Bool = true
    /// 点主体；为 `nil` 时整颗胶囊不可点（纯计数用）
    var onTap: (() -> Void)?
    /// 点 `×`；只在已选中时渲染
    var onClear: (() -> Void)?

    var body: some View {
        HStack(spacing: 6) {
            Button {
                onTap?()
            } label: {
                HStack(spacing: 6) {
                    Text(title)
                        .font(.footnote)
                        .lineLimit(1)
                    if !isActive && showsChevron {
                        Image(systemName: "chevron.down")
                            .font(.caption2.weight(.bold))
                            .opacity(0.45)
                    }
                }
            }
            .buttonStyle(.plain)
            .disabled(onTap == nil)
            // 「类别」本身不说明状态，补一句当前取值与操作，避免用户只能靠颜色判断
            .accessibilityLabel(title)
            .accessibilityValue(isActive ? "已启用" : "未启用")
            .accessibilityHint(onTap == nil ? "" : (isActive ? "打开筛选面板重新选择" : "打开筛选面板"))

            if isActive {
                Button {
                    onClear?()
                } label: {
                    Image(systemName: "xmark")
                        .font(.caption2.weight(.bold))
                }
                .buttonStyle(.plain)
                .accessibilityLabel("清除筛选：\(title)")
            }
        }
        .foregroundStyle(isActive ? Color.white : Color.primary)
        .padding(.horizontal, 12)
        // 不写死高度：Dynamic Type 放大后固定高度会把文字裁掉
        .padding(.vertical, 6)
        .background(Capsule().fill(isActive ? Theme.inkFill : Theme.card))
        .overlay(Capsule().stroke(isActive ? Color.clear : Theme.separator, lineWidth: 1))
    }
}

#Preview {
    HStack(spacing: 8) {
        FilterPill(title: "类别", onTap: {})
        FilterPill(title: "级别 P0", isActive: true, onTap: {}, onClear: {})
        FilterPill(title: "全部 12 条", showsChevron: false)
    }
    .padding()
    .background(Theme.canvas)
}
