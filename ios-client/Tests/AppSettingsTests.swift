import XCTest
@testable import FlomoTest

/// `AppSettings` 的持久化与连接自检。
/// 用独立 `UserDefaults` suite，避免污染模拟器里真实 App 的设置。
final class AppSettingsTests: XCTestCase {
    private var suiteName = ""
    private var defaults: UserDefaults!

    override func setUp() {
        super.setUp()
        suiteName = "AppSettingsTests-\(UUID().uuidString)"
        defaults = UserDefaults(suiteName: suiteName)
    }

    override func tearDown() {
        defaults.removePersistentDomain(forName: suiteName)
        defaults = nil
        super.tearDown()
    }

    private func stubSession() -> URLSession {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [StubURLProtocol.self]
        return URLSession(configuration: config)
    }

    func testFallsBackToDefaultAddress() {
        let settings = AppSettings(defaults: defaults)

        XCTAssertEqual(settings.baseURLString, AppSettings.defaultBaseURL)
        XCTAssertEqual(settings.baseURL?.absoluteString, "http://127.0.0.1:8080")
        XCTAssertEqual(settings.status, .unknown)
    }

    func testCommitPersistsTrimmedAddress() {
        let settings = AppSettings(defaults: defaults)
        settings.baseURLString = "  http://192.168.1.5:8080  "

        settings.commitBaseURL()

        XCTAssertEqual(settings.baseURLString, "http://192.168.1.5:8080")
        let reloaded = AppSettings(defaults: defaults)
        XCTAssertEqual(reloaded.baseURLString, "http://192.168.1.5:8080")
    }

    func testRejectsAddressWithoutScheme() {
        let settings = AppSettings(defaults: defaults)
        settings.baseURLString = "127.0.0.1:8080"

        XCTAssertNil(settings.baseURL)
        XCTAssertNil(settings.makeClient())
    }

    func testResetRestoresDefault() {
        let settings = AppSettings(defaults: defaults)
        settings.baseURLString = "http://10.0.0.2:9000"
        settings.commitBaseURL()

        settings.resetBaseURL()

        XCTAssertEqual(settings.baseURLString, AppSettings.defaultBaseURL)
        XCTAssertEqual(AppSettings(defaults: defaults).baseURLString, AppSettings.defaultBaseURL)
    }

    @MainActor
    func testCheckConnectionReportsCaseCount() async {
        StubURLProtocol.handler = { _ in
            let response = HTTPURLResponse(
                url: URL(string: "http://127.0.0.1:8080/healthz")!,
                statusCode: 200, httpVersion: nil, headerFields: nil
            )!
            return (response, Data(#"{"status":"ok","db":"ok","cases":12}"#.utf8))
        }
        defer { StubURLProtocol.handler = nil }

        let settings = AppSettings(defaults: defaults)
        await settings.checkConnection(session: stubSession())

        XCTAssertEqual(settings.status, .connected(cases: 12))
    }

    @MainActor
    func testCheckConnectionRejectsBadAddressWithoutNetwork() async {
        let settings = AppSettings(defaults: defaults)
        settings.baseURLString = "这不是地址"

        await settings.checkConnection(session: stubSession())

        guard case .unreachable(let message, let suggestion) = settings.status else {
            return XCTFail("应当是 .unreachable，实际 \(settings.status)")
        }
        XCTAssertTrue(message.contains("格式不正确"))
        XCTAssertTrue(suggestion.contains("http://"))
    }

    @MainActor
    func testCheckConnectionMapsTransportErrorToUnreachable() async {
        StubURLProtocol.handler = { _ in throw URLError(.cannotConnectToHost) }
        defer { StubURLProtocol.handler = nil }

        let settings = AppSettings(defaults: defaults)
        await settings.checkConnection(session: stubSession())

        guard case .unreachable(let message, _) = settings.status else {
            return XCTFail("应当是 .unreachable，实际 \(settings.status)")
        }
        XCTAssertTrue(message.contains("连接失败"))
    }

    /// 真实联调：模拟器 → 本机服务。
    ///
    /// 为什么必须有一条"不打桩"的用例：`URLProtocol` 桩会绕过 ATS，
    /// 也就是说 Info.plist 里 `NSAllowsLocalNetworking` 配错时单测全绿、真机/模拟器却连不上。
    /// 需要真实服务时显式传参：
    ///
    /// ```bash
    /// TEST_RUNNER_LIVE_SERVER_URL=http://127.0.0.1:8080 bash Scripts/test.sh
    /// ```
    @MainActor
    func testLiveHealthCheckAgainstRealServer() async throws {
        guard let raw = ProcessInfo.processInfo.environment["LIVE_SERVER_URL"],
              let url = URL(string: raw)
        else {
            throw XCTSkip("未设置 LIVE_SERVER_URL，跳过真实服务联调")
        }

        let settings = AppSettings(defaults: defaults)
        settings.baseURLString = url.absoluteString
        await settings.checkConnection(session: .shared)

        guard case .connected(let cases) = settings.status else {
            return XCTFail("真实服务未连通：\(settings.status)")
        }
        XCTAssertGreaterThan(cases, 0, "服务里应当有用例")
    }
}
