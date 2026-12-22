import SwiftUI

/// 用例列表的一行（原型 P1「有数据」态）。
///
/// 行高固定 72pt，与 ``SkeletonRow`` 完全一致：加载完成时列表不会抖一下。
/// 行内全部只读——手机端不提供编辑入口，避免和 Web 端产生两套写入路径。
struct CaseRowView: View {
    let item: CaseBrief
    /// 多选态：左侧状态点换成勾选圈
    var isSelecting: Bool = false
    var isSelected: Bool = false

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            if isSelecting {
                Image(systemName: isSelected ? "checkmark.circle.fill" : "circle")
                    .font(.title3)
                    .foregroundStyle(isSelected ? Theme.ink : Theme.inkLight.opacity(0.35))
                    .padding(.top, 1)
            } else {
                Circle()
                    .fill(item.enabled ? Theme.pass : Theme.inkLight.opacity(0.4))
                    .frame(width: 7, height: 7)
                    .padding(.top, 6)
            }

            VStack(alignment: .leading, spacing: 3) {
                // 行 1：编号（等宽字体，便于竖向对齐比对）+ 名称
                HStack(spacing: 8) {
                    Text(item.id)
                        .font(.system(.footnote, design: .monospaced).weight(.semibold))
                        .foregroundStyle(Theme.ink)

                    Text(item.name)
                        .font(.subheadline.weight(.semibold))
                        .lineLimit(1)

                    if !item.enabled {
                        TagChip(text: isSelecting ? "已停用 · 不可选" : "已停用")
                    }

                    Spacer(minLength: 0)
                }

                // 行 2：类别 / 级别 / 期望工具 / 更新日期
                HStack(spacing: 6) {
                    TagChip(text: item.category)
                    TagChip(text: item.severity, kind: item.severity == "P0" ? .severity : .plain)
                    TagChip(text: item.toolSummary, kind: .tool)
                    Spacer(minLength: 6)
                    Text(item.shortUpdatedDate)
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                        .fixedSize()
                }
            }
        }
        .padding(.vertical, 11)
        .frame(minHeight: 72)
        // 合成一个元素朗读，否则一行会被拆成 6 段，VoiceOver 逐条滑过去效率极低
        .accessibilityElement(children: .combine)
        // 停用状态不能只靠圆点颜色表达
        .accessibilityValue(item.enabled ? "" : "已停用，不可执行")
        // UI 测试靠编号定位行，比按文案匹配稳定
        .accessibilityIdentifier("case-row-\(item.id)")
    }
}

/// 行内小标签。
///
/// 取色只用 `Theme` 与系统语义色：原型里 `P0` 是深底白字、工具名用等宽蓝字，
/// 其余浅底灰字。深色模式靠系统语义色自动适配，不另建一套色表。
private struct TagChip: View {
    enum Kind {
        case plain
        /// 级别 P0：深底白字，让"这条失败会影响整体"一眼可见
        case severity
        /// 工具名：等宽字体 + 蓝色，和正文区分开
        case tool
    }

    let text: String
    var kind: Kind = .plain

    var body: some View {
        Text(text)
            .font(kind == .tool ? .caption2.monospaced() : .caption2)
            .lineLimit(1)
            .foregroundStyle(foreground)
            .padding(.horizontal, 6)
            .frame(height: 20)
            .background(background)
            .clipShape(RoundedRectangle(cornerRadius: 5))
    }

    private var foreground: Color {
        switch kind {
        case .plain: return .secondary
        case .severity: return .white
        case .tool: return Theme.running
        }
    }

    private var background: Color {
        switch kind {
        case .plain: return Theme.canvas
        // 用填充色而不是语义色：语义色在深色下会变亮，白字压上去就看不清了
        case .severity: return Theme.inkFill
        case .tool: return Theme.running.opacity(0.12)
        }
    }
}

// MARK: - 列表展示用的派生字段

extension CaseBrief {
    /// 期望工具的中文名，多个用 ` + ` 连接；留空时明确写"不调用工具"而不是留白。
    ///
    /// 标签与服务端 `test_platform/config.py::TOOL_LABELS` 保持一致；
    /// 遇到未知工具名原样展示——服务端新增工具时，客户端不能显示成空白。
    var toolSummary: String {
        guard !expectedTools.isEmpty else { return "不调用工具" }
        return expectedTools.map { Self.toolLabels[$0] ?? $0 }.joined(separator: " + ")
    }

    static let toolLabels: [String: String] = [
        "write_note": "写入笔记",
        "search_note": "搜索笔记",
        "read_note": "读取笔记",
        "delete_note": "删除笔记",
    ]

    /// 列表只显示 `MM-dd`：年份在列表里没有信息量，宽度却要挤掉一个工具标签。
    /// 解析失败时原样返回——宁可显示难看的时间，也不显示空白或 `—`。
    var shortUpdatedDate: String {
        let datePart = updatedAt.split(separator: " ").first.map(String.init) ?? updatedAt
        let parts = datePart.split(separator: "-")
        guard parts.count == 3 else { return updatedAt }
        return "\(parts[1])-\(parts[2])"
    }
}

#Preview {
    List {
        CaseRowView(item: CaseBrief(
            id: "DE-01", name: "搜索命中", category: "核心功能", severity: "P0",
            expectedTools: ["search_note"], inputPreview: "搜索关键词「AI」的笔记",
            updatedAt: "2026-12-22 10:00:00", enabled: true
        ))
        CaseRowView(item: CaseBrief(
            id: "DE-12", name: "已停用示例", category: "异常处理", severity: "P1",
            expectedTools: [], inputPreview: "随便问问",
            updatedAt: "2026-12-20 09:00:00", enabled: false
        ))
    }
    .listStyle(.plain)
}
