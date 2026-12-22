import Foundation
import Observation

/// 执行记录列表模型。
///
/// 轮询开关的核心条件（T2.4 DoD）
/// ---------------------------
/// **只有存在未结束记录时才轮询。**
/// 全部记录都是终态时，拉一次就停，之后不再产生任何请求——否则一个常年开着的
/// Tab 会每秒空打接口，既费电，也会把服务端日志刷满无意义的 200。
@MainActor
@Observable
final class RunListModel {
    enum State: Equatable {
        case idle
        case loading
        case loaded([RunSummary])
        case empty
        case failed(message: String, suggestion: String)
    }

    private(set) var state: State = .idle
    private(set) var total = 0
    /// 列表里是否存在未结束记录；决定是否继续轮询
    private(set) var hasActiveRun = false
    /// 已发出的列表请求次数，供测试断言"该停的时候真的停了"
    private(set) var requestCount = 0

    private let makeClient: () -> APIClient?
    private let interval: Duration
    private let pageSize: Int
    private var pollingTask: Task<Void, Never>?

    init(
        makeClient: @escaping () -> APIClient?,
        interval: Duration = Polling.runListInterval,
        pageSize: Int = 20
    ) {
        self.makeClient = makeClient
        self.interval = interval
        self.pageSize = pageSize
    }

    /// 首次加载并（按需）开始轮询。重复调用安全。
    func start() {
        guard pollingTask == nil else { return }
        pollingTask = Task { [weak self] in
            await self?.poll()
        }
    }

    func stop() {
        pollingTask?.cancel()
        pollingTask = nil
    }

    /// 下拉刷新：即使当前没有未结束记录，也要重新拉一次（可能有别人触发的执行）
    func refresh() async {
        stop()
        await load()
        // 拉完发现又有执行中记录，就把轮询接回去
        if hasActiveRun { start() }
    }

    private func poll() async {
        defer { pollingTask = nil }

        while !Task.isCancelled {
            await load()
            guard !Task.isCancelled else { return }

            if case .failed = state { return }
            // 没有未结束记录：直接退出循环，不再发任何请求
            guard hasActiveRun else { return }

            guard await Polling.sleep(for: interval) else { return }
        }
    }

    private func load() async {
        guard let client = makeClient() else {
            state = .failed(
                message: "服务地址格式不正确，无法获取执行记录",
                suggestion: "请到「设置」填写形如 http://127.0.0.1:8080 的地址"
            )
            return
        }

        // 首次进入才切骨架屏：轮询刷新时保留旧列表，避免每 2 秒闪一次
        if case .loaded = state {} else if case .idle = state {
            state = .loading
        }

        requestCount += 1
        do {
            let page: RunPage = try await client.send(
                "api/runs",
                query: ["page": "1", "page_size": String(pageSize)]
            )
            guard !Task.isCancelled else { return }

            total = page.total
            hasActiveRun = page.items.contains { !$0.finished }
            state = page.items.isEmpty ? .empty : .loaded(page.items)
        } catch let error as APIError {
            guard !Task.isCancelled else { return }
            hasActiveRun = false
            state = .failed(message: error.userMessage, suggestion: error.suggestion)
        } catch {
            guard !Task.isCancelled else { return }
            hasActiveRun = false
            state = .failed(
                message: "获取执行记录失败：\(error.localizedDescription)",
                suggestion: "请稍后重试；持续失败请检查服务端日志"
            )
        }
    }
}
