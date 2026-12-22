import SwiftUI

/// 工具轨迹对比（原型 P5）。
///
/// 为什么按"期望 → 实际 → 差异"三段而不是只列 diff
/// --------------------------------------------
/// 用户看到"未通过"时的第一个问题是"它到底做了什么"。只给 diff 行，
/// 还得自己在脑子里还原调用顺序；三段摆开就是把这条推理链直接铺在屏幕上。
struct DiffSection: View {
    let expectedTools: [String]
    let trace: [RunResults.TraceStep]
    let diffs: [RunResults.RunDiff]

    /// 期望但没被调用的工具，用红描边标出来
    private var missingTools: Set<String> {
        Set(diffs.filter { $0.kind == "missing" }.compactMap(\.expected))
    }

    var body: some View {
        Section("工具轨迹对比") {
            VStack(alignment: .leading, spacing: 8) {
                Text("期望")
                    .font(.caption2)
                    .foregroundStyle(.secondary)

                if expectedTools.isEmpty {
                    Text("不调用工具")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                } else {
                    // 横向滚动而不是折行：工具名长度差异大，折行会让下面"实际"区块的位置跳动
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 6) {
                            ForEach(Array(expectedTools.enumerated()), id: \.offset) { _, tool in
                                ToolChip(
                                    name: tool,
                                    isMissing: missingTools.contains(tool)
                                )
                            }
                        }
                        .padding(.vertical, 1)
                    }
                }
            }
            .padding(.vertical, 2)

            VStack(alignment: .leading, spacing: 8) {
                Text("实际")
                    .font(.caption2)
                    .foregroundStyle(.secondary)

                if trace.isEmpty {
                    Text("没有调用任何工具")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                } else {
                    ForEach(Array(trace.enumerated()), id: \.offset) { index, step in
                        traceRow(index: index + 1, step: step)
                    }
                }
            }
            .padding(.vertical, 2)

            if !diffs.isEmpty {
                VStack(alignment: .leading, spacing: 10) {
                    Text("差异")
                        .font(.caption2)
                        .foregroundStyle(.secondary)

                    ForEach(diffs) { diff in
                        diffRow(diff)
                    }
                }
                .padding(.vertical, 2)
            }
        }
    }

    private func traceRow(index: Int, step: RunResults.TraceStep) -> some View {
        HStack(spacing: 8) {
            Text("\(index)")
                .font(.system(.caption2, design: .monospaced))
                .foregroundStyle(.secondary)
                .frame(width: 16, alignment: .trailing)

            Text(displayName(step.tool))
                .font(.footnote)
                .lineLimit(1)

            Spacer(minLength: 0)

            // ok 缺失代表"未知"，不硬当失败：老数据没有这个字段
            switch step.ok {
            case true: Image(systemName: "checkmark").font(.caption2).foregroundStyle(Theme.pass)
            case false: Image(systemName: "xmark").font(.caption2).foregroundStyle(Theme.fail)
            case nil: EmptyView()
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(
            "第 \(index) 步，\(displayName(step.tool))"
                + (step.ok == false ? "，失败" : (step.ok == true ? "，成功" : ""))
        )
    }

    private func diffRow(_ diff: RunResults.RunDiff) -> some View {
        let (label, color): (String, Color) = {
            switch diff.kind {
            case "missing": return ("缺失", Theme.fail)
            case "extra": return ("多余", Theme.fail)
            case "extra_readonly": return ("多余（只读）", Theme.warn)
            case "changed": return ("参数不同", Theme.warn)
            default: return ("一致", Theme.pass)
            }
        }()
        let tool = diff.expected ?? diff.actual ?? ""

        return HStack(alignment: .top, spacing: 8) {
            StatusBadge(text: label, color: color)
            Text(describe(diff: diff, tool: tool))
                .font(.footnote)
            Spacer(minLength: 0)
        }
        // 徽标 + 描述读成一句：「缺失，期望调用 删除笔记，实际没有」
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(label)，\(describe(diff: diff, tool: tool))")
    }

    private func describe(diff: RunResults.RunDiff, tool: String) -> String {
        switch diff.kind {
        case "missing": return "期望调用 \(displayName(tool))，实际没有"
        case "extra": return "多调用了 \(displayName(tool))"
        case "extra_readonly": return "多调用了 \(displayName(tool))，只读、不影响结论"
        case "changed": return "\(displayName(tool)) 的参数与期望不同"
        default: return displayName(tool)
        }
    }

    /// 工具中文名；未知工具原样显示——服务端加工具时客户端不能出现空白
    private func displayName(_ tool: String) -> String {
        CaseBrief.toolLabels[tool] ?? tool
    }
}

/// 期望工具小胶囊；缺失时红描边 + 红字
private struct ToolChip: View {
    let name: String
    let isMissing: Bool

    var body: some View {
        Text(CaseBrief.toolLabels[name] ?? name)
            .font(.caption)
            .foregroundStyle(isMissing ? Theme.fail : Color.primary)
            .padding(.horizontal, 10)
            .padding(.vertical, 4)
            .background(
                Capsule().fill(isMissing ? Theme.fail.opacity(0.08) : Theme.card)
            )
            .overlay(
                Capsule().stroke(isMissing ? Theme.fail : Theme.separator, lineWidth: 1)
            )
            // 红描边对看不见颜色的用户没有意义，必须读出来
            .accessibilityLabel("期望工具 \(CaseBrief.toolLabels[name] ?? name)")
            .accessibilityValue(isMissing ? "缺失" : "")
    }
}
