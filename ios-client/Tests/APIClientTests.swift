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
                .api(code: "run_in_progress", message: "已有执行进行中：请等待结束或查看当前执行", status: 409)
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
            guard case .api(let code, _, let status) = error else {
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
}
