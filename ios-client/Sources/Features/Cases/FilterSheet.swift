import SwiftUI

/// 筛选项。`value == nil` 表示"全部"。
struct FilterOption: Identifiable, Equatable {
    let value: String?
    let label: String
    /// 补充说明，例如 P0 的"影响整体结论"——降低"该选哪个"的判断成本
    var note: String?

    var id: String { value ?? "all" }
}

/// 服务端支持的筛选枚举。
///
/// 为什么写死在客户端
/// ----------------
/// 移动端契约（`specs/api-json`）只返回用例数据，不提供"有哪些类别/级别"的枚举接口。
/// 这里与 `test_platform/config.py` 的 `CATEGORIES` / `SEVERITIES` 保持一致；
/// 服务端新增类别时客户端要同步改，属于已知代价——比为了一个下拉列表新增接口值得。
enum CaseFilterCatalog {
    static let categories = ["核心功能", "边界场景", "异常处理"]
    static let levels = ["P0", "P1"]
}

/// 筛选底部面板（原型「面板 2 · 筛选」）。
///
/// 用底部面板而不是下拉菜单：下拉菜单在 iOS 上命中区域小、选项多时难滚；
/// 面板里还能放解释文案和「应用 / 重置」两个明确动作。
///
/// 选值先进 `draft`，点「应用」才回调——中途取消不改变列表，
/// 避免"划一半划到别的选项、列表已经变了"的困惑。
struct FilterSheet: View {
    let title: String
    let options: [FilterOption]
    let onApply: (String?) -> Void

    @Environment(\.dismiss) private var dismiss
    @State private var draft: String?

    init(title: String, options: [FilterOption], current: String?, onApply: @escaping (String?) -> Void) {
        self.title = title
        self.options = options
        self.onApply = onApply
        _draft = State(initialValue: current)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(title)
                .font(.headline)
                .padding(.top, Theme.Spacing.loose)

            Text("可组合选择，应用后立即生效")
                .font(.footnote)
                .foregroundStyle(.secondary)
                .padding(.top, Theme.Spacing.tight)

            VStack(spacing: 0) {
                ForEach(options) { option in
                    Button {
                        draft = option.value
                    } label: {
                        HStack(spacing: Theme.Spacing.base) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(option.label)
                                    .font(.body)
                                if let note = option.note {
                                    Text(note)
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                }
                            }
                            Spacer(minLength: 0)
                            if draft == option.value {
                                Image(systemName: "checkmark")
                                    .font(.system(size: 14, weight: .semibold))
                                    .foregroundStyle(Theme.ink)
                            }
                        }
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)

                    if option.id != options.last?.id {
                        Divider()
                    }
                }
            }
            .padding(.top, Theme.Spacing.base)

            Spacer(minLength: Theme.Spacing.base)

            Button {
                onApply(draft)
                dismiss()
            } label: {
                Text("应用")
                    .font(.body.weight(.semibold))
                    .frame(maxWidth: .infinity)
            }
            .buttonStyle(.borderedProminent)
            .tint(Theme.ink)
            .controlSize(.large)

            Button("重置") {
                draft = nil
            }
            .font(.footnote)
            .foregroundStyle(Theme.ink)
            .frame(maxWidth: .infinity)
            .padding(.top, Theme.Spacing.base)
        }
        .padding(.horizontal, Theme.Spacing.loose)
        .padding(.bottom, Theme.Spacing.loose)
    }
}

#Preview {
    Color.gray
        .sheet(isPresented: .constant(true)) {
            FilterSheet(
                title: "筛选 · 级别",
                options: [
                    FilterOption(value: nil, label: "全部"),
                    FilterOption(value: "P0", label: "P0", note: "影响整体结论"),
                    FilterOption(value: "P1", label: "P1"),
                ],
                current: "P0",
                onApply: { _ in }
            )
            .presentationDetents([.medium])
        }
}
