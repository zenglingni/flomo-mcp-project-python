import SwiftUI
import UIKit

/// 设计令牌：颜色、间距、圆角只从这里取。
///
/// 为什么集中成枚举
/// ----------------
/// 页面里直接写字面量（`Color(red:...)`、`padding(13)`）在单屏时代没问题，
/// 但一旦要改品牌色或对齐原型，就得全仓搜索替换。这里做一层薄封装即可，
/// 不需要引入设计系统框架。
///
/// 深色模式（T4.1）
/// --------------
/// 语义色全部改成**动态色**：同一个 `ink` 在浅色下是深墨青，在深色下是浅墨青。
/// 这不是审美问题——深色底上沿用浅色模式的高饱和深色，文字对比度会掉到读不清，
/// 所以深色变体统一往"更浅、更亮"的方向调。
enum Theme {

    // MARK: - 语义色（与 ui-prototype/ios 的标注一致）

    /// 主色，墨青。选它而不是蓝/绿：不与"通过绿 / 失败红 / 执行中蓝"三个语义色抢注意力
    static let ink = Color.dynamic(light: 0x1D4E63, dark: 0x8CC3D8)
    /// 主色浅调，用于次要图形与图标
    static let inkLight = Color.dynamic(light: 0x22657F, dark: 0xA6D0E0)

    /// 通过
    static let pass = Color.dynamic(light: 0x1B7A4B, dark: 0x4DD08C)
    /// 未通过
    static let fail = Color.dynamic(light: 0xC0392B, dark: 0xFF8172)
    /// 需要用户注意（停用、余额偏低等）
    static let warn = Color.dynamic(light: 0xA86400, dark: 0xFFC14D)
    /// 执行中
    static let running = Color.dynamic(light: 0x0A6ED1, dark: 0x6FB8FF)

    // MARK: - 表面色（用系统语义色，深色模式自动适配）

    /// 填充用的主色：**不随外观变亮**。
    ///
    /// 语义色（``ink``）在深色下被调亮是为了当文字用；直接拿它当按钮底色，
    /// 白字压在浅蓝上对比度反而更差。所以填充单独给一对：
    /// 两种外观下都保持深底 + 白字，这也是 iOS 主按钮的常规做法。
    static let inkFill = Color.dynamic(light: 0x1D4E63, dark: 0x1D4E63)
    /// 异常格填充（指标带的 P0 失败格）：同样保持深底白字
    static let failFill = Color.dynamic(light: 0xC0392B, dark: 0xB03A2E)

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

    /// 动态色：浅色 / 深色各给一个 `0xRRGGBB`，由系统按当前外观自动切换。
    ///
    /// 用 `UIColor` 的 trait 闭包而不是 `Color(hex:) + .environment` 之类的手写方案：
    /// 外观切换由系统驱动，不需要视图层监听，也不会在切换瞬间闪一下。
    static func dynamic(light: UInt32, dark: UInt32) -> Color {
        Color(
            UIColor { traits in
                UIColor(Color(hex: traits.userInterfaceStyle == .dark ? dark : light))
            }
        )
    }
}
