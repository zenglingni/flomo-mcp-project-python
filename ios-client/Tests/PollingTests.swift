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
        StubURLProtocol.handler = { [self] _ in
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
        let countAtStop = counter.count
        try? await Task.sleep(for: .milliseconds(150))

        XCTAssertEqual(counter.count, countAtStop, "stop() 之后仍在请求")
    }

    /// 已是终态时再次 start()（例如从后台切回前台）不应重新轮询
    @MainActor
    func testStartAfterFinishedDoesNotPoll() async {
        let counter = Counter()
        StubURLProtocol.handler = { [self] _ in
            _ = counter.increment()
            return (http(200), progressJSON(done: 3, finished: true))
        }
        let model = RunDetailModel(runID: 3, makeClient: { [self] in client() }, interval: .milliseconds(10))

        model.start()
        try? await Task.sleep(for: .milliseconds(60))
        let countAtFinish = counter.count
        model.stop()
        model.start()
        try? await Task.sleep(for: .milliseconds(100))

        XCTAssertEqual(counter.count, countAtFinish, "终态后 start() 又发起了请求")
    }

    /// 请求失败不每秒刷错误：停在失败态，让用户看清原因后手动重试
    @MainActor
    func testFailureStopsPollingAndRetryWorks() async {
        let counter = Counter()
        StubURLProtocol.handler = { [self] _ in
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
