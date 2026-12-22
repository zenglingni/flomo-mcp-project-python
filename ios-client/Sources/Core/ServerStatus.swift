import Foundation

/// `/healthz` 的响应。字段与服务端 `test_platform/app.py::healthz` 一一对应。
struct HealthResponse: Decodable {
    let status: String
    let db: String
    let cases: Int
}

/// 服务连通性状态机。
///
/// 为什么不用 `Bool`：`false` 无法区分"还没测"和"测了但失败"，而设置页必须能显示灰色"未检测"。
enum ServerStatus: Equatable {
    /// 还没测过（首次进设置页）
    case unknown
    /// 正在请求，按钮需禁用并显示转圈
    case checking
    /// 连通，带上用例总数（让用户立刻确认连的是对的服务）
    case connected(cases: Int)
    /// 不通；message 是发生了什么，suggestion 是怎么办
    case unreachable(message: String, suggestion: String)
}
