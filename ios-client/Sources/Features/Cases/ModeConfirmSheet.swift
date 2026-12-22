import SwiftUI

/// 真实模式确认面板（原型「面板 3 · 真实模式确认」，T2.2）。
///
/// 存在的唯一理由：真实模式**会花钱**。所以三个动作必须摆在同一个高度上，
/// 不能做成"确认"一个主按钮 + 一个关掉就算了的弱化选项：
/// - 开始执行（主）：明确写出条数，让用户知道自己买了什么；
/// - 改用离线（次）：最常用的替代路径，离线不消耗 token；
/// - 取消：什么都不做。
///
/// 余额确定不足（或未配 Key）时主按钮直接禁用并改文案——让用户点完再收 422 是最差的体验。
struct ModeConfirmSheet: View {
    let caseCount: Int
    let balance: Balance?
    let isLoadingBalance: Bool

    let onStart: () -> Void
    let onUseOffline: () -> Void

    @Environment(\.dismiss) private var dismiss

    /// 服务端判定确定性拦截：余额不足 / 未配 Key
    private var isBlocking: Bool { balance?.blocksExecution == true }

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Spacing.base) {
            Text("使用真实模型执行？")
                .font(.headline)
                .padding(.top, Theme.Spacing.loose)

            Text("将调用真实模型，产生 token 消耗。")
                .font(.footnote)
                .foregroundStyle(.secondary)

            balanceLine

            Spacer(minLength: Theme.Spacing.tight)

            Button(action: onStart) {
                Text(isBlocking ? "无法开始真实执行" : "开始执行 · \(caseCount) 条")
                    .font(.body.weight(.semibold))
                    .frame(maxWidth: .infinity)
            }
            .buttonStyle(.borderedProminent)
            .tint(Theme.inkFill)
            .controlSize(.large)
            .disabled(isBlocking || isLoadingBalance)
            .accessibilityIdentifier("confirm-start")

            Button(action: onUseOffline) {
                Text("改用离线模式")
                    .font(.body.weight(.medium))
                    .frame(maxWidth: .infinity)
            }
            .buttonStyle(.bordered)
            .controlSize(.large)
            .accessibilityIdentifier("confirm-use-offline")

            Button("取消") { dismiss() }
                .font(.footnote)
                .foregroundStyle(Theme.ink)
                .frame(maxWidth: .infinity)
        }
        .padding(.horizontal, Theme.Spacing.loose)
        .padding(.bottom, Theme.Spacing.loose)
    }

    @ViewBuilder
    private var balanceLine: some View {
        if isLoadingBalance {
            Label("正在查询余额…", systemImage: "arrow.triangle.2.circlepath")
                .font(.footnote)
                .foregroundStyle(.secondary)
        } else if let balance {
            VStack(alignment: .leading, spacing: 4) {
                Label(balanceText(balance), systemImage: balanceIcon(balance))
                    .font(.footnote.weight(.medium))
                    .foregroundStyle(balanceColor(balance))
                if let note = balanceNote(balance) {
                    Text(note)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
        } else {
            Label("余额暂时无法查询，仍可尝试执行", systemImage: "questionmark.circle")
                .font(.footnote)
                .foregroundStyle(.secondary)
        }
    }

    private func balanceText(_ balance: Balance) -> String {
        switch balance.state {
        case "ok": return "当前余额 ¥\(balance.total)"
        case "insufficient": return "余额不足：¥\(balance.total)"
        case "nokey": return "未配置模型 Key"
        default: return "余额暂时无法查询"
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

    private func balanceNote(_ balance: Balance) -> String? {
        switch balance.state {
        case "insufficient": return "服务端会拦截真实执行，请充值或改用离线模式。"
        case "nokey": return "服务端未配置模型 Key，真实模式不可用。"
        default: return nil
        }
    }
}

#Preview {
    Color.gray
        .sheet(isPresented: .constant(true)) {
            ModeConfirmSheet(
                caseCount: 3,
                balance: Balance(
                    state: "ok",
                    available: true,
                    total: "12.34",
                    currency: "CNY",
                    error: nil,
                    blocksExecution: false
                ),
                isLoadingBalance: false,
                onStart: {},
                onUseOffline: {}
            )
            .presentationDetents([.height(300)])
        }
}
