import SwiftUI

/// 三 Tab 骨架：用例 / 执行记录 / 设置。
///
/// 设计约定
/// --------
/// - 每个 Tab 各自包一层 `NavigationStack`：三个分区互不共享导航栈，
///   从结果页返回不会把用户弹到别的分区；
/// - T0.1 阶段只保证可切换、不崩溃，业务页面在 M1–M3 逐个替换占位视图。
struct RootTabView: View {
    let settings: AppSettings

    var body: some View {
        TabView {
            NavigationStack {
                // 标题由 CaseListView 自己管：多选态下要变成「已选 N 条」
                CaseListView(settings: settings)
            }
            .tabItem { Label("用例", systemImage: "list.bullet.rectangle") }

            NavigationStack {
                RunListView(settings: settings)
            }
            .tabItem { Label("执行记录", systemImage: "clock.arrow.circlepath") }

            NavigationStack {
                SettingsView(settings: settings)
                    .navigationTitle("设置")
            }
            .tabItem { Label("设置", systemImage: "gearshape") }
        }
        .tint(Theme.ink)
    }
}

#Preview {
    RootTabView(settings: AppSettings())
}
