import SwiftUI

/// 用例结果详情页（原型 P5）。
///
/// 页面结构就是用户排障时的思考顺序：
/// 结论（通过/未通过）→ 期望与实际的工具轨迹 → 差异 → 最终回答 → 建议 → 原始日志。
/// 建议放在日志之前：日志是"最后才看"的证据，不是"先读"的内容，所以默认折叠。
struct CaseResultView: View {
    let result: RunResults.RunResultItem

    var body: some View {
        List {
            Section {
                VStack(alignment: .leading, spacing: 8) {
                    HStack(spacing: 8) {
                        StatusBadge(text: statusText, color: statusColor)
                        Text(result.severity)
                            .font(.caption2.weight(.semibold))
                            .foregroundStyle(result.severity == "P0" ? Theme.ink : .secondary)
                            .padding(.horizontal, 6)
                            .padding(.vertical, 2)
                            .background(
                                Capsule().fill(
                                    result.severity == "P0"
                                        ? Theme.ink.opacity(0.08)
                                        : Color(.systemGray5)
                                )
                            )
                        Spacer(minLength: 0)
                    }

                    Text(result.name)
                        .font(.headline)

                    HStack(spacing: 12) {
                        Text(result.caseID)
                            .font(.system(.caption, design: .monospaced))
                            .foregroundStyle(Theme.ink)
                        Text(latencyText)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .monospacedDigit()
                        Text("\(result.steps) 步")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
                .padding(.vertical, 4)
            }

            DiffSection(
                expectedTools: result.expectedTools,
                trace: result.trace,
                diffs: result.diffs
            )

            Section("最终回答") {
                if let answer = result.answer, !answer.isEmpty {
                    Text(answer)
                        .font(.footnote)
                        .textSelection(.enabled)
                } else {
                    Text("没有产出最终回答")
                        .font(.footnote)
                        .foregroundStyle(Theme.fail)
                }
            }

            if let suggestion = result.suggestion, !suggestion.isEmpty {
                Section("可能原因与下一步") {
                    Text(suggestion)
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
            }

            if let stdout = result.stdout, !stdout.isEmpty {
                Section {
                    // 默认折叠：日志是证据不是内容，展开一次几十行会把手滑到崩溃
                    DisclosureGroup("原始日志（共 \(stdout.split(separator: "\n").count) 行）") {
                        ScrollView(.horizontal, showsIndicators: true) {
                            Text(stdout)
                                .font(.system(size: 11, design: .monospaced))
                                .textSelection(.enabled)
                        }
                        .frame(maxHeight: 260)
                    }
                }
            }
        }
        .listStyle(.insetGrouped)
        .scrollContentBackground(.hidden)
        .background(Theme.canvas)
        .navigationTitle(result.caseID)
        .navigationBarTitleDisplayMode(.inline)
    }

    private var statusText: String {
        switch result.status {
        case "passed": return "通过"
        case "failed": return "未通过"
        case "error": return "异常"
        case "running": return "执行中"
        default: return "等待中"
        }
    }

    private var statusColor: Color {
        switch result.status {
        case "passed": return Theme.pass
        case "failed": return Theme.fail
        case "error": return Theme.warn
        case "running": return Theme.running
        default: return Theme.inkLight.opacity(0.35)
        }
    }

    private var latencyText: String {
        guard let latency = result.latencyMS else { return "—" }
        return String(format: "%.1fs", Double(latency) / 1000)
    }
}
