import Foundation

/// UI 测试模式：`-ui-testing 1` 启动时，把网络层换成固定数据。
///
/// 设计取舍
/// --------
/// 不引入"FakeClient 协议 + 两套实现"：那样 UI 测试跑的是假代码路径，
/// 解码、分页、错误映射都可能与线上分叉。这里只替换最底层的 `URLProtocol`，
/// 上层（APIClient、各 ViewModel、导航）全是生产代码，测试才有意义。
///
/// 场景由启动参数 `-ui-scenario <名字>` 选择，默认 ``default``。
enum UITestMode {
    struct Fixture {
        let status: Int
        let body: String
    }

    static let isEnabled = ProcessInfo.processInfo.arguments.contains("-ui-testing")

    private static let scenarioName: String = {
        let args = ProcessInfo.processInfo.arguments
        guard let index = args.firstIndex(of: "-ui-scenario"), index + 1 < args.count else {
            return "default"
        }
        return args[index + 1]
    }()

    /// 挂上 fixture 传输层的会话；非测试模式仍是系统的 `.shared`。
    ///
    /// 用 `static let` 只建一次：`URLSession` 自带连接池与缓存，
    /// 每次 `makeClient()` 都新建会拖慢测试启动。
    static let session: URLSession = {
        guard isEnabled else { return .shared }
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [FixtureURLProtocol.self]
        return URLSession(configuration: configuration)
    }()

    /// 按「场景 + 路径」返回固定响应
    static func fixture(for request: URLRequest) -> Result<Fixture, Error> {
        if scenarioName == "unreachable" {
            return .failure(URLError(.cannotConnectToHost))
        }

        let path = request.url?.path ?? ""
        let method = request.httpMethod ?? "GET"

        switch (method, path) {
        case ("GET", "/healthz"):
            return .ok(#"{"status":"ok","db":"ok","cases":3}"#)
        case ("GET", "/api/cases"):
            let empty = scenarioName == "empty"
            return .ok(
                empty
                    ? #"{"items":[],"total":0,"page":1,"pages":1}"#
                    : caseListBody
            )
        case ("POST", "/api/runs"):
            return .ok(#"{"run_id":1,"accepted":1,"mode":"offline"}"#, status: 201)
        case ("GET", "/api/runs/1"):
            return .ok(#"{"id":1,"status":"passed","mode":"offline","total":1,"done":1,"passed":1,"failed":0,"elapsed_ms":1400,"current":null,"error":null,"finished":true,"pass_rate":100,"p0_failed":0,"current_case":null}"#)
        case ("GET", "/api/runs/1/results"):
            return .ok(resultsBody)
        case ("GET", "/api/runs"):
            return .ok(runListBody)
        case ("GET", "/api/balance"):
            return .ok(#"{"state":"ok","available":true,"total":"12.34","currency":"CNY","error":null,"blocks_execution":false}"#)
        default:
            // 未覆盖的路径给 404 而不是"静默成功"：漏配 fixture 要立刻暴露成失败用例
            return .ok(#"{"error":"未配置该路径的测试数据：\#(path)","code":"fixture_missing"}"#, status: 404)
        }
    }

    // MARK: - 固定数据

    private static let caseListBody = """
    {"items":[
      {"id":"DE-01","name":"搜索命中","category":"核心功能","severity":"P0",
       "expected_tools":["search_note"],"input_preview":"搜索关键词「AI」的笔记",
       "updated_at":"2026-12-22 10:00:00","enabled":true},
      {"id":"DE-02","name":"搜索未命中","category":"边界场景","severity":"P1",
       "expected_tools":["search_note"],"input_preview":"搜索「不存在的关键词」",
       "updated_at":"2026-12-21 09:00:00","enabled":true},
      {"id":"DE-12","name":"已停用示例","category":"异常处理","severity":"P1",
       "expected_tools":[],"input_preview":"随便问问",
       "updated_at":"2026-12-20 09:00:00","enabled":false}
    ],"total":3,"page":1,"pages":1}
    """

    private static let runListBody = """
    {"items":[{"id":1,"status":"passed","mode":"offline","total":1,"passed":1,"failed":0,
     "pass_rate":100,"elapsed_ms":1400,"started_at":"2026-12-22 16:33:54","finished":true}],
     "total":1,"page":1,"pages":1}
    """

    private static let resultsBody = """
    {"summary":{"total":1,"passed":1,"failed":0,"p0_failed":0,"p0_failed_cases":[],
     "pass_rate":100,"elapsed_ms":1400,"mode":"offline","finished":true,"error":null},
     "results":[{"case_id":"DE-01","name":"搜索命中","severity":"P0","status":"passed",
     "success":true,"latency_ms":1400,"steps":2,"answer":"找到了 1 条相关笔记",
     "expected_tools":["search_note"],
     "diffs":[{"expected":"search_note","actual":"search_note","kind":"ok"}],
     "trace":[{"step":1,"tool":"search_note","arguments":"{}","ok":true}],
     "kinds":[],"kind_labels":[],"suggestion":null,"stdout":"日志：ok"}]}
    """
}

private extension Result where Success == UITestMode.Fixture, Failure == Error {
    static func ok(_ body: String, status: Int = 200) -> Self {
        .success(UITestMode.Fixture(status: status, body: body))
    }
}

/// 拦截请求并返回固定数据。只在 ``UITestMode/isEnabled`` 时注册进 URLSession。
final class FixtureURLProtocol: URLProtocol {
    override class func canInit(with request: URLRequest) -> Bool {
        UITestMode.isEnabled
    }

    override class func canonicalRequest(for request: URLRequest) -> URLRequest {
        request
    }

    override func startLoading() {
        switch UITestMode.fixture(for: request) {
        case .success(let fixture):
            let response = HTTPURLResponse(
                url: request.url ?? URL(string: "http://127.0.0.1")!,
                statusCode: fixture.status,
                httpVersion: nil,
                headerFields: ["Content-Type": "application/json"]
            )!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: Data(fixture.body.utf8))
            client?.urlProtocolDidFinishLoading(self)
        case .failure(let error):
            client?.urlProtocol(self, didFailWithError: error)
        }
    }

    override func stopLoading() {}
}
