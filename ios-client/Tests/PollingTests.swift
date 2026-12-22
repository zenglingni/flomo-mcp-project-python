import XCTest
@testable import FlomoTest

/// T2.3：进度轮询的停止条件（A7）与进度解码口径。
///
/// 这里全部用毫秒级间隔，靠"等一小会儿再断言请求次数"来验证"停没停"，
/// 比 sleep 1 秒的写法快两个数量级，也能真实复现"终态后还在打接口"的回归。
final class PollingTests: XCTestCase {
    private var session: URLSession!

    /// 请求计数器：`URLProtocol` 的加载线程与主线程不同，必须加锁
    private final class Counter: @unchecked Sendable {
        private let lock = NSLock()
        private var value = 0

        /// 自增并返回自增后的值，用来决定第几次请求开始返回终态
        func increment() -> Int {
            lock.lock()
            defer { lock.unlock() }
            value += 1
            return value
        }

        var count: Int {
            lock.lock()
            defer { lock.unlock() }
            return value
        }
    }

    override func setUp() {
        super.setUp()
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [StubURLProtocol.self]
        session = URLSession(configuration: config)
        StubURLProtocol.handler = nil
    }

    override func tearDown() {
        StubURLProtocol.handler = nil
        session = nil
        super.tearDown()
    }

    private func client() -> APIClient {
        APIClient(baseURL: URL(string: "http://127.0.0.1:8080")!, session: session)
    }

    private func http(_ status: Int) -> HTTPURLResponse {
        HTTPURLResponse(
            url: URL(string: "http://127.0.0.1:8080/api/runs/3")!,
            statusCode: status,
            httpVersion: nil,
            headerFields: ["Content-Type": "application/json"]
        )!
    }

    /// 按服务端 `run_service.progress` 的字段造响应；`pass_rate` 未结束时必须是 null
    private func progressJSON(done: Int, total: Int = 3, finished: Bool) -> Data {
        let status = finished ? "passed" : "running"
        let passRate = finished ? "\(done * 100 / max(total, 1))" : "null"
        return Data("""
        {"id":3,"status":"\(status)","mode":"offline","total":\(total),"done":\(done),
         "passed":\(done),"failed":0,"elapsed_ms":1200,
         "current":{"case_id":"DE-02","name":"搜索未命中"},"error":null,
         "finished":\(finished),"pass_rate":\(passRate),"p0_failed":0,"current_case":"搜索未命中"}
        """.utf8)
    }

    /// 结果详情：1 条通过 + summary（指标带的数据源）
    private func resultsJSON() -> Data {
        Data("""
        {"summary":{"total":1,"passed":1,"failed":0,"p0_failed":0,"p0_failed_cases":[],
         "pass_rate":100,"elapsed_ms":1000,"mode":"offline","finished":true,"error":null},
         "results":[{"case_id":"DE-02","name":"搜索未命中","severity":"P1","status":"passed",
         "success":true,"latency_ms":1400,"steps":2,"kinds":[],"kind_labels":[]}]}
        """.utf8)
    }

    // MARK: - 真实模式确认（T2.2 DoD）

    /// 请求记录器：URLProtocol 在别的线程回调，读写都要加锁
    private final class Recorder: @unchecked Sendable {
        private let lock = NSLock()
        private var paths: [String] = []
        private var bodies: [[String: Any]?] = []

        func record(path: String, body: [String: Any]?) {
            lock.lock()
            defer { lock.unlock() }
            paths.append(path)
            bodies.append(body)
        }

        var count: Int {
            lock.lock()
            defer { lock.unlock() }
            return paths.count
        }

        var postPaths: [String] {
            lock.lock()
            defer { lock.unlock() }
            return paths
        }

        func lastBody() -> [String: Any]? {
            lock.lock()
            defer { lock.unlock() }
            return bodies.last ?? nil
        }
    }

    private func readBody(_ request: URLRequest) -> [String: Any]? {
        guard let stream = request.httpBodyStream else { return nil }
        stream.open()
        defer { stream.close() }
        var data = Data()
        var buffer = [UInt8](repeating: 0, count: 1024)
        while stream.hasBytesAvailable {
            let read = stream.read(&buffer, maxLength: 1024)
            if read <= 0 { break }
            data.append(contentsOf: buffer[0..<read])
        }
        return try? JSONSerialization.jsonObject(with: data) as? [String: Any]
    }

    /// DoD：离线模式绝不弹确认；只有真实模式需要
    @MainActor
    func testOfflineModeNeedsNoConfirmation() {
        let model = CaseListModel(makeClient: { nil }, debounceInterval: .zero)
        XCTAssertFalse(model.requiresModeConfirmation)

        model.setMode(.real)
        XCTAssertTrue(model.requiresModeConfirmation)

        model.setMode(.offline)
        XCTAssertFalse(model.requiresModeConfirmation)
    }

    /// 余额不足时面板主按钮必须禁用（别让用户点了再收 422）
    @MainActor
    func testBalanceBlockingDrivesSheetButtonState() async {
        StubURLProtocol.handler = { [self] request in
            if request.url?.path.hasSuffix("/api/balance") == true {
                return (http(200), Data(#"{"state":"insufficient","available":false,"total":"0.00","currency":"CNY","error":null,"blocks_execution":true}"#.utf8))
            }
            return (http(200), Data(#"{"items":[],"total":0,"page":1,"pages":1}"#.utf8))
        }
        let model = CaseListModel(makeClient: { [self] in client() }, debounceInterval: .zero)

        XCTAssertFalse(model.isBalanceBlocking, "还没查过余额时不应判定为拦截")
        await model.loadBalance()
        XCTAssertTrue(model.isBalanceBlocking)
        XCTAssertEqual(model.balance?.total, "0.00")
    }

    /// 真实模式提交时请求体必须是 mode=real；改用离线后必须是 offline
    @MainActor
    func testSubmitUsesSelectedMode() async {
        let recorder = Recorder()
        StubURLProtocol.handler = { [self] request in
            let path = request.url?.path ?? ""
            recorder.record(path: path, body: readBody(request))
            if path.hasSuffix("/api/balance") {
                return (http(200), Data(#"{"state":"ok","available":true,"total":"9.99","currency":"CNY","error":null,"blocks_execution":false}"#.utf8))
            }
            return (http(201), Data(#"{"run_id":41,"accepted":1,"mode":"real"}"#.utf8))
        }
        let model = CaseListModel(makeClient: { [self] in client() }, debounceInterval: .zero)
        model.toggleSelection(CaseBrief(
            id: "DE-01", name: "搜索命中", category: "核心功能", severity: "P0",
            expectedTools: ["search_note"], inputPreview: "搜索关键词「AI」", updatedAt: "2026-12-22 10:00:00", enabled: true
        ))

        model.setMode(.real)
        await model.submitRun()
        XCTAssertEqual(recorder.lastBody()?["mode"] as? String, "real")
        XCTAssertEqual(model.createdRun?.runID, 41)

        model.toggleSelection(CaseBrief(
            id: "DE-02", name: "搜索未命中", category: "边界场景", severity: "P1",
            expectedTools: ["search_note"], inputPreview: "搜索「zzz」", updatedAt: "2026-12-22 10:00:00", enabled: true
        ))
        model.setMode(.offline)
        await model.submitRun()
        XCTAssertEqual(recorder.lastBody()?["mode"] as? String, "offline")
    }

    // MARK: - 余额解码（设置页）

    /// 四种 state 都要能解：界面按 state 分支，解不出来就整块空白
    func testBalanceDecodesAllStates() throws {
        let payloads: [(String, String)] = [
            (#"{"state":"ok","available":true,"total":"12.34","currency":"CNY","error":null,"blocks_execution":false}"#, "ok"),
            (#"{"state":"insufficient","available":false,"total":"0.00","currency":"CNY","error":null,"blocks_execution":true}"#, "insufficient"),
            (#"{"state":"nokey","available":false,"total":"","currency":"","error":"未配置 DEEPSEEK_API_KEY","blocks_execution":true}"#, "nokey"),
            (#"{"state":"unknown","available":false,"total":"","currency":"","error":"ConnectError: timeout","blocks_execution":false}"#, "unknown"),
        ]

        for (json, expected) in payloads {
            let balance = try JSONDecoder().decode(Balance.self, from: Data(json.utf8))
            XCTAssertEqual(balance.state, expected)
        }

        let blocked = try JSONDecoder().decode(
            Balance.self,
            from: Data(#"{"state":"insufficient","available":false,"total":"0.00","currency":"CNY","error":null,"blocks_execution":true}"#.utf8)
        )
        XCTAssertTrue(blocked.blocksExecution)
    }

    // MARK: - 执行记录列表的轮询开关（T2.4 DoD）

    private func runListJSON(finished: Bool) -> Data {
        let status = finished ? "passed" : "running"
        let rate = finished ? "100" : "null"
        let started = #""2026-12-22 14:05:12""#
        return Data("""
        {"items":[{"id":27,"status":"\(status)","mode":"offline","total":2,"passed":1,"failed":0,
         "pass_rate":\(rate),"elapsed_ms":1200,"started_at":\(started),"finished":\(finished)}],
         "total":1,"page":1,"pages":1}
        """.utf8)
    }

    /// 全部终态时只拉一次，之后完全不发请求
    @MainActor
    func testRunListDoesNotPollWhenNothingActive() async {
        let counter = Counter()
        StubURLProtocol.handler = { [self] _ in
            _ = counter.increment()
            return (http(200), runListJSON(finished: true))
        }
        let model = RunListModel(
            makeClient: { [self] in client() },
            interval: .milliseconds(10)
        )

        model.start()
        try? await Task.sleep(for: .milliseconds(200))

        XCTAssertEqual(counter.count, 1, "没有执行中记录时仍在轮询，实际发了 \(counter.count) 次")
        XCTAssertEqual(model.requestCount, 1)
        XCTAssertFalse(model.hasActiveRun)
    }

    /// 有执行中记录时持续轮询，一旦转终态立刻停
    @MainActor
    func testRunListPollsUntilTerminalThenStops() async {
        let counter = Counter()
        StubURLProtocol.handler = { [self] _ in
            let n = counter.increment()
            return (http(200), runListJSON(finished: n >= 3))
        }
        let model = RunListModel(
            makeClient: { [self] in client() },
            interval: .milliseconds(10)
        )

        model.start()
        try? await Task.sleep(for: .milliseconds(300))

        XCTAssertEqual(counter.count, 3, "应在第 3 次拿到终态后停止，实际 \(counter.count) 次")
        XCTAssertFalse(model.hasActiveRun)
    }

    /// 空列表进空态，且不轮询
    @MainActor
    func testRunListEmptyStateStopsPolling() async {
        let counter = Counter()
        StubURLProtocol.handler = { [self] _ in
            _ = counter.increment()
            return (http(200), Data(#"{"items":[],"total":0,"page":1,"pages":1}"#.utf8))
        }
        let model = RunListModel(
            makeClient: { [self] in client() },
            interval: .milliseconds(10)
        )

        model.start()
        try? await Task.sleep(for: .milliseconds(150))

        XCTAssertEqual(model.state, .empty)
        XCTAssertEqual(counter.count, 1)
    }

    // MARK: - 结果解码

    /// 真实失败样本（run 27 / DE-07）：期望 delete_note 未调用 + 没有最终回答 + 轨迹为空
    func testFailedResultDecodesDiffsAndTrace() throws {
        let data = Data("""
        {"summary":{"total":1,"passed":0,"failed":1,"p0_failed":0,"p0_failed_cases":[],
         "pass_rate":0,"elapsed_ms":2100,"mode":"offline","finished":true,"error":null},
         "results":[{"case_id":"DE-07","name":"删除指定笔记","severity":"P1","status":"failed",
         "success":false,"latency_ms":2100,"steps":3,"answer":null,
         "expected_tools":["delete_note"],
         "diffs":[{"expected":"delete_note","actual":null,"kind":"missing"}],
         "trace":[{"step":1,"tool":"search_note","arguments":"{}","ok":true}],
         "kinds":["missing","no_answer"],"kind_labels":["缺失","没有最终回答"],
         "suggestion":"没有产生最终回答。可能原因：服务启动失败。","stdout":"日志行1\\n日志行2"}]}
        """.utf8)

        let decoded = try JSONDecoder().decode(RunResults.self, from: data)
        let item = try XCTUnwrap(decoded.results.first)

        XCTAssertEqual(item.expectedTools, ["delete_note"])
        XCTAssertEqual(item.diffs.first?.kind, "missing")
        XCTAssertEqual(item.diffs.first?.expected, "delete_note")
        XCTAssertNil(item.diffs.first?.actual)
        XCTAssertEqual(item.trace.first?.tool, "search_note")
        XCTAssertEqual(item.trace.first?.ok, true)
        XCTAssertNil(item.answer, "answer 为 null 表示没有产出最终回答")
        XCTAssertEqual(item.kindLabels, ["缺失", "没有最终回答"])
        XCTAssertEqual(item.stdout?.split(separator: "\n").count, 2)
    }

    /// 早期记录没有 diffs / trace / expected_tools 落库：必须降级为空数组，不能整页崩
    func testLegacyResultWithoutOptionalFieldsDecodes() throws {
        let data = Data("""
        {"summary":{"total":1,"passed":1,"failed":0,"p0_failed":0,"p0_failed_cases":[],
         "pass_rate":100,"elapsed_ms":900,"mode":"offline","finished":true,"error":null},
         "results":[{"case_id":"DE-01","name":"搜索命中","severity":"P0","status":"passed","success":true}]}
        """.utf8)

        let decoded = try JSONDecoder().decode(RunResults.self, from: data)
        let item = try XCTUnwrap(decoded.results.first)

        XCTAssertTrue(item.expectedTools.isEmpty)
        XCTAssertTrue(item.diffs.isEmpty)
        XCTAssertTrue(item.trace.isEmpty)
        XCTAssertEqual(item.steps, 0, "缺 steps 时按 0 处理")
        XCTAssertNil(item.answer)
    }

    /// 指标带的数据源：P0 失败计数 + 中文标签（不暴露 `missing` 这类内部代号）
    func testResultsDecodeFailedItemAndKindLabels() throws {
        let data = Data("""
        {"summary":{"total":2,"passed":1,"failed":1,"p0_failed":1,"p0_failed_cases":["DE-05"],
         "pass_rate":92,"elapsed_ms":11300,"mode":"offline","finished":true,"error":null},
         "results":[{"case_id":"DE-05","name":"搜索命中 · 多关键词","severity":"P0","status":"failed",
         "success":false,"latency_ms":2600,"steps":3,"kinds":["missing"],
         "kind_labels":["缺少 1 个工具"]}]}
        """.utf8)

        let decoded = try JSONDecoder().decode(RunResults.self, from: data)

        XCTAssertEqual(decoded.summary.passRate, 92)
        XCTAssertEqual(decoded.summary.p0Failed, 1)
        XCTAssertEqual(decoded.summary.p0FailedCases, ["DE-05"])
        XCTAssertEqual(decoded.summary.elapsedMS, 11300)
        let item = try XCTUnwrap(decoded.results.first)
        XCTAssertEqual(item.caseID, "DE-05")
        XCTAssertFalse(item.success)
        XCTAssertEqual(item.latencyMS, 2600)
        XCTAssertEqual(item.kindLabels, ["缺少 1 个工具"])
    }

    // MARK: - 解码口径

    @MainActor
    func testProgressDecodesRunningWithoutPassRate() async {
        StubURLProtocol.handler = { [self] _ in
            (http(200), progressJSON(done: 1, finished: false))
        }
        let model = RunDetailModel(runID: 3, makeClient: { [self] in client() }, interval: .milliseconds(10))
        model.start()
        try? await Task.sleep(for: .milliseconds(60))
        model.stop()

        let progress = try? XCTUnwrap(model.progress)
        XCTAssertEqual(progress?.done, 1)
        XCTAssertEqual(progress?.total, 3)
        // 未结束时通过率必须是"没有"，不能解码成 0 让页面显示 0%
        XCTAssertNil(progress?.passRate)
        XCTAssertEqual(progress?.current?.name, "搜索未命中")
        XCTAssertFalse(model.isFinished)
    }

    // MARK: - 停止条件（A7）

    /// 拿到终态后必须立刻停，不再发第三次请求
    @MainActor
    func testPollingStopsOnceFinished() async throws {
        let counter = Counter()
        StubURLProtocol.handler = { [self] request in
            // 只有进度接口计数：终态后还会拉一次 /results，混在一起就分不清"轮询停没停"
            if request.url?.path.hasSuffix("/results") == true {
                return (http(200), resultsJSON())
            }
            let n = counter.increment()
            return (http(200), progressJSON(done: n >= 2 ? 3 : 1, finished: n >= 2))
        }
        let model = RunDetailModel(runID: 3, makeClient: { [self] in client() }, interval: .milliseconds(10))

        model.start()
        try? await Task.sleep(for: .milliseconds(300))

        XCTAssertTrue(model.isFinished)
        XCTAssertEqual(model.requestCount, 2, "终态后仍在请求，实际发了 \(model.requestCount) 次")
        XCTAssertEqual(counter.count, 2)
    }

    /// 页面消失 / 进后台时调 stop()，之后不得再有请求
    @MainActor
    func testStopHaltsFurtherRequests() async {
        let counter = Counter()
        StubURLProtocol.handler = { [self] _ in
            _ = counter.increment()
            return (http(200), progressJSON(done: 1, finished: false))
        }
        let model = RunDetailModel(runID: 3, makeClient: { [self] in client() }, interval: .milliseconds(10))

        model.start()
        try? await Task.sleep(for: .milliseconds(80))
        model.stop()
        // 先等一拍：取消只能阻止"下一次"，已经在路上的请求仍会落地并被计数
        try? await Task.sleep(for: .milliseconds(40))
        let countAtStop = counter.count
        try? await Task.sleep(for: .milliseconds(150))

        XCTAssertEqual(counter.count, countAtStop, "stop() 之后仍在请求")
    }

    /// 已是终态时再次 start()（例如从后台切回前台）不应重新轮询进度
    @MainActor
    func testStartAfterFinishedDoesNotPoll() async {
        StubURLProtocol.handler = { [self] request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/results") { return (http(200), resultsJSON()) }
            return (http(200), progressJSON(done: 3, finished: true))
        }
        let model = RunDetailModel(runID: 3, makeClient: { [self] in client() }, interval: .milliseconds(10))

        model.start()
        try? await Task.sleep(for: .milliseconds(80))
        let progressCount = model.requestCount
        model.stop()
        model.start()
        try? await Task.sleep(for: .milliseconds(80))

        XCTAssertEqual(model.requestCount, progressCount, "终态后 start() 又重新轮询了进度")
        XCTAssertNil(model.resultsFailure, "已拉过结果时 start() 不应重复请求")
    }

    /// 终态后只拉一次结果；结果和进度是两个接口，不能混着轮询
    @MainActor
    func testFinishedTriggersResultsOnce() async {
        let resultsCounter = Counter()
        StubURLProtocol.handler = { [self] request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/results") {
                _ = resultsCounter.increment()
                return (http(200), resultsJSON())
            }
            return (http(200), progressJSON(done: 3, finished: true))
        }
        let model = RunDetailModel(runID: 3, makeClient: { [self] in client() }, interval: .milliseconds(10))

        model.start()
        try? await Task.sleep(for: .milliseconds(250))

        XCTAssertEqual(model.requestCount, 1, "终态后不应继续轮询进度")
        XCTAssertEqual(model.resultsRequestCount, 1, "结果应只拉一次")
        XCTAssertEqual(resultsCounter.count, 1)
        XCTAssertEqual(model.results?.summary.passRate, 100)
        XCTAssertEqual(model.results?.results.first?.caseID, "DE-02")
    }

    /// 请求失败不每秒刷错误：停在失败态，让用户看清原因后手动重试
    @MainActor
    func testFailureStopsPollingAndRetryWorks() async {
        let counter = Counter()
        StubURLProtocol.handler = { [self] request in
            if request.url?.path.hasSuffix("/results") == true {
                return (http(200), resultsJSON())
            }
            let n = counter.increment()
            if n == 1 {
                return (http(404), Data(#"{"error":"执行记录不存在","code":"run_not_found"}"#.utf8))
            }
            return (http(200), progressJSON(done: 3, finished: true))
        }
        let model = RunDetailModel(runID: 3, makeClient: { [self] in client() }, interval: .milliseconds(10))

        model.start()
        try? await Task.sleep(for: .milliseconds(120))

        guard case .failed(let message, _) = model.state else {
            return XCTFail("应当是 .failed，实际 \(model.state)")
        }
        XCTAssertTrue(message.contains("不存在"))
        XCTAssertEqual(counter.count, 1, "失败后不应继续轮询")

        model.retry()
        try? await Task.sleep(for: .milliseconds(120))

        XCTAssertTrue(model.isFinished, "重试后应拿到终态")
        XCTAssertEqual(counter.count, 2)
    }
}
