import Foundation

/// 网络层唯一的错误类型。
///
/// 三分类的理由
/// ------------
/// - ``transport``：请求根本没到服务端（地址错、服务没起、超时）。用户要做的是"检查服务",
/// - ``api``：服务端明确拒绝，且给了机器码与中文文案。用户要做的是按 ``code`` 处理业务分支，
/// - ``decoding``：请求成功但响应形状不符。这是客户端/服务端版本不一致的信号，属于开发问题。
///
/// 页面只消费 ``userMessage`` 与 ``suggestion``，不再各自拼错误文案——文案散落在视图里
/// 就无法保证一致（Web 端 PRD 要求所有错误都是三段式：发生了什么 / 为什么 / 怎么办）。
enum APIError: Error, Equatable {
    /// 未拿到 HTTP 响应（DNS、连接拒绝、超时、离线）
    case transport(String)
    /// 服务端返回非 2xx，且带有契约里的 `{error, code}`
    ///
    /// `currentRunID` 只有 409 `run_in_progress` 会带：服务端把"正在跑的那个执行"
    /// 一并告诉我们，客户端才能提供"去看当前执行"这条出路，而不是只说一句失败了。
    case api(code: String, message: String, status: Int, currentRunID: Int?)
    /// 响应体无法按预期结构解码
    case decoding(String)

    /// 第一段：发生了什么（给用户看）
    var userMessage: String {
        switch self {
        case .transport(let detail):
            return "连接失败：\(detail)"
        case .api(_, let message, _, _):
            // 服务端文案已是中文三段式，直接透传，避免客户端二次包装丢信息
            return message
        case .decoding(let detail):
            return "响应解析失败：\(detail)"
        }
    }

    /// 第三段：怎么办（可行动建议）
    var suggestion: String {
        switch self {
        case .transport:
            return "请确认服务已启动、地址与端口正确；模拟器可用 http://127.0.0.1:8080"
        case .decoding:
            return "可能是服务端版本与客户端不匹配，请升级到最新版本后重试"
        case .api(let code, _, _, _):
            return Self.suggestion(forCode: code)
        }
    }

    /// 机器码 → 建议文案。T2.1 起这里会再扩展成"动作"（跳转/重试/切换离线）。
    static func suggestion(forCode code: String) -> String {
        switch code {
        case "not_found":
            return "接口不存在，请确认服务端版本是否支持移动端接口"
        case "method_not_allowed":
            return "请求方法不匹配，请升级客户端"
        case "empty_selection":
            return "请先选择至少一条用例"
        case "invalid_mode":
            return "执行模式只能是离线或真实，请重新选择"
        case "case_not_found":
            return "用例可能已被删除，请返回列表刷新"
        case "run_not_found":
            return "执行记录不存在，请返回列表刷新"
        case "run_in_progress":
            return "已有执行正在进行，请等它结束或去查看当前执行"
        case "insufficient_balance":
            return "模型账户余额不足，请充值或改用离线模式"
        case "model_key_missing":
            return "服务端未配置 DEEPSEEK_API_KEY，请联系管理员"
        case "internal_error":
            return "服务端内部错误，请稍后重试；持续失败请查看服务日志"
        default:
            return "请稍后重试；若持续失败，请把执行编号反馈给开发"
        }
    }
}

extension APIError {
    /// 把非 2xx 响应转成 ``APIError``。
    ///
    /// 优先解析契约里的 `{error, code}`；解析不出来（例如反代返回 HTML 错误页）时
    /// 退化为 `http_<status>`，保证 UI 永远拿得到"发生了什么"。
    static func from(status: Int, data: Data) -> APIError {
        struct ErrorBody: Decodable {
            let error: String
            let code: String
            /// 仅 409 `run_in_progress` 携带
            let currentRunID: Int?

            enum CodingKeys: String, CodingKey {
                case error, code
                case currentRunID = "current_run_id"
            }
        }
        if let body = try? JSONDecoder().decode(ErrorBody.self, from: data) {
            return .api(
                code: body.code,
                message: body.error,
                status: status,
                currentRunID: body.currentRunID
            )
        }
        return .api(
            code: "http_\(status)",
            message: "服务返回 \(status)，但没有给出可读原因",
            status: status,
            currentRunID: nil
        )
    }
}

// MARK: - 错误码 → 界面动作

extension APIError {
    /// 创建执行失败后，界面该给出的出路。
    ///
    /// 为什么要有这一层
    /// --------------
    /// 光有文案不够：同样是失败，"余额不足"要引导去充值/切离线，"已有执行"要引导去查看，
    /// "用例被删"要回列表刷新。把映射收敛在这里，视图只按枚举分支，不在页面里散落字符串比较。
    enum RunRecovery: Equatable {
        /// 余额不足 / 未配置 Key：提示 + 建议改用离线，不跳进度页
        case switchToOffline
        /// 已有执行在跑：可跳去看当前那条（有编号就带上）
        case showCurrentRun(runID: Int?)
        /// 用例不存在或已删除：回列表刷新
        case refreshList
        /// 兜底：允许原地重试
        case retry
    }

    /// 仅对"创建执行"语义有意义；列表加载失败一律走 ``RunRecovery/retry``。
    var runRecovery: RunRecovery {
        switch self {
        case .transport, .decoding:
            return .retry
        case .api(let code, _, _, let currentRunID):
            switch code {
            case "insufficient_balance", "model_key_missing":
                return .switchToOffline
            case "run_in_progress":
                return .showCurrentRun(runID: currentRunID)
            case "case_not_found":
                return .refreshList
            default:
                return .retry
            }
        }
    }
}
