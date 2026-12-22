import SwiftUI

/// 三 Tab 骨架：用例 / 执行记录 / 设置。
///
/// 设计约定
/// --------
/// - 每个 Tab 各自包一层 `NavigationStack`：三个分区互不共享导航栈，
///   从结果页返回不会把用户弹到别的分区；
/// - T0.1 阶段只保证可切换、不崩溃，业务页面在 M1–M3 逐个替换占位视图。
struct RootTabView: View {
    var body: some View {
        TabView {
            NavigationStack {
                PlaceholderView(
                    title: "用例",
                    symbol: "list.bullet.rectangle",
                    note: "T1.1–T1.4 接入列表、筛选与详情"
                )
                .navigationTitle("用例")
            }
            .tabItem { Label("用例", systemImage: "list.bullet.rectangle") }

            NavigationStack {
                PlaceholderView(
                    title: "执行记录",
                    symbol: "clock.arrow.circlepath",
                    note: "T2.4 接入执行记录列表"
                )
                .navigationTitle("执行记录")
            }
            .tabItem { Label("执行记录", systemImage: "clock.arrow.circlepath") }

            NavigationStack {
                PlaceholderView(
                    title: "设置",
                    symbol: "gearshape",
                    note: "T0.3 接入服务地址与连接检测"
                )
                .navigationTitle("设置")
            }
            .tabItem { Label("设置", systemImage: "gearshape") }
        }
        .tint(Theme.ink)
    }
}

/// 占位视图：明确写出"由哪个任务替换"，避免临时页面被误当成已完成。
private struct PlaceholderView: View {
    let title: String
    let symbol: String
    let note: String

    var body: some View {
        VStack(spacing: Theme.Spacing.loose) {
            Image(systemName: symbol)
                .font(.system(size: 44, weight: .regular))
                .foregroundStyle(Theme.inkLight)
            Text(title)
                .font(.title3.weight(.semibold))
                .foregroundStyle(Theme.ink)
            Text(note)
                .font(.footnote)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .padding(Theme.Spacing.loose)
        .background(Theme.canvas)
    }
}

#Preview {
    RootTabView()
}
