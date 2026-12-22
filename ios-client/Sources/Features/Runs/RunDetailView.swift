import SwiftUI

/// 执行进度页（原型 P3/P4-A 的"执行中"形态）。
///
/// 设计约束
/// --------
/// - **不放主按钮**：执行中用户唯一该做的是等或返回，给按钮反而诱导重复提交；
/// - 通过率只在终态且服务端给了值时才显示：执行中显示 `0%` 会被读成"全挂了"；
/// - 进后台停轮询，回前台自动续上（由 `scenePhase` 驱动）。
struct RunDetailView: View {
    @State private var model: RunDetailModel
    @Environment(\.scenePhase) private var scenePhase

    init(runID: Int, settings: AppSettings) {
        _model = State(
            initialValue: RunDetailModel(
                runID: runID,
                makeClient: { settings.makeClient() }
            )
        )
    }

    var body: some View {
        List {
            switch model.state {
            case .loading:
                Section {
                    HStack(spacing: Theme.Spacing.base) {
                        ProgressView()
                        Text("正在获取执行进度…")
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                    }
                    .listRowInsets(EdgeInsets())
                    .listRowBackground(Color.clear)
                    .padding(.vertical, Theme.Spacing.loose)
                }

            case .loaded(let progress):
                progressSections(progress)
                // 只有终态才展示指标带：执行中通过率没有意义（服务端也给 null）
                if progress.finished {
                    resultsSections
                }

            case .failed(let message, let suggestion):
                EmptyState(
                    title: "获取进度失败",
                    message: "\(message)\n\(suggestion)",
                    actionTitle: "重试",
                    action: { model.retry() }
                )
                .frame(minHeight: 320)
                .listRowInsets(EdgeInsets())
                .listRowSeparator(.hidden)
                .listRowBackground(Color.clear)
            }
        }
        .listStyle(.insetGrouped)
        .scrollContentBackground(.hidden)
        .background(Theme.canvas)
        .navigationTitle("执行 #\(model.runID)")
        .navigationBarTitleDisplayMode(.inline)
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

    // MARK: - 进度

    @ViewBuilder
    private func progressSections(_ progress: RunProgress) -> some View {
        Section {
            VStack(alignment: .leading, spacing: Theme.Spacing.base) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text("\(progress.done)")
                        .font(.largeTitle.weight(.semibold))
                        .monospacedDigit()
                    Text("/ \(progress.total)")
                        .font(.title3)
                        .foregroundStyle(.secondary)
                        .monospacedDigit()
                    Spacer(minLength: 0)
                    statusBadge(progress)
                }
                // 拆成两个数字朗读会变成"3"「斜杠 12」，语义全丢
                .accessibilityElement(children: .ignore)
                .accessibilityLabel("已完成 \(progress.done) 条，共 \(progress.total) 条")

                ProgressView(
                    value: Double(progress.done),
                    total: Double(max(progress.total, 1))
                )
                .tint(progress.finished ? Theme.ink : Theme.running)
                .accessibilityLabel("执行进度")
                .accessibilityValue("\(progress.done) / \(progress.total)")

                if !progress.finished, let current = progress.current {
                    Text("正在执行：\(current.name)")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                }
            }
            .padding(.vertical, Theme.Spacing.tight)
        }

        if let error = progress.error {
            Section {
                VStack(alignment: .leading, spacing: 6) {
                    Label("环境异常，本批未执行", systemImage: "exclamationmark.triangle.fill")
                        .font(.footnote.weight(.semibold))
                        .foregroundStyle(Theme.fail)
                    Text(error)
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
                .padding(.vertical, 2)
            }
        }

        Section("统计") {
            row("通过", value: "\(progress.passed)", color: Theme.pass)
            row("未通过", value: "\(progress.failed)", color: progress.failed > 0 ? Theme.fail : .secondary)
            // 未结束时 pass_rate 是 nil：显示"进行中"而不是 0%
            row("通过率", value: passRateText(progress), color: .primary)
            if progress.p0Failed > 0 {
                row("P0 失败", value: "\(progress.p0Failed)", color: Theme.fail)
            }
            row("模式", value: progress.mode == "real" ? "真实模型" : "离线", color: .secondary)
            if let elapsed = progress.elapsedMS {
                row("耗时", value: String(format: "%.1f s", Double(elapsed) / 1000), color: .secondary)
            }
        }

        if progress.finished {
            // 结果明细在此处渲染（见 resultsSections），这里只留一句说明：
            // 逐条差异分析要等结果详情页接入，先把预期讲清楚，避免用户以为数据丢了
            Section {
                Text("单条用例的差异与建议正在接入，当前可在 Web 端执行记录里查看。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
    }

    // MARK: - 结果与指标带

    @ViewBuilder
    private var resultsSections: some View {
        if let results = model.results {
            Section {
                MetricBand(
                    metrics: metrics(for: results.summary),
                    note: note(for: results.summary)
                )
                .listRowInsets(EdgeInsets())
                .listRowBackground(Color.clear)
                .listRowSeparator(.hidden)
            }

            Section("逐条结果") {
                ForEach(results.results) { item in
                    NavigationLink {
                        CaseResultView(result: item)
                    } label: {
                        resultRow(item)
                    }
                }
            }
        } else if model.resultsFailure != nil {
            Section {
                HStack(spacing: Theme.Spacing.base) {
                    Text("结果明细加载失败")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                    Spacer(minLength: 0)
                    Button("重试") {
                        Task { await model.reloadResults() }
                    }
                    .font(.footnote)
                }
            }
        } else {
            Section {
                HStack(spacing: Theme.Spacing.base) {
                    ProgressView()
                    Text("正在获取结果…")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
            }
        }
    }

    private func metrics(for summary: RunResults.Summary) -> [MetricBand.Metric] {
        [
            MetricBand.Metric(
                id: "rate",
                title: "通过率",
                value: summary.passRate.map { "\($0)%" } ?? "—"
            ),
            MetricBand.Metric(
                id: "p0",
                title: "P0 失败",
                value: "\(summary.p0Failed)",
                isAlert: summary.p0Failed > 0
            ),
            MetricBand.Metric(id: "time", title: "总耗时", value: secondsText(summary.elapsedMS)),
            MetricBand.Metric(
                id: "mode",
                title: "模式",
                value: summary.mode == "real" ? "真实" : "离线"
            ),
        ]
    }

    private func note(for summary: RunResults.Summary) -> String? {
        // P0 一挂，整批结论就是"不通过"，这层解释必须写出来，
        // 否则用户看到 92% 的通过率会以为"基本没问题"
        summary.p0Failed > 0 ? "P0 未通过，本次判为不通过" : nil
    }

    private func resultRow(_ item: RunResults.RunResultItem) -> some View {
        HStack(alignment: .top, spacing: 8) {
            Circle()
                .fill(statusColor(item.status))
                .frame(width: 7, height: 7)
                .padding(.top, 7)

            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 8) {
                    Text(item.caseID)
                        .font(.system(.footnote, design: .monospaced).weight(.semibold))
                        .foregroundStyle(Theme.ink)
                    Text(item.name)
                        .font(.subheadline)
                        .lineLimit(1)
                    Spacer(minLength: 0)
                    badge(text: statusText(item.status), color: statusColor(item.status))
                }

                HStack(spacing: 8) {
                    if let latency = item.latencyMS {
                        Text(secondsText(latency))
                            .monospacedDigit()
                    }
                    // 失败原因直接写在副标题，不用点进去才知道（原型 P4-B 的硬要求）
                    if let reason = item.kindLabels.first {
                        Text(reason)
                            .lineLimit(1)
                    }
                }
                .font(.caption2)
                .foregroundStyle(.secondary)
            }
        }
        .padding(.vertical, 4)
        // 一行读成一句话，否则 VoiceOver 会把它拆成编号、名称、状态、耗时四段
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(resultAccessibilityLabel(item))
    }

    /// 例如「DE-05 搜索命中 · 多关键词，未通过，2.6 秒，缺少 1 个工具」
    private func resultAccessibilityLabel(_ item: RunResults.RunResultItem) -> String {
        var parts = ["\(item.caseID) \(item.name)", statusText(item.status)]
        if let latency = item.latencyMS {
            parts.append(secondsText(latency))
        }
        parts.append(contentsOf: item.kindLabels)
        return parts.joined(separator: "，")
    }

    private func secondsText(_ milliseconds: Int?) -> String {
        guard let milliseconds else { return "—" }
        return String(format: "%.1fs", Double(milliseconds) / 1000)
    }

    private func statusText(_ status: String) -> String {
        switch status {
        case "passed": return "通过"
        case "failed": return "未通过"
        case "error": return "异常"
        case "running": return "执行中"
        default: return "等待中"
        }
    }

    private func statusColor(_ status: String) -> Color {
        switch status {
        case "passed": return Theme.pass
        case "failed": return Theme.fail
        case "error": return Theme.warn
        case "running": return Theme.running
        default: return Theme.inkLight.opacity(0.35)
        }
    }

    private func passRateText(_ progress: RunProgress) -> String {
        guard progress.finished else { return "进行中" }
        guard let rate = progress.passRate else { return "—" }
        return "\(rate)%"
    }

    private func row(_ title: String, value: String, color: Color) -> some View {
        HStack {
            Text(title)
                .font(.footnote)
                .foregroundStyle(.secondary)
            Spacer(minLength: Theme.Spacing.base)
            Text(value)
                .font(.footnote.weight(.medium))
                .foregroundStyle(color)
                .monospacedDigit()
        }
        .accessibilityElement(children: .combine)
    }

    private func statusBadge(_ progress: RunProgress) -> some View {
        let (text, color): (String, Color) = {
            switch progress.status {
            case "queued": return ("排队中", Theme.warn)
            case "running": return ("执行中", Theme.running)
            case "passed": return ("已通过", Theme.pass)
            case "failed": return ("未通过", Theme.fail)
            case "error": return ("环境异常", Theme.fail)
            default: return (progress.status, .secondary)
            }
        }()
        return badge(text: text, color: color)
    }

    /// 状态徽标：批次级与逐条结果共用，避免两处各写一套配色后越走越偏
    private func badge(text: String, color: Color) -> some View {
        StatusBadge(text: text, color: color)
    }
}

#Preview {
    NavigationStack {
        RunDetailView(runID: 1, settings: AppSettings())
    }
}
