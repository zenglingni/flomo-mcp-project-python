import Foundation
import Observation

/// 执行进度页的模型：拉一次进度，然后按 1 秒节奏轮询，直到终态。
///
/// 停止条件（对应 A7）
/// ----------------
/// 1. `finished == true` —— 终态立刻停，绝不多打一次；
/// 2. 页面消失 / 进后台 —— 视图显式调 ``stop()``；
/// 3. 任务被取消 —— 循环里用可取消的睡眠，取消即退出。
///
/// 三者缺一，就会出现"已经退到后台还在每秒打接口"这种既费电又难看日志的行为。
@MainActor
@Observable
final class RunDetailModel {
    enum State: Equatable {
        case loading
        case loaded(RunProgress)
        case failed(message: String, suggestion: String)
    }

    private(set) var state: State = .loading
    /// 已发出的进度请求次数。只服务于测试与排障，不参与 UI。
    private(set) var requestCount = 0

    let runID: Int

    private let makeClient: () -> APIClient?
    private let interval: Duration
    private var pollingTask: Task<Void, Never>?

    /// - Parameter interval: 轮询间隔，默认 1 秒；单测传几毫秒以缩短耗时
    init(
        runID: Int,
        makeClient: @escaping () -> APIClient?,
        interval: Duration = Polling.progressInterval
    ) {
        self.runID = runID
        self.makeClient = makeClient
        self.interval = interval
    }

    var progress: RunProgress? {
        if case .loaded(let progress) = state { return progress }
        return nil
    }

    /// 已到终态（含环境异常），视图据此收起"进行中"相关的展示
    var isFinished: Bool { progress?.finished == true }

    /// 开始（或恢复）轮询。重复调用安全：已在跑时不重复起任务。
    func start() {
        guard pollingTask == nil else { return }
        // 已经是终态就别再起轮询——从后台切回前台时最容易犯这个错
        if isFinished { return }
        pollingTask = Task { [weak self] in
            await self?.poll()
        }
    }

    /// 停止轮询。离开页面、进后台、视图消失时调用。
    func stop() {
        pollingTask?.cancel()
        pollingTask = nil
    }

    /// 失败后手动重试：清掉失败态再起轮询
    func retry() {
        stop()
        state = .loading
        start()
    }

    private func poll() async {
        defer { pollingTask = nil }

        while !Task.isCancelled {
            await refresh()
            guard !Task.isCancelled else { return }

            // 拿到终态就退出：这里 return 而不是 continue，是 A7 的关键
            if isFinished { return }
            // 请求失败也停：与其每秒刷一条错误，不如让用户看清一次原因再点重试
            if case .failed = state { return }

            guard await Polling.sleep(for: interval) else { return }
        }
    }

    private func refresh() async {
        guard let client = makeClient() else {
            state = .failed(
                message: "服务地址格式不正确，无法获取执行进度",
                suggestion: "请到「设置」填写形如 http://127.0.0.1:8080 的地址"
            )
            return
        }

        requestCount += 1
        do {
            let progress: RunProgress = try await client.send("api/runs/\(runID)")
            guard !Task.isCancelled else { return }
            state = .loaded(progress)
        } catch let error as APIError {
            guard !Task.isCancelled else { return }
            state = .failed(message: error.userMessage, suggestion: error.suggestion)
        } catch {
            guard !Task.isCancelled else { return }
            state = .failed(
                message: "获取执行进度失败：\(error.localizedDescription)",
                suggestion: "请稍后重试；持续失败请检查服务端日志"
            )
        }
    }
}
