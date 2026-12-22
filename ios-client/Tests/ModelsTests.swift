import XCTest
@testable import FlomoTest

/// T1.1：用例数据模型与列表请求状态机。
///
/// 全部走 `URLProtocol` 桩（复用 `APIClientTests.swift` 里的 `StubURLProtocol`），
/// 除显式开启的联调用例外不碰真网络，避免单测受服务启停影响。
final class ModelsTests: XCTestCase {
    private var session: URLSession!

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

    // MARK: - 夹具

    /// 请求记录器：`URLProtocol` 的加载线程与测试主线程不同，必须加锁，
    /// 否则断言的 `count` 可能是撕裂读到的中间值。
    private final class RequestLog: @unchecked Sendable {
        private let lock = NSLock()
        private var requests: [URLRequest] = []

        func append(_ request: URLRequest) {
            lock.lock()
            requests.append(request)
            lock.unlock()
        }

        var all: [URLRequest] {
            lock.lock()
            defer { lock.unlock() }
            return requests
        }

        var count: Int { all.count }

        /// 取第 `index` 个请求的查询串（原始百分号编码形式）
        func query(at index: Int) -> String {
            all[index].url?.query ?? ""
        }

        /// 取第 `index` 个请求的 JSON 请求体。
        ///
        /// `URLSession` 会把 body 转成 stream，`URLProtocol` 里 `httpBody` 通常是 nil，
        /// 必须读 `httpBodyStream`，否则断言"提交了什么"永远是空。
        func bodyJSON(at index: Int) -> [String: Any]? {
            guard let stream = all[index].httpBodyStream else { return nil }
            stream.open()
            defer { stream.close() }

            var data = Data()
            let bufferSize = 1024
            var buffer = [UInt8](repeating: 0, count: bufferSize)
            while stream.hasBytesAvailable {
                let read = stream.read(&buffer, maxLength: bufferSize)
                if read <= 0 { break }
                data.append(contentsOf: buffer[0..<read])
            }
            return try? JSONSerialization.jsonObject(with: data) as? [String: Any]
        }


        /// 取第 `index` 个请求的查询参数。
        ///
        /// 断言里写解码后的中文，而不是百分号编码串——后者一改断言就跟实现绑死，读起来也不知道在验什么。
        func queryItems(at index: Int) -> [String: String] {
            guard let url = all[index].url,
                  let components = URLComponents(url: url, resolvingAgainstBaseURL: false),
                  let items = components.queryItems
            else { return [:] }
            return Dictionary(uniqueKeysWithValues: items.map { ($0.name, $0.value ?? "") })
        }
    }

    private func client() -> APIClient {
        APIClient(baseURL: URL(string: "http://127.0.0.1:8080")!, session: session)
    }

    private func http(_ status: Int) -> HTTPURLResponse {
        HTTPURLResponse(
            url: URL(string: "http://127.0.0.1:8080/api/cases")!,
            statusCode: status,
            httpVersion: nil,
            headerFields: ["Content-Type": "application/json"]
        )!
    }

    /// 造一条契约形状的条目 JSON；只有需要覆盖的字段才通过参数改
    private func item(
        id: String = "DE-01",
        preview: String = "搜索关键词「AI」的笔记",
        enabled: Bool = true
    ) -> String {
        """
        {"id":"\(id)","name":"搜索命中","category":"核心功能","severity":"P0",
         "expected_tools":["search_note","read_note"],"input_preview":"\(preview)",
         "updated_at":"2026-12-22 10:00:00","enabled":\(enabled)}
        """
    }

    private func pageJSON(items: [String], total: Int, page: Int = 1, pages: Int = 1) -> Data {
        Data("""
        {"items":[\(items.joined(separator: ","))],"total":\(total),"page":\(page),"pages":\(pages)}
        """.utf8)
    }

    // MARK: - 解码

    /// 契约字段全部为 snake_case，模型是 camelCase，映射错一个就会出现"页面字段为空"
    @MainActor
    func testDecodesSnakeCaseContract() async throws {
        StubURLProtocol.handler = { [self] _ in
            (http(200), pageJSON(items: [item()], total: 12, page: 1, pages: 6))
        }

        let page: CasePage = try await client().send("api/cases")

        XCTAssertEqual(page.total, 12)
        XCTAssertEqual(page.page, 1)
        XCTAssertEqual(page.pages, 6)
        let first = try XCTUnwrap(page.items.first)
        XCTAssertEqual(first.id, "DE-01")
        XCTAssertEqual(first.name, "搜索命中")
        XCTAssertEqual(first.category, "核心功能")
        XCTAssertEqual(first.severity, "P0")
        XCTAssertEqual(first.expectedTools, ["search_note", "read_note"])
        XCTAssertEqual(first.inputPreview, "搜索关键词「AI」的笔记")
        XCTAssertEqual(first.updatedAt, "2026-12-22 10:00:00")
        XCTAssertTrue(first.enabled)
    }

    /// 服务端给的摘要已经是截断后的结果，客户端再截一次就是口径漂移
    @MainActor
    func testLongInputPreviewIsNotRetruncated() async throws {
        let long = String(repeating: "字", count: 120)
        StubURLProtocol.handler = { [self] _ in
            (http(200), pageJSON(items: [item(preview: long)], total: 1))
        }

        let page: CasePage = try await client().send("api/cases")

        XCTAssertEqual(page.items.first?.inputPreview.count, 120)
    }

    // MARK: - 列表状态机

    @MainActor
    func testLoadMovesToLoadedState() async {
        StubURLProtocol.handler = { [self] _ in
            (http(200), pageJSON(items: [item()], total: 12, pages: 6))
        }
        let model = CaseListModel(makeClient: { [self] in client() }, debounceInterval: .zero)

        await model.load()

        guard case .loaded(let items) = model.state else {
            return XCTFail("应当是 .loaded，实际 \(model.state)")
        }
        XCTAssertEqual(items.count, 1)
        XCTAssertEqual(items.first?.id, "DE-01")
        XCTAssertEqual(model.total, 12)
        XCTAssertEqual(model.pages, 6)
    }

    /// 0 条必须落到 `empty` 而不是 `loaded([])`：视图要据此渲染引导文案
    @MainActor
    func testEmptyResultMapsToEmptyState() async {
        StubURLProtocol.handler = { [self] _ in
            (http(200), pageJSON(items: [], total: 0, pages: 0))
        }
        let model = CaseListModel(makeClient: { [self] in client() }, debounceInterval: .zero)

        await model.load()

        XCTAssertEqual(model.state, .empty)
        XCTAssertEqual(model.total, 0)
    }

    /// 服务端拒绝时，三段式文案应原样透传给 UI，不在模型层二次包装
    @MainActor
    func testServerErrorMapsToFailedState() async {
        StubURLProtocol.handler = { [self] _ in
            (http(500), Data(#"{"error":"服务端内部错误：查询失败，请稍后重试","code":"internal_error"}"#.utf8))
        }
        let model = CaseListModel(makeClient: { [self] in client() }, debounceInterval: .zero)

        await model.load()

        guard case .failed(let message, let suggestion) = model.state else {
            return XCTFail("应当是 .failed，实际 \(model.state)")
        }
        XCTAssertEqual(message, "服务端内部错误：查询失败，请稍后重试")
        XCTAssertTrue(suggestion.contains("稍后重试"))
    }

    /// 响应形状不符（服务端版本不一致）也必须进失败态，而不是空列表
    @MainActor
    func testDecodingFailureMapsToFailedState() async {
        StubURLProtocol.handler = { [self] _ in
            (http(200), Data(#"{"items":"not-an-array","total":1,"page":1,"pages":1}"#.utf8))
        }
        let model = CaseListModel(makeClient: { [self] in client() }, debounceInterval: .zero)

        await model.load()

        guard case .failed(let message, _) = model.state else {
            return XCTFail("应当是 .failed，实际 \(model.state)")
        }
        XCTAssertTrue(message.contains("响应解析失败"), "实际文案：\(message)")
    }

    /// 地址非法由 `AppSettings` 拦成 `nil` client；模型必须报失败而不是发请求或显示空列表
    @MainActor
    func testMissingClientMapsToFailedState() async {
        let model = CaseListModel(makeClient: { nil }, debounceInterval: .zero)

        await model.load()

        guard case .failed(let message, let suggestion) = model.state else {
            return XCTFail("应当是 .failed，实际 \(model.state)")
        }
        XCTAssertTrue(message.contains("地址"))
        XCTAssertTrue(suggestion.contains("设置"))
        XCTAssertEqual(RequestLog().count, 0)
    }

    /// 同一关键词的第二次加载是"刷新"：数据原地更新，不清空列表。
    ///
    /// 这条锁的是"下拉刷新时列表整体闪一下骨架"的回归——用户滚到中间刷新，
    /// 内容被清空会同时丢掉滚动位置，看起来像页面重新进了一次。
    @MainActor
    func testReloadUpdatesDataInPlace() async {
        let log = RequestLog()
        StubURLProtocol.handler = { [self] request in
            log.append(request)
            let total = log.count == 1 ? 12 : 13
            return (http(200), pageJSON(items: [item()], total: total))
        }
        let model = CaseListModel(makeClient: { [self] in client() }, debounceInterval: .zero)

        await model.load()
        XCTAssertEqual(model.total, 12)

        await model.load()
        XCTAssertEqual(model.total, 13, "刷新应拿到最新条数")
        XCTAssertFalse(model.isRefreshing, "刷新结束必须复位，否则按钮永远转圈")
        guard case .loaded = model.state else {
            return XCTFail("刷新后应保持 .loaded，实际 \(model.state)")
        }
    }

    // MARK: - 请求参数

    /// 分页与搜索词必须显式带上：服务端虽然给默认值，但客户端不传就无法保证口径
    @MainActor
    func testRequestCarriesPaginationAndSearch() async {
        let log = RequestLog()
        StubURLProtocol.handler = { [self] request in
            log.append(request)
            return (http(200), pageJSON(items: [item()], total: 1))
        }
        let model = CaseListModel(makeClient: { [self] in client() }, debounceInterval: .zero)

        model.search("删除 笔记")
        try? await Task.sleep(for: .milliseconds(300))

        XCTAssertEqual(log.count, 1)
        let query = log.query(at: 0)
        XCTAssertTrue(query.contains("page=1"), "实际：\(query)")
        XCTAssertTrue(query.contains("page_size=50"), "实际：\(query)")
        // 中文与空格必须百分号编码，否则会被服务端当成截断的关键词
        XCTAssertTrue(query.contains("q=%E5%88%A0%E9%99%A4%20%E7%AC%94%E8%AE%B0"), "实际：\(query)")
    }

    // MARK: - 防抖与并发

    /// 连续输入只应产生一次请求，且用的是最后一次的关键词
    @MainActor
    func testSearchDebouncesToSingleRequest() async {
        let log = RequestLog()
        StubURLProtocol.handler = { [self] request in
            log.append(request)
            return (http(200), pageJSON(items: [item()], total: 1))
        }
        let model = CaseListModel(makeClient: { [self] in client() }, debounceInterval: .milliseconds(60))

        model.search("搜")
        model.search("搜索")
        model.search("搜索命中")
        try? await Task.sleep(for: .milliseconds(400))

        XCTAssertEqual(log.count, 1, "三次输入应只发一次请求，实际发送 \(log.count) 次")
        XCTAssertEqual(model.appliedQuery, "搜索命中")
    }

    /// 旧请求后到不得覆盖新结果：这是防抖挡不住的乱序场景
    @MainActor
    func testStaleResponseDoesNotOverwriteNewerState() async {
        StubURLProtocol.handler = { [self] request in
            let isSlow = request.url?.query?.contains("slow") == true
            if isSlow { Thread.sleep(forTimeInterval: 0.3) }
            let id = isSlow ? "DE-SLOW" : "DE-FAST"
            return (http(200), pageJSON(items: [item(id: id)], total: 1))
        }
        let model = CaseListModel(makeClient: { [self] in client() }, debounceInterval: .zero)

        model.search("slow")
        // 等旧请求真正发出（进入飞行状态），再发新请求，才能构造出"旧的后到"
        try? await Task.sleep(for: .milliseconds(50))
        model.search("fast")
        try? await Task.sleep(for: .milliseconds(700))

        guard case .loaded(let items) = model.state else {
            return XCTFail("应当是 .loaded，实际 \(model.state)")
        }
        XCTAssertEqual(items.first?.id, "DE-FAST", "旧响应覆盖了新响应")
        XCTAssertEqual(model.appliedQuery, "fast")
    }

    /// 离开页面后，未发出的搜索不得再改状态
    @MainActor
    func testCancelPendingStopsQueuedSearch() async {
        let log = RequestLog()
        StubURLProtocol.handler = { [self] request in
            log.append(request)
            return (http(200), pageJSON(items: [item()], total: 1))
        }
        let model = CaseListModel(makeClient: { [self] in client() }, debounceInterval: .milliseconds(200))

        model.search("不该发出")
        model.cancelPending()
        try? await Task.sleep(for: .milliseconds(400))

        XCTAssertEqual(log.count, 0, "取消后不应发出请求")
        XCTAssertEqual(model.state, .idle)
    }

    // MARK: - 筛选参数拼装

    /// 组合筛选必须同时进查询串
    @MainActor
    func testFiltersAreSentAsQueryParams() async {
        let log = RequestLog()
        StubURLProtocol.handler = { [self] request in
            log.append(request)
            return (http(200), pageJSON(items: [item()], total: 1))
        }
        let model = CaseListModel(makeClient: { [self] in client() }, debounceInterval: .zero)

        await model.applyFilters(category: "边界场景", level: "P0")

        let items = log.queryItems(at: 0)
        XCTAssertEqual(items["category"], "边界场景")
        XCTAssertEqual(items["level"], "P0")
        XCTAssertEqual(items["q"], "", "未输入关键词时仍显式发送空串")
        XCTAssertEqual(items["page"], "1")
        XCTAssertEqual(items["page_size"], "50")
    }

    /// 未选中的维度不发参数：发空串会被服务端当成一个真实的筛选值
    @MainActor
    func testEmptyFiltersAreOmitted() async {
        let log = RequestLog()
        StubURLProtocol.handler = { [self] request in
            log.append(request)
            return (http(200), pageJSON(items: [item()], total: 1))
        }
        let model = CaseListModel(makeClient: { [self] in client() }, debounceInterval: .zero)

        await model.applyFilters(category: nil, level: nil)

        let items = log.queryItems(at: 0)
        XCTAssertNil(items["category"])
        XCTAssertNil(items["level"])
    }

    /// 筛选与搜索是可叠加的（FR-1.3）：改筛选不能把关键词丢掉
    @MainActor
    func testFilterCombinesWithSearch() async {
        let log = RequestLog()
        StubURLProtocol.handler = { [self] request in
            log.append(request)
            return (http(200), pageJSON(items: [item()], total: 1))
        }
        let model = CaseListModel(makeClient: { [self] in client() }, debounceInterval: .zero)

        await model.applyFilters(category: "核心功能", level: nil)
        model.search("删除")
        try? await Task.sleep(for: .milliseconds(300))

        XCTAssertEqual(log.count, 2)
        let items = log.queryItems(at: 1)
        XCTAssertEqual(items["q"], "删除")
        XCTAssertEqual(items["category"], "核心功能")
        XCTAssertNil(items["level"])
    }

    // MARK: - 多选与创建执行

    private func makeBrief(id: String = "DE-01", enabled: Bool = true) -> CaseBrief {
        CaseBrief(
            id: id,
            name: "搜索命中",
            category: "核心功能",
            severity: "P0",
            expectedTools: ["search_note"],
            inputPreview: "搜索关键词「AI」的笔记",
            updatedAt: "2026-12-22 10:00:00",
            enabled: enabled
        )
    }

    /// 停用用例可以被看到，但不能被勾选：允许勾选等于让用户在提交后才收到"用例已停用"
    @MainActor
    func testDisabledCaseCannotBeSelected() {
        let model = CaseListModel(makeClient: { nil }, debounceInterval: .zero)

        model.toggleSelection(makeBrief(id: "DE-12", enabled: false))
        XCTAssertTrue(model.selectedIDs.isEmpty)
        XCTAssertFalse(model.canSubmit, "0 选中时不可提交")

        model.toggleSelection(makeBrief(id: "DE-01"))
        XCTAssertEqual(model.selectedIDs, ["DE-01"])
        XCTAssertTrue(model.canSubmit)

        model.toggleSelection(makeBrief(id: "DE-01"))
        XCTAssertTrue(model.selectedIDs.isEmpty)
    }

    /// 提交内容必须与服务端契约一致：`case_ids`（排序）+ `mode=offline`
    @MainActor
    func testSubmitRunPostsSortedCaseIDsAndClearsSelection() async {
        let log = RequestLog()
        StubURLProtocol.handler = { [self] request in
            log.append(request)
            return (http(201), Data(#"{"run_id":12,"accepted":2,"mode":"offline"}"#.utf8))
        }
        let model = CaseListModel(makeClient: { [self] in client() }, debounceInterval: .zero)
        model.toggleSelection(makeBrief(id: "DE-03"))
        model.toggleSelection(makeBrief(id: "DE-01"))

        await model.submitRun()

        XCTAssertEqual(log.count, 1)
        XCTAssertEqual(log.all[0].httpMethod, "POST")
        XCTAssertEqual(log.all[0].url?.path, "/api/runs")
        let body = log.bodyJSON(at: 0)
        XCTAssertEqual(body?["case_ids"] as? [String], ["DE-01", "DE-03"], "提交前应排序，保证同样的选择产生同样的请求")
        XCTAssertEqual(body?["mode"] as? String, "offline")

        XCTAssertEqual(model.createdRun, CreateRunResponse(runID: 12, accepted: 2, mode: "offline"))
        XCTAssertTrue(model.selectedIDs.isEmpty, "提交成功后应清空勾选")
        XCTAssertFalse(model.isSubmitting)
    }

    /// 409 要带出"正在跑的那条"编号，并保留勾选让用户改完再来
    @MainActor
    func testSubmitRunSurfacesCurrentRunOnConflict() async throws {
        StubURLProtocol.handler = { [self] _ in
            (
                http(409),
                Data(#"{"error":"已有任务在执行中","code":"run_in_progress","current_run_id":9}"#.utf8)
            )
        }
        let model = CaseListModel(makeClient: { [self] in client() }, debounceInterval: .zero)
        model.toggleSelection(makeBrief())

        await model.submitRun()

        let failure = try XCTUnwrap(model.runFailure)
        XCTAssertEqual(failure.recovery, .showCurrentRun(runID: 9))
        XCTAssertTrue(failure.message.contains("#9"), "实际文案：\(failure.message)")
        XCTAssertEqual(model.selectedIDs, ["DE-01"], "失败不应清空勾选")
        XCTAssertNil(model.createdRun)
        XCTAssertFalse(model.isSubmitting)
    }

    /// 余额不足要给出"改用离线"的出路，而不是让用户对着通用错误重试
    @MainActor
    func testSubmitRunMapsInsufficientBalance() async throws {
        StubURLProtocol.handler = { [self] _ in
            (http(422), Data(#"{"error":"模型账户余额不足","code":"insufficient_balance"}"#.utf8))
        }
        let model = CaseListModel(makeClient: { [self] in client() }, debounceInterval: .zero)
        model.toggleSelection(makeBrief())

        await model.submitRun()

        XCTAssertEqual(try XCTUnwrap(model.runFailure).recovery, .switchToOffline)
    }

    /// 0 选中不应发请求（客户端前置拦截，服务端 400 只是兜底）
    @MainActor
    func testSubmitWithoutSelectionSendsNothing() async {
        let log = RequestLog()
        StubURLProtocol.handler = { [self] request in
            log.append(request)
            return (http(201), Data(#"{"run_id":1,"accepted":0,"mode":"offline"}"#.utf8))
        }
        let model = CaseListModel(makeClient: { [self] in client() }, debounceInterval: .zero)

        await model.submitRun()

        XCTAssertEqual(log.count, 0)
        XCTAssertNil(model.runFailure)
        XCTAssertNil(model.createdRun)
    }

    // MARK: - 真实服务联调

    /// 需要真实服务时显式传参：
    ///
    /// ```bash
    /// TEST_RUNNER_LIVE_SERVER_URL=http://127.0.0.1:8080 bash Scripts/test.sh
    /// ```
    ///
    /// 桩测试绕过了 ATS 与真实 JSON，只有这条能证明"接口字段和模型对得上"。
    @MainActor
    func testLiveCaseListAgainstRealServer() async throws {
        guard let raw = ProcessInfo.processInfo.environment["LIVE_SERVER_URL"],
              let base = URL(string: raw)
        else {
            throw XCTSkip("未设置 LIVE_SERVER_URL，跳过真实接口联调")
        }
        let model = CaseListModel(
            makeClient: { APIClient(baseURL: base) },
            debounceInterval: .zero
        )

        await model.load()

        guard case .loaded(let items) = model.state else {
            return XCTFail("真实接口应返回非空列表，实际 \(model.state)")
        }
        // 不硬编码条数：用例会被增删，断言"本页条数 = min(总数, 页大小)"才稳定
        XCTAssertEqual(items.count, min(model.total, 50))
        XCTAssertEqual(Set(items.map(\.id)).count, items.count, "用例编号不应重复")
        let first = try XCTUnwrap(items.first)
        XCTAssertFalse(first.name.isEmpty)
        XCTAssertFalse(first.updatedAt.isEmpty)
    }
}
