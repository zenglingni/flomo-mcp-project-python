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

    init(settings: AppSettings) {
        _model = State(initialValue: CaseListModel(makeClient: { settings.makeClient() }))
    }

    var body: some View {
        List {
            content
        }
        .listStyle(.insetGrouped)
        .scrollContentBackground(.hidden)
        .background(Theme.canvas)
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
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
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
        .task {
            // 只在首次进入时自动加载：切 Tab 回来不重拉，否则每次都要闪一遍骨架屏
            if case .idle = model.state { await model.load() }
        }
        .onDisappear { model.cancelPending() }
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
                CaseRowView(item: item)
                    .listRowInsets(EdgeInsets())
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

    /// 空态分两种：真的没有用例，还是当前关键词没搜到。
    /// 不区分的话，用户搜错关键词会以为"用例被删光了"。
    private var emptyRow: some View {
        let searching = !model.appliedQuery.isEmpty
        return EmptyState(
            title: searching ? "没有匹配的用例" : "还没有用例",
            message: searching
                ? "当前关键词「\(model.appliedQuery)」没有结果。可以换个关键词，或清除搜索。"
                : "用例维护在 Web 端完成。请先在电脑上创建用例，再回到这里刷新。",
            actionTitle: searching ? "清除搜索" : "重新加载",
            isPrimaryAction: !searching,
            action: {
                if searching {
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

#Preview {
    NavigationStack {
        CaseListView(settings: AppSettings())
            .navigationTitle("用例")
    }
}
