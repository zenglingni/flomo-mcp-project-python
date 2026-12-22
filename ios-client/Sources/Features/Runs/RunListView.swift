import SwiftUI

/// 执行记录列表（原型 P2）。
///
/// 关键行为：列表里有未结束记录时每 2 秒静默刷新，全部终态后**立即停**。
/// 轮询开关逻辑在 ``RunListModel``，这里只负责进入/离开页面时启停。
struct RunListView: View {
    @State private var model: RunListModel
    @Environment(\.scenePhase) private var scenePhase

    private let settings: AppSettings

    init(settings: AppSettings) {
        self.settings = settings
        _model = State(
            initialValue: RunListModel(makeClient: { settings.makeClient() })
        )
    }

    var body: some View {
        List {
            switch model.state {
            case .idle, .loading:
                ForEach(0..<3, id: \.self) { _ in
                    SkeletonRow()
                        .listRowInsets(EdgeInsets())
                        .listRowSeparator(.hidden)
                }

            case .loaded(let runs):
                ForEach(runs) { run in
                    NavigationLink {
                        RunDetailView(runID: run.id, settings: settings)
                    } label: {
                        row(run)
                    }
                    .listRowInsets(EdgeInsets())
                }
                countFooter

            case .empty:
                emptyRow

            case .failed(let message, let suggestion):
                EmptyState(
                    title: "加载失败",
                    message: "\(message)\n\(suggestion)",
                    actionTitle: "重试",
                    action: { Task { await model.refresh() } }
                )
                .frame(minHeight: 360)
                .listRowInsets(EdgeInsets())
                .listRowSeparator(.hidden)
                .listRowBackground(Color.clear)
            }
        }
        .listStyle(.insetGrouped)
        .scrollContentBackground(.hidden)
        .background(Theme.canvas)
        .refreshable { await model.refresh() }
        .navigationTitle("执行记录")
        .navigationBarTitleDisplayMode(.large)
        .task { model.start() }
        .onDisappear { model.stop() }
        .onChange(of: scenePhase) { _, phase in
            switch phase {
            case .active: model.start()
            case .background, .inactive: model.stop()
            @unknown default: break
            }
        }
    }

    // MARK: - 行

    private func row(_ run: RunSummary) -> some View {
        HStack(alignment: .center, spacing: Theme.Spacing.base) {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 8) {
                    Text("#\(run.id)")
                        .font(.system(.subheadline, design: .monospaced).weight(.semibold))
                        .foregroundStyle(Theme.ink)
                    StatusBadge(text: statusText(run.status), color: statusColor(run.status))
                }

                Text(subtitle(run))
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }

            Spacer(minLength: 0)

            VStack(alignment: .trailing, spacing: 4) {
                Text(passRateText(run))
                    .font(.footnote.weight(.semibold))
                    .monospacedDigit()
                    .foregroundStyle(run.finished ? Color.primary : Theme.running)
                Text("\(run.passed)/\(run.total)")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .monospacedDigit()
            }
        }
        .padding(.vertical, 6)
        // 读成一整句："#27，未通过，离线，通过 0 条共 11 条，耗时 11.3 秒"
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(rowAccessibilityLabel(run))
    }

    private func rowAccessibilityLabel(_ run: RunSummary) -> String {
        var parts = ["#\(run.id)", statusText(run.status), run.mode == "real" ? "真实模式" : "离线"]
        parts.append("通过 \(run.passed) 条，共 \(run.total) 条")
        if !run.finished {
            parts.append("进行中")
        } else if let rate = run.passRate {
            parts.append("通过率 \(rate)%")
        }
        if let elapsed = run.elapsedMS {
            parts.append(String(format: "耗时 %.1f 秒", Double(elapsed) / 1000))
        }
        return parts.joined(separator: "，")
    }

    /// 副标题：时间 · 模式 · 耗时。时间缺失说明还在排队，写"排队中"而不是空白
    private func subtitle(_ run: RunSummary) -> String {
        var parts: [String] = [shortTime(run.startedAt) ?? "排队中"]
        parts.append(run.mode == "real" ? "真实模式" : "离线")
        if let elapsed = run.elapsedMS {
            parts.append(String(format: "%.1fs", Double(elapsed) / 1000))
        }
        return parts.joined(separator: " · ")
    }

    /// `2026-12-22 14:05:12` → `12-22 14:05`；解析失败原样返回，不显示空白
    private func shortTime(_ startedAt: String?) -> String? {
        guard let startedAt, !startedAt.isEmpty else { return nil }
        let parts = startedAt.split(separator: " ")
        guard parts.count == 2 else { return startedAt }
        let dateParts = parts[0].split(separator: "-")
        let timeParts = parts[1].split(separator: ":")
        guard dateParts.count == 3, timeParts.count >= 2 else { return startedAt }
        return "\(dateParts[1])-\(dateParts[2]) \(timeParts[0]):\(timeParts[1])"
    }

    private func passRateText(_ run: RunSummary) -> String {
        if !run.finished { return "进行中" }
        guard let rate = run.passRate else { return "—" }
        return "\(rate)%"
    }

    private func statusText(_ status: String) -> String {
        switch status {
        case "queued": return "排队中"
        case "running": return "执行中"
        case "passed": return "已通过"
        case "failed": return "未通过"
        case "error": return "环境异常"
        default: return status
        }
    }

    private func statusColor(_ status: String) -> Color {
        switch status {
        case "passed": return Theme.pass
        case "failed": return Theme.fail
        case "error": return Theme.warn
        case "running": return Theme.running
        default: return Theme.inkLight
        }
    }

    private var countFooter: some View {
        Text("共 \(model.total) 次执行")
            .font(.caption2)
            .foregroundStyle(.secondary)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 8)
            .listRowBackground(Color.clear)
    }

    private var emptyRow: some View {
        EmptyState(
            title: "还没有执行记录",
            message: "去「用例」页勾选几条执行，结果会出现在这里。",
            actionTitle: "刷新",
            action: { Task { await model.refresh() } }
        )
        .frame(minHeight: 360)
        .listRowInsets(EdgeInsets())
        .listRowSeparator(.hidden)
        .listRowBackground(Color.clear)
    }
}

#Preview {
    NavigationStack {
        RunListView(settings: AppSettings())
    }
}
