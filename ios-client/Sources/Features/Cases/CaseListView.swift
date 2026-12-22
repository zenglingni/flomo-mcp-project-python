import SwiftUI

/// 用例列表页（原型 P1 的五态：加载中 / 有数据 / 空 / 搜索无结果 / 加载失败）。
///
/// 依赖注入方式
/// -----------
/// 只传 `settings`，模型内部通过闭包**每次请求时**解析客户端。
/// 这样用户在设置页改完地址回到列表，下拉刷新就会打新地址；
/// 若在 `init` 里把地址解析成快照，改了地址仍连旧服务，表现为"设置显示已连接、列表是空的"。
struct CaseListView: View {
    @State private var model: CaseListModel
    /// 搜索框文本由视图持有：`CaseListModel` 只接收"已生效"的关键词，
    /// 输入过程中的每个字符不该进模型状态，否则无法区分"正在输入"和"已提交"。
    @State private var searchText = ""
    /// 当前打开的筛选面板；`nil` 表示无面板
    @State private var activeFilter: FilterField?
    /// 多选态：导航栏标题变成"已选 N 条"，右侧变成「全选」
    @State private var isSelecting = false
    /// 提交结果弹窗。模型层的 createdRun / runFailure 是数据，这里只负责弹窗
    @State private var runAlert: RunAlert?
    /// 要跳转的执行进度页；创建成功或 409「查看当前执行」时赋值
    @State private var openedRun: RunRoute?
    /// 真实模式确认面板
    @State private var showsModeConfirm = false

    private let settings: AppSettings

    init(settings: AppSettings) {
        self.settings = settings
        _model = State(initialValue: CaseListModel(makeClient: { settings.makeClient() }))
    }

    var body: some View {
        List {
            content
        }
        .listStyle(.insetGrouped)
        .scrollContentBackground(.hidden)
        .background(Theme.canvas)
        // 筛选胶囊固定在列表上方：滚动时不跟着走，随时能看到"当前生效了什么条件"
        .safeAreaInset(edge: .top, spacing: 0) {
            filterBar
        }
        .searchable(
            text: $searchText,
            placement: .navigationBarDrawer(displayMode: .always),
            prompt: "搜索名称或指令"
        )
        .onChange(of: searchText) { _, newValue in
            // 防抖在模型里做，这里只是把"输入变了"这件事转交出去
            model.search(newValue)
        }
        .refreshable { await model.load() }
        // 多选态底部常驻工具栏（原型 P1 多选态）
        .safeAreaInset(edge: .bottom, spacing: 0) {
            if isSelecting {
                selectionBar
            }
        }
        .navigationTitle(isSelecting ? "已选 \(model.selectedIDs.count) 条" : "用例")
        .navigationBarTitleDisplayMode(.large)
        .toolbar {
            ToolbarItem(placement: .topBarLeading) {
                Button(isSelecting ? "取消" : "选择") {
                    isSelecting.toggle()
                    model.clearSelection()
                }
                .accessibilityIdentifier("select-mode-toggle")
            }

            ToolbarItem(placement: .topBarTrailing) {
                if isSelecting {
                    Button("全选") { model.selectAllLoaded() }
                        .disabled(model.loadedItems.allSatisfy { !$0.enabled })
                } else {
                    // 显式刷新入口：下拉刷新只在列表顶部生效，用户滚到中间或底部时没有手势可用，
                    // 又不能要求他先滑回顶部。按钮在任何滚动位置都能点。
                    Button {
                        Task { await model.load() }
                    } label: {
                        if model.isRefreshing {
                            ProgressView()
                        } else {
                            Image(systemName: "arrow.clockwise")
                        }
                    }
                    .disabled(model.isRefreshing)
                    .accessibilityLabel("刷新用例列表")
                }
            }
        }
        .task {
            // 只在首次进入时自动加载：切 Tab 回来不重拉，否则每次都要闪一遍骨架屏
            if case .idle = model.state { await model.load() }
        }
        .onDisappear { model.cancelPending() }
        .sheet(isPresented: $showsModeConfirm) {
            ModeConfirmSheet(
                caseCount: model.selectedIDs.count,
                balance: model.balance,
                isLoadingBalance: model.isLoadingBalance,
                onStart: {
                    showsModeConfirm = false
                    Task { await model.submitRun() }
                },
                onUseOffline: {
                    model.setMode(.offline)
                    showsModeConfirm = false
                    Task { await model.submitRun() }
                }
            )
            .presentationDetents([.height(300)])
            .presentationDragIndicator(.visible)
        }
        .onChange(of: showsModeConfirm) { _, presented in
            // 打开面板即取一次余额：数字必须是这一刻的，不能用几秒前的缓存
            if presented {
                Task { await model.loadBalance() }
            }
        }
        .navigationDestination(item: $openedRun) { route in
            RunDetailView(runID: route.id, settings: settings)
        }
        .onChange(of: model.createdRun) { _, response in
            guard let response else { return }
            // 创建成功直接进进度页：弹窗要求用户再点一次才能看到进展，纯属多余一步
            openedRun = RunRoute(id: response.runID)
            model.acknowledgeCreatedRun()
            isSelecting = false
        }
        .onChange(of: model.runFailure) { _, failure in
            guard let failure else { return }
            var runID: Int?
            if case .showCurrentRun(let current) = failure.recovery { runID = current }
            runAlert = RunAlert(
                title: "执行创建失败",
                message: "\(failure.message)\n\(failure.suggestion)",
                runID: runID,
                canSwitchToOffline: failure.recovery == .switchToOffline
            )
        }
        .alert(
            runAlert?.title ?? "",
            isPresented: Binding(
                get: { runAlert != nil },
                set: { if !$0 { runAlert = nil } }
            ),
            presenting: runAlert
        ) { alert in
            if let runID = alert.runID {
                Button("查看当前执行") {
                    runAlert = nil
                    model.dismissRunFailure()
                    openedRun = RunRoute(id: runID)
                }
            }
            if alert.canSwitchToOffline {
                // 余额不足 / 未配 Key 的出路不是"重试一次真实模式"，
                // 而是"换一种不花钱的方式把测试跑完"
                Button("改用离线重试") {
                    runAlert = nil
                    model.dismissRunFailure()
                    model.setMode(.offline)
                    Task { await model.submitRun() }
                }
            }
            Button("知道了", role: .cancel) {
                runAlert = nil
                model.acknowledgeCreatedRun()
                model.dismissRunFailure()
            }
        } message: { alert in
            Text(alert.message)
        }
        .sheet(item: $activeFilter) { field in
            FilterSheet(
                title: field.title,
                options: field.options,
                current: field == .category ? model.category : model.level,
                onApply: { value in
                    // 只改当前这一维，另一维保持不变——两个筛选是叠加关系，不是互斥
                    let category = field == .category ? value : model.category
                    let level = field == .level ? value : model.level
                    Task { await model.applyFilters(category: category, level: level) }
                }
            )
            .presentationDetents([.medium])
            .presentationDragIndicator(.visible)
        }
    }

    // MARK: - 多选工具栏

    /// 底部工具栏：已选计数 + 执行按钮。
    ///
    /// 0 选中时按钮置灰并改文案「请先选择用例」——原型明确要求，
    /// 避免用户点了没反应还要猜原因。
    private var selectionBar: some View {
        VStack(spacing: 8) {
            HStack(spacing: Theme.Spacing.base) {
                Text("已选 \(model.selectedIDs.count) / \(model.total)")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .monospacedDigit()
                    .lineLimit(1)
                    .minimumScaleFactor(0.7)

                Spacer(minLength: 0)

                // 模式放在工具栏里而不是确认面板里：用户要在点执行之前就想清楚用哪种模式，
                // 面板里再选一次等于把决定推迟到最后一步，误触成本更高
                Picker("执行模式", selection: Binding(
                    get: { model.mode },
                    set: { model.setMode($0) }
                )) {
                    ForEach(CaseListModel.RunMode.allCases, id: \.self) { mode in
                        Text(mode.title).tag(mode)
                    }
                }
                .pickerStyle(.segmented)
                .frame(width: 132)
            }

            Button {
                if model.requiresModeConfirmation {
                    showsModeConfirm = true
                } else {
                    Task { await model.submitRun() }
                }
            } label: {
                Group {
                    if model.isSubmitting {
                        ProgressView().controlSize(.small)
                    } else {
                        Text(model.selectedIDs.isEmpty ? "请先选择用例" : "执行选中 (\(model.selectedIDs.count))")
                            .font(.subheadline.weight(.semibold))
                    }
                }
                .frame(maxWidth: .infinity)
            }
            .buttonStyle(.borderedProminent)
            .tint(Theme.inkFill)
            .controlSize(.large)
            .disabled(!model.canSubmit)
            .accessibilityIdentifier("submit-run")
        }
        .padding(.horizontal, Theme.Spacing.loose)
        .padding(.vertical, 10)
        .background(.regularMaterial)
        .overlay(alignment: .top) { Divider() }
    }

    // MARK: - 筛选

    /// 搜索框下方的一排胶囊（原型 P1）
    ///
    /// 用横向滚动而不是 HStack + Spacer：Dynamic Type 放大到 XXL 时三个胶囊会超出屏宽，
    /// 挤压会把"共 12 条"压成省略号，滚动则保证每个胶囊都完整可读。
    private var filterBar: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                FilterPill(
                    title: model.category ?? "类别",
                    isActive: model.category != nil,
                    onTap: { activeFilter = .category },
                    onClear: {
                        Task { await model.applyFilters(category: nil, level: model.level) }
                    }
                )

                FilterPill(
                    title: model.level.map { "级别 \($0)" } ?? "级别",
                    isActive: model.level != nil,
                    onTap: { activeFilter = .level },
                    onClear: {
                        Task { await model.applyFilters(category: model.category, level: nil) }
                    }
                )

                // 纯计数胶囊：不可点，让用户知道当前条件下有多少条。
                // 原型写的是「全部 12 条」，但筛选生效后它显示的是筛选后的条数，
                // 「全部」和筛选后的数字自相矛盾，因此统一写「共 N 条」。
                FilterPill(title: "共 \(model.total) 条", showsChevron: false)
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 6)
        }
        .background(Theme.canvas)
    }

    // MARK: - 五态

    @ViewBuilder
    private var content: some View {
        switch model.state {
        case .idle, .loading:
            ForEach(0..<6, id: \.self) { _ in
                SkeletonRow()
                    .listRowInsets(EdgeInsets())
                    .listRowSeparator(.hidden)
            }

        case .loaded(let items):
            ForEach(items) { item in
                if isSelecting {
                    // 不用 `.disabled`：它会把整行文字变灰，而原型要求停用行保持可读、
                    // 只用「已停用 · 不可选」说明原因。拦截交给模型的 toggleSelection
                    Button {
                        model.toggleSelection(item)
                    } label: {
                        CaseRowView(
                            item: item,
                            isSelecting: true,
                            isSelected: model.selectedIDs.contains(item.id)
                        )
                    }
                    .buttonStyle(.plain)
                    .listRowInsets(EdgeInsets())
                } else {
                    CaseRowView(item: item)
                        .listRowInsets(EdgeInsets())
                }
            }
            countFooter

        case .empty:
            emptyRow

        case .failed(let message, let suggestion):
            failedRow(message: message, suggestion: suggestion)
        }
    }

    /// 列表页脚：只报条数（A3 验收就比对这里的 N）。
    /// 不再写"下拉可刷新"——滚到底部时往下拖只会往回滚，用户会以为刷新坏了。
    private var countFooter: some View {
        Text("共 \(model.total) 条")
            .font(.caption2)
            .foregroundStyle(.secondary)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 8)
            .listRowInsets(EdgeInsets())
            .listRowSeparator(.hidden)
            .listRowBackground(Color.clear)
    }

    /// 空态分三种：真的没有用例、关键词搜不到、筛选筛掉了。
    ///
    /// 必须回显"当前生效的条件"（原型 P1 标注）：否则用户不知道是搜不到、
    /// 还是被筛选条件挡掉了，下一步动作会完全走错。
    private var emptyRow: some View {
        let hasFilters = model.category != nil || model.level != nil
        let hasKeyword = !model.appliedQuery.isEmpty
        let searching = hasFilters || hasKeyword

        return EmptyState(
            title: searching ? "没有匹配的用例" : "还没有用例",
            message: searching
                ? "当前 \(conditionText) 没有结果。可以换个条件，或清除后重试。"
                : "用例维护在 Web 端完成。请先在电脑上创建用例，再回到这里刷新。",
            actionTitle: hasFilters ? "清除筛选" : (searching ? "清除搜索" : "重新加载"),
            isPrimaryAction: !searching,
            action: {
                if hasFilters {
                    Task { await model.applyFilters(category: nil, level: nil) }
                } else if hasKeyword {
                    // 置空会触发 onChange → model.search("")，由模型侧统一发起一次请求
                    searchText = ""
                } else {
                    Task { await model.load() }
                }
            }
        )
        .frame(minHeight: 360)
        .listRowInsets(EdgeInsets())
        .listRowSeparator(.hidden)
        .listRowBackground(Color.clear)
    }

    /// 当前生效条件的可读描述，例如「关键词「量子计算」+ 级别 P1」
    private var conditionText: String {
        var parts: [String] = []
        if !model.appliedQuery.isEmpty { parts.append("关键词「\(model.appliedQuery)」") }
        if let category = model.category { parts.append("类别 \(category)") }
        if let level = model.level { parts.append("级别 \(level)") }
        return parts.joined(separator: " + ")
    }

    private func failedRow(message: String, suggestion: String) -> some View {
        EmptyState(
            title: "加载失败",
            message: "\(message)\n\(suggestion)",
            actionTitle: "重试",
            action: { Task { await model.load() } }
        )
        .frame(minHeight: 360)
        .listRowInsets(EdgeInsets())
        .listRowSeparator(.hidden)
        .listRowBackground(Color.clear)
    }
}

/// 提交结果的弹窗内容。
///
/// 用本地结构而不是直接绑模型状态：弹窗是瞬时的视图事件，
/// 模型只保存"创建成功了哪个 run / 失败了什么原因"这些可测事实。
private struct RunAlert: Identifiable {
    let id = UUID()
    let title: String
    let message: String
    /// 409 时带上"正在跑的那条"，让弹窗多一个「查看当前执行」出口
    var runID: Int?
    /// 余额不足 / 未配 Key：弹窗给「改用离线重试」
    var canSwitchToOffline: Bool = false
}

/// 导航目标：只带执行编号，进度页自己去拉数据
private struct RunRoute: Identifiable, Hashable {
    let id: Int
}

/// 两个筛选维度。用枚举而不是布尔开关：以后加"期望工具"筛选时，
/// 面板、标题、选项都在一处扩展，不会散成 `isCategorySheet` / `isLevelSheet` 一堆布尔。
private enum FilterField: String, Identifiable {
    case category
    case level

    var id: String { rawValue }

    var title: String {
        switch self {
        case .category: return "筛选 · 类别"
        case .level: return "筛选 · 级别"
        }
    }

    var options: [FilterOption] {
        switch self {
        case .category:
            return [FilterOption(value: nil, label: "全部")]
                + CaseFilterCatalog.categories.map { FilterOption(value: $0, label: $0) }
        case .level:
            return [
                FilterOption(value: nil, label: "全部"),
                FilterOption(value: "P0", label: "P0", note: "影响整体结论"),
                FilterOption(value: "P1", label: "P1"),
            ]
        }
    }
}

#Preview {
    NavigationStack {
        CaseListView(settings: AppSettings())
            .navigationTitle("用例")
    }
}
