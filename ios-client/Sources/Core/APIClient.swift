import Foundation

/// 唯一网络出口：拼 URL、设超时、解 JSON、把失败收敛成 ``APIError``。
///
/// 职责红线（DEV-PLAN §2）
/// --------------------
/// 只有这里允许构造 `URLRequest`。页面里出现 `URLSession` 就说明有第二套请求逻辑，
/// 超时、错误码、JSON 解码就会开始各自为政。
struct APIClient {
    /// 服务根地址，例如 `http://127.0.0.1:8080`
    var baseURL: URL
    /// 允许注入：单测用 `URLProtocol` 桩替换，生产用 `.shared`
    var session: URLSession
    /// 请求超时。10 秒足够本机与局域网，又不至于让用户盯着转圈
    var timeout: TimeInterval

    init(baseURL: URL, session: URLSession = .shared, timeout: TimeInterval = 10) {
        self.baseURL = baseURL
        self.session = session
        self.timeout = timeout
    }

    /// 发请求并解码。
    ///
    /// - Parameters:
    ///   - path: 以 `/` 开头或省略都可以，例如 `/api/cases`
    ///   - method: HTTP 方法，默认 GET
    ///   - query: 查询参数，值为空串时仍会发送（服务端按空串等价于不筛选处理）
    ///   - body: 已编码好的 JSON；非空时自动带 `Content-Type: application/json`
    func send<T: Decodable>(
        _ path: String,
        method: String = "GET",
        query: [String: String] = [:],
        body: Data? = nil
    ) async throws -> T {
        let request = try makeRequest(path: path, method: method, query: query, body: body)

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request)
        } catch let error as URLError {
            // 把 URLError 的英文描述换成人话，保留原始信息便于排障
            throw APIError.transport("\(error.localizedDescription)（\(request.url?.absoluteString ?? path)）")
        } catch {
            throw APIError.transport(error.localizedDescription)
        }

        guard let http = response as? HTTPURLResponse else {
            throw APIError.transport("服务返回了非 HTTP 响应")
        }
        guard (200..<300).contains(http.statusCode) else {
            throw APIError.from(status: http.statusCode, data: data)
        }

        do {
            return try JSONDecoder().decode(T.self, from: data)
        } catch {
            throw APIError.decoding("\(String(describing: T.self)) ← \(error.localizedDescription)")
        }
    }

    /// 带 JSON 请求体的 POST。
    ///
    /// 单独命名而不复用 ``send``：`Data` 本身也符合 `Encodable`，两个重载会让
    /// `send(path, body: data)` 产生歧义。编码放在网络层，页面只传一个 `Encodable` 结构体。
    func post<T: Decodable, Body: Encodable>(_ path: String, body: Body) async throws -> T {
        let data: Data
        do {
            data = try JSONEncoder().encode(body)
        } catch {
            // 合成的 Encodable 几乎不会失败；真失败说明模型定义有问题，属开发期错误
            throw APIError.transport("请求体无法编码：\(error.localizedDescription)")
        }
        return try await send(path, method: "POST", body: data)
    }

    /// 拼装请求：路径规范化、查询参数百分号编码由 `URLComponents` 负责，避免中文关键词出错。
    func makeRequest(
        path: String,
        method: String,
        query: [String: String],
        body: Data?
    ) throws -> URLRequest {
        let trimmed = path.hasPrefix("/") ? String(path.dropFirst()) : path
        guard var components = URLComponents(
            url: baseURL.appendingPathComponent(trimmed),
            resolvingAgainstBaseURL: false
        ) else {
            throw APIError.transport("服务地址无法解析：\(baseURL.absoluteString)")
        }
        if !query.isEmpty {
            // 固定排序：同样的入参永远生成同样的 URL，便于测试断言与日志比对
            components.queryItems = query.sorted { $0.key < $1.key }
                .map { URLQueryItem(name: $0.key, value: $0.value) }
        }
        guard let url = components.url else {
            throw APIError.transport("服务地址无法解析：\(baseURL.absoluteString)")
        }

        var request = URLRequest(url: url)
        request.httpMethod = method
        request.timeoutInterval = timeout
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let body {
            request.httpBody = body
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        return request
    }
}
