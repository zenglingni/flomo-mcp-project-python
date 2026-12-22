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

/// 模型账户余额（`GET /api/balance`）。
///
/// 按 `state` 分支而不是解析 `total` 是否为零：
/// "查不到余额"和"余额为零"是两种完全不同的处境，前者不该拦用户，后者必须拦。
struct Balance: Decodable, Equatable {
    /// `ok` / `insufficient` / `nokey` / `unknown`
    let state: String
    let available: Bool
    let total: String
    let currency: String
    /// 查询失败原因（仅 `unknown` 时有值）
    let error: String?
    /// 是否阻断真实模式执行；服务端算，客户端不重复判断
    let blocksExecution: Bool

    enum CodingKeys: String, CodingKey {
        case state, available, total, currency, error
        case blocksExecution = "blocks_execution"
    }
}

/// 执行记录列表的一条（`GET /api/runs`）。
///
/// `passRate` 未结束时为 `nil`（服务端口径），`startedAt` 排队中为 `nil`。
/// 两者都不做本地兜底计算：列表里的数字必须和详情页、Web 端一致。
struct RunSummary: Decodable, Identifiable, Equatable {
    let id: Int
    let status: String
    let mode: String
    let total: Int
    let passed: Int
    let failed: Int
    let passRate: Int?
    let elapsedMS: Int?
    /// 开始执行时间；排队中为 `nil`
    let startedAt: String?
    /// 是否终态；客户端据此决定要不要继续轮询
    let finished: Bool

    enum CodingKeys: String, CodingKey {
        case id, status, mode, total, passed, failed, finished
        case passRate = "pass_rate"
        case elapsedMS = "elapsed_ms"
        case startedAt = "started_at"
    }
}

/// 执行记录分页
struct RunPage: Decodable, Equatable {
    let items: [RunSummary]
    let total: Int
    let page: Int
    let pages: Int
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

/// 执行结果详情（`GET /api/runs/{id}/results`）。
///
/// 为什么分成 `summary` + `results` 两层
/// ----------------------------------
/// 指标带只依赖 summary，逐条列表依赖 results。分成一个扁平结构会让"只刷新指标"
/// 也必须带上几十条明细；服务端已经是这个形状，客户端照抄即可。
struct RunResults: Decodable, Equatable {
    let summary: Summary
    let results: [RunResultItem]

    struct Summary: Decodable, Equatable {
        let total: Int
        let passed: Int
        let failed: Int
        /// P0 失败条数（整数计数，不是列表）
        let p0Failed: Int
        /// P0 失败的用例编号，用于"重跑失败用例"等后续功能
        let p0FailedCases: [String]
        /// 通过率百分比；环境异常或未结束时为 `nil`
        let passRate: Int?
        let elapsedMS: Int?
        let mode: String
        let finished: Bool
        /// 环境异常原因（余额不足、Key 缺失等）
        let error: String?

        enum CodingKeys: String, CodingKey {
            case total, passed, failed, mode, finished, error
            case p0Failed = "p0_failed"
            case p0FailedCases = "p0_failed_cases"
            case passRate = "pass_rate"
            case elapsedMS = "elapsed_ms"
        }
    }

    /// 单条用例的执行结果。
    ///
    /// 新字段全部用 `decodeIfPresent`：早期执行记录没有 `diffs` / `trace` 落库，
    /// 严格解码会让"点开一条老记录"整页崩掉——历史数据不该成为白屏的理由。
    struct RunResultItem: Decodable, Identifiable, Equatable {
        let caseID: String
        let name: String
        let severity: String
        /// `pending` / `running` / `passed` / `failed` / `error`
        let status: String
        let success: Bool
        let latencyMS: Int?
        let steps: Int
        /// 机器可读判定类型（如 `missing`）
        let kinds: [String]
        /// 判定类型的中文标签（如「缺少 1 个工具」），直接展示，不暴露内部代号
        let kindLabels: [String]

        /// 最终回答；`nil` 表示没有产出（对应 `no_answer`）
        let answer: String?
        /// 用例声明的期望工具序列
        let expectedTools: [String]
        /// 期望与实际的差异行
        let diffs: [RunDiff]
        /// Agent 实际调用轨迹
        let trace: [TraceStep]
        /// 三段式失败建议
        let suggestion: String?
        /// Agent 全量日志，排障用
        let stdout: String?

        var id: String { caseID }

        enum CodingKeys: String, CodingKey {
            case name, severity, status, success, steps, kinds, answer, diffs, trace, suggestion, stdout
            case caseID = "case_id"
            case latencyMS = "latency_ms"
            case kindLabels = "kind_labels"
            case expectedTools = "expected_tools"
        }

        init(from decoder: Decoder) throws {
            let container = try decoder.container(keyedBy: CodingKeys.self)
            caseID = try container.decode(String.self, forKey: .caseID)
            name = try container.decode(String.self, forKey: .name)
            severity = try container.decode(String.self, forKey: .severity)
            status = try container.decode(String.self, forKey: .status)
            success = try container.decode(Bool.self, forKey: .success)
            latencyMS = try container.decodeIfPresent(Int.self, forKey: .latencyMS)
            steps = try container.decodeIfPresent(Int.self, forKey: .steps) ?? 0
            kinds = try container.decodeIfPresent([String].self, forKey: .kinds) ?? []
            kindLabels = try container.decodeIfPresent([String].self, forKey: .kindLabels) ?? []
            answer = try container.decodeIfPresent(String.self, forKey: .answer)
            expectedTools = try container.decodeIfPresent([String].self, forKey: .expectedTools) ?? []
            diffs = try container.decodeIfPresent([RunDiff].self, forKey: .diffs) ?? []
            trace = try container.decodeIfPresent([TraceStep].self, forKey: .trace) ?? []
            suggestion = try container.decodeIfPresent(String.self, forKey: .suggestion)
            stdout = try container.decodeIfPresent(String.self, forKey: .stdout)
        }
    }

    /// 差异行：`{"expected", "actual", "kind"}`。
    ///
    /// 三种 kind 的语义（与服务端 `judging.diff_tools` 一致）：
    /// - `missing`：期望调了但实际没调；
    /// - `extra`：实际多调了写/删类工具（判失败）；
    /// - `extra_readonly`：实际多调了只读工具（不判失败，仅展示）；
    /// - `ok` / `changed`：一致 / 参数不同。
    struct RunDiff: Decodable, Equatable, Identifiable {
        let expected: String?
        let actual: String?
        let kind: String

        /// 同一工具可能在轨迹里出现多次，`id` 必须加上自身内容才唯一
        var id: String { "\(kind)-\(expected ?? "-")-\(actual ?? "-")" }
    }

    /// 轨迹单步。`arguments` 是 JSON 字符串（服务端原样存），
    /// `ok` 缺失时视为未知，不强行当失败。
    struct TraceStep: Decodable, Equatable, Identifiable {
        let step: Int?
        let tool: String
        let arguments: String?
        let ok: Bool?

        var id: String { "\(step ?? -1)-\(tool)" }

        enum CodingKeys: String, CodingKey {
            case step, tool, arguments, ok
        }
    }
}

/// 执行进度（`GET /api/runs/{id}`）。
///
/// `passRate` 与 `finished` 的配合是这张表的重点：
/// **未结束时服务端返回 `null`**，客户端据此显示"进行中"而不是一个假的 0%。
/// 把 `passRate` 当 `Int` 解码会在执行中直接崩在解码层，或被迫写 `0` 造成误读。
struct RunProgress: Decodable, Equatable {
    /// 正在执行的那条用例
    struct Current: Decodable, Equatable {
        let caseID: String
        let name: String

        enum CodingKeys: String, CodingKey {
            case caseID = "case_id"
            case name
        }
    }

    let id: Int
    /// `queued` / `running` / `passed` / `failed` / `error`
    let status: String
    /// `offline` / `real`
    let mode: String
    /// 本批总条数
    let total: Int
    /// 已完成条数（含通过、失败、异常）
    let done: Int
    let passed: Int
    let failed: Int
    let elapsedMS: Int?
    let current: Current?
    /// 环境异常原因（如余额不足、Key 缺失），正常为 `nil`
    let error: String?
    /// 是否为终态；轮询据此停止
    let finished: Bool
    /// 通过率百分比；**执行中为 `nil`**
    let passRate: Int?
    /// P0 失败条数，用于结果页门禁展示
    let p0Failed: Int
    /// 当前用例名（与 `current?.name` 重复，保留服务端原字段便于与 Web 端对齐）
    let currentCase: String?

    enum CodingKeys: String, CodingKey {
        case id, status, mode, total, done, passed, failed, current, error, finished
        case elapsedMS = "elapsed_ms"
        case passRate = "pass_rate"
        case p0Failed = "p0_failed"
        case currentCase = "current_case"
    }
}
