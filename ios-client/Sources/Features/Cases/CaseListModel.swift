import Foundation
import Observation

/// 用例列表的状态机与请求编排。
///
/// 职责边界
/// --------
/// - 只回答"现在处于什么状态、要请求哪份数据"，不持有任何视图；
/// - 视图只调三个动作：``load()``（首次进入/下拉刷新/失败重试）、``search(_:)``（输入变化）、
///   ``cancelPending()``（离开页面）；
/// - 搜索词不落 `UserDefaults`，不进 `AppSettings`：它是页面级瞬时状态，持久化只会让下次进入莫名带着旧筛选。
///
/// 为什么需要 `generation` 令牌
/// --------------------------
/// 防抖只能减少请求数，不能保证响应顺序。用户快速改关键词时，前一次请求完全可能后到，
/// 用旧结果覆盖新结果会让列表"莫名跳回上一次搜索结果"，且本地几乎复现不出来。
/// 每次请求发出时领一个自增令牌，回来对不上就整包丢弃。
@MainActor
@Observable
final class CaseListModel {

    /// 列表状态。
    ///
    /// `empty` 与 `loaded([])` 分开：前者要渲染"还没有用例"的引导，后者是逻辑上不该出现的情况，
    /// 合并成一个状态会让视图无法区分"该给引导"还是"该报 bug"。
    enum State: Equatable {
        case idle
        case loading
        case loaded([CaseBrief])
        case empty
        case failed(message: String, suggestion: String)
    }

    private(set) var state: State = .idle
    /// 服务端返回的全量条数，用于"共 N 条"以及验收时与接口 `total` 比对
    private(set) var total = 0
    /// 总页数；T1.1 只取第一页，保留该值供后续加载更多
    private(set) var pages = 1
    /// 静默刷新中：已有数据时的重新加载不清空列表，导航栏按钮据此显示转圈
    private(set) var isRefreshing = false
    /// 类别筛选；`nil` 表示不限
    private(set) var category: String?
    /// 级别筛选；`nil` 表示不限
    private(set) var level: String?
    /// 当前**已生效**的搜索词（不包含还在防抖中的输入），供视图判断"空态是不是搜索无结果"
    private(set) var appliedQuery = ""

    private let makeClient: () -> APIClient?
    private let debounceInterval: Duration
    private let pageSize: Int

    /// 防抖待发任务：新输入到来时取消上一个
    private var pendingSearch: Task<Void, Never>?
    /// 请求令牌，用于丢弃过期响应
    private var generation = 0

    /// - Parameters:
    ///   - makeClient: **每次请求时**解析客户端，而不是初始化时拿一个快照。
    ///     用户在设置页改了地址后回到列表，下一次加载会自动用新地址；
    ///     若持有初始化时的快照，改了地址仍然打旧服务，表现为"设置显示已连接、列表是空的"。
    ///     地址非法时返回 `nil`，此时 ``load()`` 直接进失败态而不是静默空列表。
    ///   - debounceInterval: 防抖窗口，默认 300ms；单测传 `.zero` 或几毫秒以缩短耗时
    ///   - pageSize: 每页条数，默认与服务端 `PAGE_SIZE` 一致（50）
    init(makeClient: @escaping () -> APIClient?, debounceInterval: Duration = .milliseconds(300), pageSize: Int = 50) {
        self.makeClient = makeClient
        self.debounceInterval = debounceInterval
        self.pageSize = pageSize
    }

    // MARK: - 对外动作

    /// 立即加载第一页。用于首次进入、下拉刷新、导航栏刷新按钮、失败后重试。
    ///
    /// 同一个关键词的重复加载视为"刷新"：保留当前列表，只更新数据；
    /// 换了关键词才清空并出骨架屏——否则每次刷新都要闪一遍骨架，观感像卡了一下。
    func load() async {
        pendingSearch?.cancel()
        pendingSearch = nil
        await fetch(query: appliedQuery)
    }

    /// 输入变化：防抖后加载。连续输入期间每次都会取消上一个待发任务，只保留最后一次。
    func search(_ text: String) {
        pendingSearch?.cancel()
        selectedIDs = []
        pendingSearch = Task { [weak self] in
            guard let self else { return }
            do {
                try await Task.sleep(for: self.debounceInterval)
            } catch {
                // 被新输入取消：正常路径，不是错误。保持当前展示不动，等新词防抖结束
                return
            }
            await self.fetch(query: text)
        }
    }

    /// 应用类别/级别筛选。`nil` 表示不限，两者可任意组合，并与当前关键词叠加。
    ///
    /// 走的是"同关键词重载"路径，因此列表不会闪骨架屏：改筛选时旧结果先留在屏上，
    /// 新结果回来直接替换，观感更接近原生筛选而不是"重新进页面"。
    func applyFilters(category: String?, level: String?) async {
        self.category = category
        self.level = level
        // 条件一变，之前勾的用例可能已经不在列表里；保留勾选会让用户提交出一批
        // "看不见的用例"，执行记录的条数和屏幕上对不上
        selectedIDs = []
        await fetch(query: appliedQuery)
    }

    /// 离开页面时调用：停掉还没发出去的搜索，避免"人已经走了还在改状态"。
    ///
    /// 已在飞行中的请求不在此处取消——它由 ``generation`` 令牌兜底，
    /// 结果回来时恰好可能已经换了页面，丢弃比取消更省事。
    func cancelPending() {
        pendingSearch?.cancel()
        pendingSearch = nil
    }

    // MARK: - 多选与创建执行

    /// 执行模式。真实模式有 token 成本，所以必须经过确认面板（T2.2）。
    enum RunMode: String, CaseIterable {
        case offline
        case real

        var title: String {
            switch self {
            case .offline: return "离线"
            case .real: return "真实"
            }
        }
    }

    /// 已勾选的用例编号
    private(set) var selectedIDs: Set<String> = []
    /// 当前模式；默认离线（零成本，且服务端 402 风险最低）
    private(set) var mode: RunMode = .offline
    /// 真实模式确认面板要显示的余额
    private(set) var balance: Balance?
    /// 余额查询中：面板据此显示"正在查询"而不是"未知"
    private(set) var isLoadingBalance = false
    /// 提交中：按钮转圈并禁用，避免连点产生多个执行（服务端 409 只是兜底，不该让用户撞上）
    private(set) var isSubmitting = false
    /// 创建成功的执行；T2.3 接入进度页后改为据此跳转
    private(set) var createdRun: CreateRunResponse?
    /// 创建失败的提示，含界面该给的出路
    private(set) var runFailure: RunFailure?

    /// 创建失败的展示结构：文案两段 + 界面动作，三者必须一起给，
    /// 否则视图又要在页面里按错误码散落字符串比较。
    struct RunFailure: Equatable {
        let message: String
        let suggestion: String
        let recovery: APIError.RunRecovery
    }

    /// 0 选中或提交中都不允许提交（原型：0 选中时主按钮置灰）
    var canSubmit: Bool { !selectedIDs.isEmpty && !isSubmitting }

    /// 是否要先弹真实模式确认面板。
    ///
    /// **离线模式绝不弹**：零成本的操作不该多一次点击（T2.2 DoD）。
    var requiresModeConfirmation: Bool { mode == .real }

    /// 余额是否已被服务端判定为"确定性拦截"（不足或未配 Key）。
    /// 面板据此禁用主按钮——让用户点了再收到 422 是最差的体验。
    var isBalanceBlocking: Bool { balance?.blocksExecution == true }

    func setMode(_ mode: RunMode) {
        self.mode = mode
    }

    /// 查一次余额（设置页看的是同一个接口，这里 force 保证面板数字新鲜）
    func loadBalance() async {
        guard let client = makeClient() else { return }
        isLoadingBalance = true
        defer { isLoadingBalance = false }
        balance = try? await client.send("api/balance", query: ["force": "true"])
    }

    /// 勾选/取消。**停用用例不可勾选**：它能被看到，但不能被执行，
    /// 允许勾选等于让用户在提交后才收到"用例已停用"的错误。
    func toggleSelection(_ item: CaseBrief) {
        guard item.enabled else { return }
        if selectedIDs.contains(item.id) {
            selectedIDs.remove(item.id)
        } else {
            selectedIDs.insert(item.id)
        }
    }

    func clearSelection() {
        selectedIDs = []
    }

    /// 当前已加载的用例；非 `loaded` 状态返回空数组，供「全选」与行渲染使用
    var loadedItems: [CaseBrief] {
        if case .loaded(let items) = state { return items }
        return []
    }

    /// 全选当前列表里**已启用**的用例。停用的不进来，理由同 ``toggleSelection(_:)``。
    func selectAllLoaded() {
        selectedIDs = Set(loadedItems.filter(\.enabled).map(\.id))
    }

    func dismissRunFailure() {
        runFailure = nil
    }

    /// 提交执行（模式取当前选择）。
    ///
    /// 真实模式的确认面板由视图负责弹出，模型不拦——模型只负责"按当前模式发出去"，
    /// 确认是交互问题，塞进模型会让它同时承担 UI 职责，也不好测。
    func submitRun() async {
        guard !selectedIDs.isEmpty, !isSubmitting else { return }
        guard let client = makeClient() else {
            runFailure = RunFailure(
                message: "服务地址格式不正确，无法创建执行",
                suggestion: "请到「设置」填写形如 http://127.0.0.1:8080 的地址",
                recovery: .retry
            )
            return
        }

        isSubmitting = true
        defer { isSubmitting = false }

        do {
            let response: CreateRunResponse = try await client.post(
                "api/runs",
                body: CreateRunRequest(caseIDs: selectedIDs.sorted(), mode: mode.rawValue)
            )
            createdRun = response
            // 成功后清空勾选：执行已提交，继续保留勾选会让用户以为还能再提交一次
            selectedIDs = []
        } catch let error as APIError {
            var message = error.userMessage
            // 409 时把"正在跑的那条"编号直接写进文案：T2.3 之前没有跳转入口，
            // 至少要让用户知道去执行记录里看哪一条
            if case .showCurrentRun(let runID) = error.runRecovery, let runID {
                message += "（当前执行 #\(runID)）"
            }
            runFailure = RunFailure(
                message: message,
                suggestion: error.suggestion,
                recovery: error.runRecovery
            )
        } catch {
            runFailure = RunFailure(
                message: "创建执行失败：\(error.localizedDescription)",
                suggestion: "请稍后重试；持续失败请检查服务端日志",
                recovery: .retry
            )
        }
    }

    /// 提交成功提示消费掉后调用，避免同一提示重复弹出
    func acknowledgeCreatedRun() {
        createdRun = nil
    }

    // MARK: - 请求

    private func fetch(query: String) async {
        guard let client = makeClient() else {
            state = .failed(
                message: "服务地址格式不正确，无法加载用例",
                suggestion: "请到「设置」填写形如 http://127.0.0.1:8080 的地址"
            )
            return
        }

        generation += 1
        let token = generation

        // 已有数据 + 同一个关键词 = 刷新：保留旧列表
        var showingData = false
        if case .loaded = state { showingData = true }
        let isRefresh = showingData && query == appliedQuery

        if isRefresh {
            isRefreshing = true
        } else {
            state = .loading
        }

        // 空搜索词也照常发送：服务端把空串等价于"不筛选"，客户端不必自己分支。
        // 筛选条件不同：为空时**不发送该参数**，避免服务端把空串当成一个真实的筛选值。
        var params = ["q": query, "page": "1", "page_size": String(pageSize)]
        if let category, !category.isEmpty { params["category"] = category }
        if let level, !level.isEmpty { params["level"] = level }

        do {
            let page: CasePage = try await client.send("api/cases", query: params)
            guard token == generation else { return }
            isRefreshing = false
            appliedQuery = query
            total = page.total
            pages = page.pages
            state = page.items.isEmpty ? .empty : .loaded(page.items)
        } catch let error as APIError {
            guard token == generation else { return }
            isRefreshing = false
            state = .failed(message: error.userMessage, suggestion: error.suggestion)
        } catch {
            guard token == generation else { return }
            isRefreshing = false
            state = .failed(
                message: "加载用例失败：\(error.localizedDescription)",
                suggestion: "请稍后重试；持续失败请检查服务端日志"
            )
        }
    }
}
