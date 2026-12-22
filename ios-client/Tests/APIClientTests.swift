import XCTest
@testable import FlomoTest

/// 用 `URLProtocol` 桩拦截请求：单测不需要真起服务，也不受网络波动影响。
final class StubURLProtocol: URLProtocol {
    /// 测试用例按需替换：返回响应，或抛错模拟传输失败
    static var handler: ((URLRequest) throws -> (HTTPURLResponse, Data))?

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        guard let handler = Self.handler else {
            client?.urlProtocol(self, didFailWithError: URLError(.badServerResponse))
            return
        }
        do {
            let (response, data) = try handler(request)
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: data)
            client?.urlProtocolDidFinishLoading(self)
        } catch {
            client?.urlProtocol(self, didFailWithError: error)
        }
    }

    override func stopLoading() {}
}

final class APIClientTests: XCTestCase {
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

    private func client() -> APIClient {
        APIClient(baseURL: URL(string: "http://127.0.0.1:8080")!, session: session)
    }

    private func http(_ status: Int) -> HTTPURLResponse {
        HTTPURLResponse(
            url: URL(string: "http://127.0.0.1:8080/healthz")!,
            statusCode: status,
            httpVersion: nil,
            headerFields: ["Content-Type": "application/json"]
        )!
    }

    // MARK: - 正常路径

    func testHealthDecodesCaseCount() async throws {
        StubURLProtocol.handler = { [self] _ in
            (http(200), Data(#"{"status":"ok","db":"ok","cases":12}"#.utf8))
        }

        let health: HealthResponse = try await client().send("healthz")

        XCTAssertEqual(health.status, "ok")
        XCTAssertEqual(health.cases, 12)
    }

    // MARK: - 错误映射

    func testAPIErrorKeepsServerCode() async {
        StubURLProtocol.handler = { [self] _ in
            (http(409), Data(#"{"error":"已有执行进行中：请等待结束或查看当前执行","code":"run_in_progress"}"#.utf8))
        }

        do {
            let _: HealthResponse = try await client().send("healthz")
            XCTFail("应当抛出 APIError")
        } catch let error as APIError {
            XCTAssertEqual(
                error,
                .api(code: "run_in_progress", message: "已有执行进行中：请等待结束或查看当前执行", status: 409, currentRunID: nil)
            )
            XCTAssertTrue(error.suggestion.contains("查看当前执行"))
        } catch {
            XCTFail("错误类型不对：\(error)")
        }
    }

    func testNonJSONErrorFallsBackToHTTPCode() async {
        StubURLProtocol.handler = { [self] _ in
            (http(502), Data("<html>Bad Gateway</html>".utf8))
        }

        do {
            let _: HealthResponse = try await client().send("healthz")
            XCTFail("应当抛出 APIError")
        } catch let error as APIError {
            guard case .api(let code, _, let status, _) = error else {
                return XCTFail("应当是 .api，实际 \(error)")
            }
            XCTAssertEqual(code, "http_502")
            XCTAssertEqual(status, 502)
        } catch {
            XCTFail("错误类型不对：\(error)")
        }
    }

    func testDecodingFailureIsReportedAsDecoding() async {
        StubURLProtocol.handler = { [self] _ in
            (http(200), Data(#"{"unexpected":true}"#.utf8))
        }

        do {
            let _: HealthResponse = try await client().send("healthz")
            XCTFail("应当抛出 APIError")
        } catch let error as APIError {
            guard case .decoding = error else {
                return XCTFail("应当是 .decoding，实际 \(error)")
            }
        } catch {
            XCTFail("错误类型不对：\(error)")
        }
    }

    func testTransportFailureIsReportedAsTransport() async {
        StubURLProtocol.handler = { _ in throw URLError(.cannotConnectToHost) }

        do {
            let _: HealthResponse = try await client().send("healthz")
            XCTFail("应当抛出 APIError")
        } catch let error as APIError {
            guard case .transport(let detail) = error else {
                return XCTFail("应当是 .transport，实际 \(error)")
            }
            XCTAssertTrue(detail.contains("http://127.0.0.1:8080/healthz"))
        } catch {
            XCTFail("错误类型不对：\(error)")
        }
    }

    // MARK: - 请求拼装

    func testRequestEncodesQueryAndSetsTimeout() throws {
        let request = try client().makeRequest(
            path: "/api/cases",
            method: "GET",
            query: ["q": "搜索 用例", "page": "2"],
            body: nil
        )

        XCTAssertEqual(request.httpMethod, "GET")
        XCTAssertEqual(request.timeoutInterval, 10)
        let url = try XCTUnwrap(request.url?.absoluteString)
        XCTAssertTrue(url.hasPrefix("http://127.0.0.1:8080/api/cases?"))
        // 中文与空格必须百分号编码，否则服务端会收到裸空格
        XCTAssertTrue(url.contains("q=%E6%90%9C%E7%B4%A2%20%E7%94%A8%E4%BE%8B"))
        XCTAssertTrue(url.contains("page=2"))
        XCTAssertEqual(request.value(forHTTPHeaderField: "Accept"), "application/json")
    }

    // MARK: - 请求拼装

    func testRequestBodySetsJSONContentType() throws {
        let request = try client().makeRequest(
            path: "api/runs",
            method: "POST",
            query: [:],
            body: Data(#"{"case_ids":["DE-01"],"mode":"offline"}"#.utf8)
        )

        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
        XCTAssertNotNil(request.httpBody)
    }

    // MARK: - 创建执行的错误码映射（A5：六码各有单测）

    private func apiError(code: String, status: Int, extra: String = "") -> APIError {
        APIError.from(
            status: status,
            data: Data(#"{"error":"文案","code":"\#(code)"\#(extra)}"#.utf8)
        )
    }

    func testErrorCodesMapToRunRecovery() {
        // 余额不足 / 未配置 Key → 引导改用离线，不跳进度页
        XCTAssertEqual(apiError(code: "insufficient_balance", status: 422).runRecovery, .switchToOffline)
        XCTAssertEqual(apiError(code: "model_key_missing", status: 422).runRecovery, .switchToOffline)
        // 用例被删 → 回列表刷新
        XCTAssertEqual(apiError(code: "case_not_found", status: 404).runRecovery, .refreshList)
        // 客户端前置校验本该拦住的两个码 → 兜底重试
        XCTAssertEqual(apiError(code: "empty_selection", status: 400).runRecovery, .retry)
        XCTAssertEqual(apiError(code: "invalid_mode", status: 400).runRecovery, .retry)
        // 其它未知码（含契约外）→ 兜底重试
        XCTAssertEqual(apiError(code: "not_found", status: 404).runRecovery, .retry)
    }

    /// 409 必须把"正在跑的那条"编号解出来，否则用户只知道失败了却不知道去哪儿看
    func testRunInProgressCarriesCurrentRunID() {
        let error = apiError(code: "run_in_progress", status: 409, extra: #","current_run_id":7"#)

        XCTAssertEqual(error.runRecovery, .showCurrentRun(runID: 7))
        guard case .api(_, _, _, let runID) = error else {
            return XCTFail("应当是 .api，实际 \(error)")
        }
        XCTAssertEqual(runID, 7)
    }

    /// 物理失败（没拿到响应）也走兜底重试，不能因为没错误码就崩
    func testTransportFailureMapsToRetry() {
        XCTAssertEqual(APIError.transport("x").runRecovery, .retry)
        XCTAssertEqual(APIError.decoding("x").runRecovery, .retry)
    }
}
