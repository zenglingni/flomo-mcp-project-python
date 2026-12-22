import SwiftUI

/// 设计令牌：颜色、间距、圆角只从这里取。
///
/// 为什么集中成枚举
/// ----------------
/// 页面里直接写字面量（`Color(red:...)`、`padding(13)`）在单屏时代没问题，
/// 但一旦要改品牌色或对齐原型，就得全仓搜索替换。这里做一层薄封装即可，
/// 不需要引入设计系统框架。
enum Theme {

    // MARK: - 语义色（与 ui-prototype/ios 的标注一致）

    /// 主色，墨青。选它而不是蓝/绿：不与"通过绿 / 失败红 / 执行中蓝"三个语义色抢注意力
    static let ink = Color(hex: 0x1D4E63)
    /// 主色浅调，用于次要图形与图标
    static let inkLight = Color(hex: 0x22657F)

    /// 通过
    static let pass = Color(hex: 0x1B7A4B)
    /// 未通过
    static let fail = Color(hex: 0xC0392B)
    /// 需要用户注意（停用、余额偏低等）
    static let warn = Color(hex: 0xA86400)
    /// 执行中
    static let running = Color(hex: 0x0A6ED1)

    // MARK: - 表面色（用系统语义色，深色模式自动适配）

    static let canvas = Color(.systemGroupedBackground)
    static let card = Color(.secondarySystemGroupedBackground)
    static let separator = Color(.separator)

    // MARK: - 间距与圆角

    enum Spacing {
        /// 行内元素之间
        static let tight: CGFloat = 6
        /// 常规块间距
        static let base: CGFloat = 12
        /// 区块与页边距
        static let loose: CGFloat = 20
    }

    enum Radius {
        static let card: CGFloat = 12
        static let capsule: CGFloat = 999
    }
}

extension Color {
    /// 从 `0xRRGGBB` 构造，方便直接粘贴设计稿色值。
    init(hex: UInt32) {
        self.init(
            .sRGB,
            red: Double((hex >> 16) & 0xFF) / 255,
            green: Double((hex >> 8) & 0xFF) / 255,
            blue: Double(hex & 0xFF) / 255,
            opacity: 1
        )
    }
}
