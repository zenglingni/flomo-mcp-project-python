import SwiftUI

/// 应用入口。
///
/// 只做一件事：挂根视图。所有状态（服务地址、连接状态）由各页面按需读取，
/// 不在 App 层做全局单例——本工程规模小，隐式全局状态只会增加测试成本。
@main
struct FlomoTestApp: App {
    /// 服务地址与连接状态只有一份，从根注入，避免各页面各建一份导致"设置页改了、列表页不知道"
    @State private var settings = AppSettings()

    var body: some Scene {
        WindowGroup {
            RootTabView(settings: settings)
        }
    }
}
