import SwiftUI

/// 设置页：服务地址 + 连接自检。
///
/// T0.3 阶段只有一个字段和一个按钮，但这一步是整个 App 的地基：
/// 地址错了，后面所有列表、执行、结果都会表现为"空数据"，很难判断是服务没起还是页面有 bug。
/// 所以先把"能不能连上、连的是哪台服务、上面有多少条用例"这件事变成一眼可见。
struct SettingsView: View {
    @Bindable var settings: AppSettings
    @FocusState private var editingAddress: Bool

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
                    Task { await settings.checkConnection() }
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
        }
        .navigationTitle("设置")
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
