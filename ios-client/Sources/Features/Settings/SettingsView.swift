import SwiftUI

/// 设置页：服务地址 + 连接自检。
///
/// T0.3 阶段只有一个字段和一个按钮，但这一步是整个 App 的地基：
/// 地址错了，后面所有列表、执行、结果都会表现为"空数据"，很难判断是服务没起还是页面有 bug。
/// 所以先把"能不能连上、连的是哪台服务、上面有多少条用例"这件事变成一眼可见。
struct SettingsView: View {
    @Bindable var settings: AppSettings
    @FocusState private var editingAddress: Bool

    /// 余额三态：`nil` + 无失败原因 = 还没查；`nil` + 有原因 = 查失败
    @State private var balance: Balance?
    @State private var balanceFailure: String?
    @State private var isLoadingBalance = false

    private var isChecking: Bool {
        if case .checking = settings.status { return true }
        return false
    }

    var body: some View {
        Form {
            Section {
                TextField(AppSettings.defaultBaseURL, text: $settings.baseURLString)
                    .keyboardType(.URL)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .submitLabel(.done)
                    .focused($editingAddress)
                    .onSubmit {
                        settings.commitBaseURL()
                        editingAddress = false
                    }
                    .accessibilityLabel("服务地址")

                Button {
                    editingAddress = false
                    Task {
                        await settings.checkConnection()
                        // 连接状态变了，余额的可信度也跟着变：重新查一次
                        await loadBalance()
                    }
                } label: {
                    HStack(spacing: Theme.Spacing.tight) {
                        Text("测试连接")
                        if isChecking {
                            ProgressView().controlSize(.small)
                        }
                    }
                }
                .disabled(isChecking)

                if settings.baseURLString != AppSettings.defaultBaseURL {
                    Button("恢复默认地址") { settings.resetBaseURL() }
                        .foregroundStyle(Theme.inkLight)
                }
            } header: {
                Text("服务地址")
            } footer: {
                Text("模拟器与 Mac 共享本机网络，默认 127.0.0.1 即可直连；换真机时需要填 Mac 的局域网 IP。")
            }
            .onChange(of: editingAddress) { _, focused in
                // 失焦也落盘：用户很常见的动作是"改完地址直接点别的 Tab"
                if !focused { settings.commitBaseURL() }
            }

            Section("连接状态") {
                statusRow
            }

            Section {
                balanceRow
            } header: {
                Text("模型账户余额")
            } footer: {
                Text("真实模式会消耗 token 并受余额限制；离线模式不调用模型，余额不足也可以照常执行。")
            }

            Section("关于") {
                LabeledContent("版本", value: versionText)
                Text("用于本机或局域网内的 flomo-MCP 测试平台客户端：不含账号体系，也不上报任何统计数据。")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
        }
        .navigationTitle("设置")
        .task { await loadBalance() }
    }

    // MARK: - 余额

    @ViewBuilder
    private var balanceRow: some View {
        if isLoadingBalance && balance == nil {
            Label("查询中…", systemImage: "arrow.triangle.2.circlepath")
                .foregroundStyle(.secondary)
        } else if let balance {
            VStack(alignment: .leading, spacing: Theme.Spacing.tight) {
                Label(balanceTitle(balance), systemImage: balanceIcon(balance))
                    .foregroundStyle(balanceColor(balance))
                if let note = balanceNote(balance) {
                    Text(note)
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
            }
            .padding(.vertical, 2)
        } else {
            HStack {
                Label("无法获取余额", systemImage: "questionmark.circle")
                    .foregroundStyle(.secondary)
                Spacer(minLength: 0)
                Button("重试") { Task { await loadBalance() } }
                    .font(.footnote)
            }
            if let balanceFailure {
                Text(balanceFailure)
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
        }
    }

    private func balanceTitle(_ balance: Balance) -> String {
        switch balance.state {
        case "ok": return "余额 ¥\(balance.total)"
        case "insufficient": return "余额不足：¥\(balance.total)"
        case "nokey": return "未配置模型 Key"
        default: return "无法获取余额"
        }
    }

    private func balanceIcon(_ balance: Balance) -> String {
        switch balance.state {
        case "ok": return "yensign.circle.fill"
        case "insufficient": return "exclamationmark.circle.fill"
        case "nokey": return "key.slash.fill"
        default: return "questionmark.circle"
        }
    }

    private func balanceColor(_ balance: Balance) -> Color {
        switch balance.state {
        case "ok": return .primary
        case "insufficient", "nokey": return Theme.fail
        default: return .secondary
        }
    }

    /// 说明"影响"而不只是"状态"：用户真正要知道的是"我还能不能跑真实模式"
    private func balanceNote(_ balance: Balance) -> String? {
        switch balance.state {
        case "ok":
            return nil
        case "insufficient":
            return "真实模式会被拦截；改用离线模式不受影响。"
        case "nokey":
            return "服务端未配置模型 Key，真实模式不可用；离线模式照常。"
        default:
            return balance.error ?? "余额接口暂时不可用，不影响离线执行。"
        }
    }

    private func loadBalance() async {
        guard let client = settings.makeClient() else {
            balance = nil
            balanceFailure = "服务地址格式不正确，无法查询余额"
            return
        }
        isLoadingBalance = true
        defer { isLoadingBalance = false }

        do {
            // force：设置页要看实时余额，不能用服务端 60 秒缓存
            let result: Balance = try await client.send("api/balance", query: ["force": "true"])
            balance = result
            balanceFailure = nil
        } catch let error as APIError {
            balance = nil
            balanceFailure = error.userMessage
        } catch {
            balance = nil
            balanceFailure = "查询余额失败：\(error.localizedDescription)"
        }
    }

    private var versionText: String {
        let info = Bundle.main.infoDictionary
        let version = info?["CFBundleShortVersionString"] as? String ?? "—"
        let build = info?["CFBundleVersion"] as? String ?? "—"
        return "\(version) (\(build))"
    }

    @ViewBuilder
    private var statusRow: some View {
        switch settings.status {
        case .unknown:
            Label("未检测", systemImage: "circle.dashed")
                .foregroundStyle(.secondary)
        case .checking:
            Label("检测中…", systemImage: "arrow.triangle.2.circlepath")
                .foregroundStyle(.secondary)
        case .connected(let cases):
            Label("已连接 · \(cases) 条用例", systemImage: "checkmark.circle.fill")
                .foregroundStyle(Theme.pass)
        case .unreachable(let message, let suggestion):
            VStack(alignment: .leading, spacing: Theme.Spacing.tight) {
                Label("连接失败", systemImage: "xmark.octagon.fill")
                    .foregroundStyle(Theme.fail)
                Text(message)
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                Text(suggestion)
                    .font(.footnote)
                    .foregroundStyle(Theme.inkLight)
            }
            .padding(.vertical, 2)
        }
    }
}

#Preview {
    NavigationStack {
        SettingsView(settings: AppSettings())
    }
}
