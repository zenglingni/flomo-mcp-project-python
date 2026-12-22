import Foundation

/// 用例列表条目：`GET /api/cases` 响应里 `items[]` 的元素。
///
/// 为什么建强类型模型而不是在视图里直接读字典
/// ----------------------------------------
/// 字段改名时，强类型在**编译期**报错；`[String: Any]` 只会在运行时变成空值，
/// 表现为"接口有数据、页面是空的"，排查方向会直接跑偏。
///
/// 关于 `inputPreview`：服务端已截好前 80 字，客户端**不做二次截断**。
/// 两端各截一次会出现"服务端给 80 字、客户端显示 40 字"的口径漂移，且谁都不认为自己错。
struct CaseBrief: Decodable, Identifiable, Equatable {
    /// 用例编号，如 `DE-01`；作为列表主键，必须全局唯一
    let id: String
    /// 场景名称
    let name: String
    /// 类别，如「核心功能」「边界场景」
    let category: String
    /// 级别 `P0`/`P1`/`P2`；P0 不通过则整批判失败
    let severity: String
    /// 期望调用的工具序列；空数组表示"不应调用任何工具"
    let expectedTools: [String]
    /// 输入指令摘要（服务端截断，客户端原样展示）
    let inputPreview: String
    /// 更新时间，服务端已格式化为 `yyyy-MM-dd HH:mm:ss`，客户端只做展示不做时区换算
    let updatedAt: String
    /// 是否启用；停用的用例在列表里可见但不可勾选、不可执行
    let enabled: Bool

    /// 契约是 snake_case，模型是 camelCase，这里显式映射。
    ///
    /// 不给 `JSONDecoder` 加全局 `convertFromSnakeCase`：同一解码器还要处理
    /// `pass_rate`、`current_case` 等其它接口字段，全局策略一旦生效，
    /// 任何"恰好含下划线"的字段都会被静默改名，问题只在某条数据显示为空时才暴露。
    enum CodingKeys: String, CodingKey {
        case id, name, category, severity, enabled
        case expectedTools = "expected_tools"
        case inputPreview = "input_preview"
        case updatedAt = "updated_at"
    }
}

/// 用例列表的一页。
///
/// `total` 是全量条数（不是本页条数），`pages` 是总页数；
/// 两者都由服务端算好，客户端不自己推算——分页口径只能有一处。
struct CasePage: Decodable, Equatable {
    let items: [CaseBrief]
    let total: Int
    let page: Int
    let pages: Int
}

/// 创建执行的请求体（`POST /api/runs`）。
struct CreateRunRequest: Encodable, Equatable {
    /// 要执行的用例编号。客户端提交前会排序，让同样的选择产生同样的请求体，便于比对日志
    let caseIDs: [String]
    /// `offline` / `real`；T2.1 只发离线，真实模式要等 T2.2 的二次确认面板
    let mode: String

    enum CodingKeys: String, CodingKey {
        case caseIDs = "case_ids"
        case mode
    }
}

/// 创建执行的响应（201）。
///
/// `accepted` 是服务端**实际接收**的条数，可能小于提交条数（例如所选用例恰好都已停用），
/// 所以成功提示用 `accepted` 而不是本地勾选数，否则用户会以为多跑了几条。
struct CreateRunResponse: Decodable, Equatable {
    let runID: Int
    let accepted: Int
    let mode: String

    enum CodingKeys: String, CodingKey {
        case runID = "run_id"
        case accepted, mode
    }
}
