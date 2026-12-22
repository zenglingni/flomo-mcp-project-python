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
                        .font(.system(size: 34, weight: .semibold))
                        .monospacedDigit()
                    Text("/ \(progress.total)")
                        .font(.title3)
                        .foregroundStyle(.secondary)
                        .monospacedDigit()
                    Spacer(minLength: 0)
                    statusBadge(progress)
                }

                ProgressView(
                    value: Double(progress.done),
                    total: Double(max(progress.total, 1))
                )
                .tint(progress.finished ? Theme.ink : Theme.running)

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
            Section {
                // 不写内部里程碑代号：这行文案是给用户看的
                Text("逐条结果与差异分析正在接入，当前可在 Web 端执行记录里查看。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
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
        return Text(text)
            .font(.caption.weight(.semibold))
            .foregroundStyle(color)
            .padding(.horizontal, 8)
            .padding(.vertical, 3)
            .background(color.opacity(0.12), in: Capsule())
    }
}

#Preview {
    NavigationStack {
        RunDetailView(runID: 1, settings: AppSettings())
    }
}
