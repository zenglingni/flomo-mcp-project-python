import Foundation
import Observation

/// 客户端本地设置：目前只有"服务地址"一项，以及最近一次连接状态。
///
/// 为什么只有它能碰 `UserDefaults`
/// -----------------------------
/// 持久化键散落在各页面时，"改了地址但某页还在用旧值"这类问题极难排查。
/// 这里集中管理键名与读写，页面只读属性。
///
/// 地址提交时机是显式的（``commitBaseURL()``）：不放进 `didSet` 是因为用户每敲一个字符
/// 都写一次磁盘既没必要，也会让"没按回车就杀进程"留下半截地址。
@Observable
final class AppSettings {
    /// 默认服务地址。
    ///
    /// 模拟器与 Mac 共享回环，`127.0.0.1` 直连本机；真机上这个地址指向手机自己，
    /// 首次打开必然"连接失败"，所以真机改读 Info.plist 里配置的局域网地址。
    static let defaultBaseURL: String = {
        #if targetEnvironment(simulator)
        return "http://127.0.0.1:8080"
        #else
        let configured = Bundle.main.object(forInfoDictionaryKey: "DefaultServerURL") as? String
        if let configured, !configured.isEmpty {
            return configured
        }
        return "http://127.0.0.1:8080"
        #endif
    }()
    static let baseURLKey = "server.baseURL"

    /// 输入框里的原始文本
    var baseURLString: String
    /// 最近一次连接结果；UI 依此渲染三态
    private(set) var status: ServerStatus = .unknown

    private let defaults: UserDefaults

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        self.baseURLString = defaults.string(forKey: Self.baseURLKey) ?? Self.defaultBaseURL
    }

    /// 解析并校验地址；格式不合法返回 nil（而不是抛错，便于 UI 用 if-let 分支）。
    var baseURL: URL? {
        let text = baseURLString.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty,
              let url = URL(string: text),
              let scheme = url.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              url.host?.isEmpty == false
        else { return nil }
        return url
    }

    /// 把当前输入落盘（去首尾空白）。调用点：输入框提交、失焦、点"测试连接"。
    func commitBaseURL() {
        let text = baseURLString.trimmingCharacters(in: .whitespacesAndNewlines)
        baseURLString = text
        defaults.set(text, forKey: Self.baseURLKey)
    }

    /// 恢复默认地址：给"我改坏了"的场景留一条退路。
    func resetBaseURL() {
        baseURLString = Self.defaultBaseURL
        commitBaseURL()
    }

    /// 构造网络客户端；地址非法时返回 nil。
    ///
    /// 默认会话取 ``UITestMode/session``：UI 测试模式下它把请求交给 fixture 传输层，
    /// 生产模式下就是系统的 `.shared`——调用方不需要知道自己是哪种模式。
    func makeClient(session: URLSession = UITestMode.session) -> APIClient? {
        guard let baseURL else { return nil }
        return APIClient(baseURL: baseURL, session: session)
    }

    /// 请求 `/healthz` 并更新 ``status``。
    ///
    /// 放在 `@MainActor`：只有一处用到它——按钮点击，最终要改 UI 状态，没必要引入跨线程。
    @MainActor
    func checkConnection(session: URLSession = UITestMode.session) async {
        commitBaseURL()
        guard let client = makeClient(session: session) else {
            status = .unreachable(
                message: "服务地址格式不正确：\(baseURLString.isEmpty ? "（空）" : baseURLString)",
                suggestion: "示例：http://127.0.0.1:8080，需要带 http:// 与端口"
            )
            return
        }

        status = .checking
        do {
            let health: HealthResponse = try await client.send("healthz")
            guard health.status == "ok" else {
                // 能连上但服务自报异常：与"连不上"区分开，否则排障方向会错
                status = .unreachable(
                    message: "服务已响应但状态异常：\(health.status)",
                    suggestion: "请查看服务端日志；健康检查返回 db=\(health.db)"
                )
                return
            }
            status = .connected(cases: health.cases)
        } catch let error as APIError {
            status = .unreachable(message: error.userMessage, suggestion: error.suggestion)
        } catch {
            status = .unreachable(
                message: "连接失败：\(error.localizedDescription)",
                suggestion: "请确认服务已启动、地址与端口正确"
            )
        }
    }
}
