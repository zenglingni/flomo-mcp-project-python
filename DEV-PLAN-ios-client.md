# 开发计划：flomo-MCP 测试平台 iOS 客户端 MVP

| 项 | 内容 |
|---|---|
| 版本 | v1.0（可直接执行） |
| 对应需求 | [`PRD-ios-client.md`](./PRD-ios-client.md) v1.1 |
| 对应接口 | [`PRD-test-platform.md` §15](./PRD-test-platform.md)（已实现并冻结） |
| 对应设计 | [`ui-prototype/ios/index.html`](./ui-prototype/ios/index.html) v1.0（17 画板） |
| 交付形态 | 新增 `ios-client/` 目录，SwiftUI 单 Target + 测试 Target |
| 硬约束 | 现有 Python 代码、配置、CI 工作流零改动 |

---

## 0. 已定技术决策（开工前先认这 7 条）

| 编号 | 决策 | 理由 | 不可行时的退路 |
|---|---|---|---|
| ADR-1 | 工程用 **XcodeGen（`project.yml`）** 生成，`.xcodeproj` 不进版本库 | 避免多人协作时 project.pbxproj 冲突；工程可读 | 手改 .xcodeproj 并提交（放弃可审阅性） |
| ADR-2 | **零第三方依赖**，网络用 `URLSession` + `async/await` | 规避 GitHub 间歇不可达；供应链风险为零 | 仅允许引入 SwiftPM 官方包，需先补 spec |
| ADR-3 | 状态管理用 `@Observable` + `@State`，不引 TCA/Redux | 6 个页面、单机工具，架构越轻越好 | 页面变复杂后按 Feature 抽 Model |
| ADR-4 | 进度用 **1 秒轮询**（终态即停），不用 WebSocket/SSE | 与 Web 端同策略；断线天然可恢复 | 后续加 `/api/runs/{id}/stream` |
| ADR-5 | 服务器地址存 `UserDefaults`，**不存任何密钥** | 客户端不需要 Key（Key 在服务端进程） | — |
| ADR-6 | 只放开 `NSAllowsLocalNetworking`，**不全局允许 HTTP** | 最小权限；避免误连明文公网地址 | 真机局域网联调需再加 `NSLocalNetworkUsageDescription` |
| ADR-7 | 测试用 **XCTest + XCUITest**，UI 测试走 `--ui-testing` 假数据模式 | 不依赖真实服务与执行耗时，CI 可跑 | 手工回归兜底 |

### 环境前置（已就绪，开工前跑一遍确认）

```bash
cd /Users/zengzini/mcp/flomo-mcp-project-python
xcodebuild -version                 # 期望 Xcode 26.2
xcrun simctl list devices available | grep "iPhone 17 Pro"
xcodegen --version && swiftlint version && xcbeautify --version
.venv/bin/python -m test_platform --port 8080   # 后端需先起着，供联调
```

---

## 1. 交付边界

### 1.1 允许新增

```text
ios-client/
├── project.yml
├── Sources/
│   ├── App/
│   ├── Core/
│   ├── Components/
│   └── Features/{Cases,Runs,Result,Settings}/
├── Tests/
├── UITests/
└── Scripts/
```

### 1.2 禁止修改（每次提交前 `git status` 自检）

| 路径 | 说明 |
|---|---|
| `test_platform/**` | 后端已冻结；接口若需变更，先改 PRD §15 再改代码 |
| `src/**`、`deepeval_test/**`、`evals/**` | 与客户端无关 |
| `.github/workflows/**` | 本轮不接 CI，仅提供本地脚本 |
| `PRD-*.md` | 只在需求变更时由人改，实现阶段不动 |

---

## 2. 目标目录与文件职责

```text
ios-client/
├── project.yml                      # XcodeGen 工程定义（含 ATS、bundle id、部署版本）
├── Scripts/
│   ├── build.sh                     # 构建到模拟器 + xcbeautify
│   ├── test.sh                      # 单测 + UI 测试
│   └── run.sh                       # 装到已启动的模拟器并拉起
├── Sources/
│   ├── App/
│   │   ├── FlomoTestApp.swift       # @main，注入 AppSettings
│   │   └── RootTabView.swift        # 三 Tab 骨架 + 连接失败横幅
│   ├── Core/
│   │   ├── Theme.swift              # 颜色/字号/间距令牌（与原型一一对应）
│   │   ├── APIClient.swift          # 唯一网络出口：baseURL、超时、解码、错误映射
│   │   ├── APIError.swift           # transport / api(code,message) / decoding 三分类
│   │   ├── Models.swift             # CaseBrief / CaseDetail / RunProgress / RunResults / Summary
│   │   ├── AppSettings.swift        # baseURL 持久化 + 连接状态缓存
│   │   ├── ServerStatus.swift       # /healthz 结果（connected / unreachable / unknown）
│   │   └── Polling.swift            # 通用轮询器：间隔、停止条件、scenePhase 暂停
│   ├── Components/
│   │   ├── StatusBadge.swift        # 排队中/执行中/通过/未通过/异常
│   │   ├── SeverityTag.swift        # P0 强对比 / P1 弱对比
│   │   ├── ToolTags.swift           # 工具标签 + 箭头序列
│   │   ├── FilterPill.swift         # 胶囊（默认/选中/可清除）
│   │   ├── MetricBand.swift         # 四格指标带（含 P0 红格）
│   │   ├── ProgressCard.swift       # 进度条 + 当前用例名
│   │   ├── HintBanner.swift         # info/warn/error/整宽横幅
│   │   ├── SkeletonRow.swift        # 骨架屏（行高与真实行一致）
│   │   ├── EmptyState.swift         # 一句话 + 一个主操作
│   │   └── DiffSection.swift        # 期望/实际上下排 + 差异行
│   └── Features/
│       ├── Cases/CaseListModel.swift、CaseListView.swift、CaseRowView.swift
│       ├── Cases/CaseDetailView.swift
│       ├── Runs/RunListModel.swift、RunListView.swift
│       ├── Runs/RunDetailModel.swift、RunDetailView.swift
│       ├── Result/CaseResultView.swift
│       ├── Settings/SettingsView.swift
│       └── Sheets/ModeConfirmSheet.swift、FilterSheet.swift
├── Tests/
│   ├── APIClientTests.swift         # 错误码映射、解码、URL 拼装
│   ├── ModelsTests.swift            # preview 截断、pass_rate 为 null 的渲染口径
│   └── PollingTests.swift           # 间隔与停止条件（用 Clock 注入）
└── UITests/
    └── CoreFlowsUITests.swift       # 三条主路径 + 空态 + 连接失败
```

职责红线：

- 只有 `APIClient` 允许构造 `URLRequest`；页面里出现 `URLSession` 即视为违规
- 只有 `AppSettings` 读写 `UserDefaults`
- 颜色/字号只能来自 `Theme`，页面里出现 `Color(red:...)` 字面量即视为违规
- 错误码 → 用户文案的映射只写在 `APIError` 的 `userMessage` / `action` 里

---

## 3. 里程碑与任务拆解

> 每个任务独立可验收；任务编号 `T<里程碑>.<序号>`，一次只做一个。

### M0 工程骨架（无业务逻辑，先让空壳跑起来）

**T0.1 生成工程并跑通空壳**

- 改动文件：`project.yml`、`Sources/App/FlomoTestApp.swift`、`Sources/App/RootTabView.swift`、`Sources/Core/Theme.swift`
- 实现要点：
  - `project.yml`：`deploymentTarget.iOS: "17.0"`、`PRODUCT_BUNDLE_IDENTIFIER: com.zengzini.flomotest`、两个 target（App / Tests）
  - Info.plist 用 XcodeGen `info.properties` 生成，必须含：
    ```yaml
    NSAppTransportSecurity:
      NSAllowsLocalNetworking: true
    UILaunchScreen: {}
    ```
  - `RootTabView`：`TabView` 三项（用例 / 执行记录 / 设置），每项包 `NavigationStack`
- 验收命令：
  ```bash
  cd ios-client && xcodegen generate
  xcodebuild -project FlomoTest.xcodeproj -scheme FlomoTest \
    -destination 'platform=iOS Simulator,name=iPhone 17 Pro' build | xcbeautify | tail -5
  ```
- DoD：`** BUILD SUCCEEDED **`；模拟器启动后 3 个 Tab 可切换，无崩溃。

**T0.2 构建/测试/运行三个脚本**

- 改动文件：`Scripts/build.sh`、`Scripts/test.sh`、`Scripts/run.sh`
- 实现要点：`set -euo pipefail`；`build.sh` 固定 destination 与 `xcbeautify`；`run.sh` 用 `xcrun simctl bootstatus -b` → `install` → `launch`
- 验收命令：
  ```bash
  ./Scripts/build.sh && ./Scripts/run.sh
  ```
- DoD：脚本可从任意目录执行成功；`echo $?` 为 0。

**T0.3 网络层与设置页打通 `/healthz`**

- 改动文件：`Core/APIClient.swift`、`Core/APIError.swift`、`Core/AppSettings.swift`、`Core/ServerStatus.swift`、`Features/Settings/SettingsView.swift`
- 实现要点：
  ```swift
  struct APIClient {
      var baseURL: URL
      var session: URLSession = .shared
      func send<T: Decodable>(_ path: String, method: String = "GET",
                              query: [String: String] = [:], body: Data? = nil) async throws -> T
  }
  ```
  - 超时 10 秒；非 2xx 先尝试解 `{error, code}`，失败则用状态码兜底
  - 设置页：地址 `TextField`（`.keyboardType(.URL)`、`.textInputAutocapitalization(.never)`）+「测试连接」按钮
  - 连接结果三态：绿色「已连接 · N 条用例」/ 红色「连接失败」/ 灰色「未检测」
- 验收命令：
  ```bash
  .venv/bin/python -m test_platform --port 8080 &   # 另开终端保持运行
  ./Scripts/run.sh    # 进设置页点测试连接
  ```
- DoD：真实后端返回 200 时显示「已连接 · 12 条用例」；把地址改成 `:9999` 后显示红色失败并给建议（服务未启动）。

### M1 用例列表与详情（只读）

**T1.1 数据模型与列表请求**

- 改动文件：`Core/Models.swift`、`Features/Cases/CaseListModel.swift`
- 实现要点：
  ```swift
  struct CaseBrief: Decodable, Identifiable {
      let id: String; let name: String; let category: String
      let severity: String; let expectedTools: [String]
      let inputPreview: String; let updatedAt: String; let enabled: Bool
  }
  struct CasePage: Decodable { let items: [CaseBrief]; let total: Int; let page: Int; let pages: Int }
  ```
  - `CodingKeys` 映射 snake_case；`CaseListModel` 状态机 `idle/loading/loaded/empty/failed`
  - 搜索 300ms 防抖（`Task.sleep` + 取消上一个 Task）
- 验收命令：`xcodebuild test -only-testing:FlomoTestTests/ModelsTests`
- DoD：真实接口返回 11/12 条并正确解码；`input_preview` 超过 80 字时按服务端值展示不二次截断。

**T1.2 列表页 UI（含四态与骨架屏）**

- 改动文件：`CaseListView.swift`、`CaseRowView.swift`、`Components/SkeletonRow.swift`、`Components/EmptyState.swift`
- 实现要点：`.searchable`、双行行高 ≥ 60pt、`List` + `.listRowInsets`；骨架屏行高与真实行一致；空态/搜索无结果文案按原型
- 验收命令：`./Scripts/run.sh` + 手工核对 4 态（空态用 `seed=False` 的后端实例）
- DoD：4 态均可复现；对照原型 P1 差异为零（行内容、排序、标签）。

**T1.3 筛选面板与多选态**

- 改动文件：`Components/FilterPill.swift`、`Sheets/FilterSheet.swift`、`CaseListView.swift`
- 实现要点：类别/级别各一个 `sheet`（`.presentationDetents([.medium])`）；多选用 `Set<String>`；底部工具栏 `safeAreaInset(edge: .bottom)`
- 验收命令：手工 + `xcodebuild test -only-testing:FlomoTestTests`（筛选参数拼装单测）
- DoD：组合筛选后请求参数正确；停用用例不可勾选；0 选中时按钮禁用。

**T1.4 用例详情页**

- 改动文件：`Features/Cases/CaseDetailView.swift`
- 实现要点：四个 `Section`；文本 `.textSelection(.enabled)`；底部 `safeAreaInset` 放主按钮；停用态顶部 `HintBanner(.warn)` + 按钮禁用
- 验收命令：手工点列表任意行进入，比对原型 P2
- DoD：只读、无编辑入口；停用用例按钮置灰且有原因。

### M2 触发执行（核心链路）

**T2.1 创建执行与错误码映射**

- 改动文件：`APIClient.swift`（POST body 编码）、`APIError.swift`、`Features/Cases/CaseListModel.swift`
- 实现要点：
  - 请求体 `{"case_ids": [...], "mode": "offline"|"real"}`
  - 错误码 → 动作映射表：

    | code | UI 行为 |
    |---|---|
    | `insufficient_balance` | 横幅提示 + 按钮「去充值说明/改用离线」；不跳进度页 |
    | `model_key_missing` | 同上，文案指向"服务端未配置 Key" |
    | `run_in_progress` | sheet 提示 + 按钮「查看当前执行」（跳 `current_run_id`） |
    | `case_not_found` | 提示 + 返回列表并刷新 |
    | `empty_selection` / `invalid_mode` | 兜底通用错误（客户端前置校验应拦住） |
    | `not_found` / 其它 | 通用「操作失败」+ 重试 |
- 验收命令：
  ```bash
  # 制造 409：先起一个执行，再点第二次
  xcodebuild test -only-testing:FlomoTestTests/APIClientTests
  ```
- DoD：6 个错误码各有单测；真实 409 时能跳到当前执行记录。

**T2.2 真实模式确认面板**

- 改动文件：`Sheets/ModeConfirmSheet.swift`
- 实现要点：`.presentationDetents([.height(280)])`；三个动作「开始执行 · N 条」「改用离线」「取消」；进入真实模式前先读设置页缓存的余额
- 验收命令：手工切换模式后执行，确认每次都弹
- DoD：离线模式绝不弹窗（零成本不该打扰）。

**T2.3 执行进度页与轮询**

- 改动文件：`Features/Runs/RunDetailModel.swift`、`RunDetailView.swift`、`Core/Polling.swift`
- 实现要点：
  ```swift
  // 终态停止；pass_rate 为 nil 时不渲染百分比
  while !Task.isCancelled && !progress.finished {
      try await Task.sleep(for: .seconds(1))
      progress = try await api.progress(runID)
  }
  ```
  - `scenePhase` 进入后台时取消 Task，回前台重新起
  - 执行中页**不放主按钮**，仅返回
- 验收命令：手工触发一条离线执行，观察进度从 0/12 到终态
- DoD：进度秒级更新；离开页面后停止请求（用 Charles/日志确认无轮询）。

**T2.4 执行记录列表**

- 改动文件：`Features/Runs/RunListModel.swift`、`RunListView.swift`
- 实现要点：行显示编号/徽标/时间/通过率/模式；存在执行中记录时 2 秒轮询，否则不轮询；空态给「新建执行」（跳用例列表选择态）
- 验收命令：手工 + 单测（轮询开关条件）
- DoD：无执行中记录时完全不发请求。

### M3 结果与失败排查

**T3.1 结果详情接口与指标带**

- 改动文件：`Core/Models.swift`、`RunDetailModel.swift`、`Components/MetricBand.swift`
- 实现要点：`summary` 字段解码；`p0_failed > 0` 时该格反白变红并显示结论行；`summary.finished == false` 时不渲染概览
- 验收命令：`xcodebuild test -only-testing:FlomoTestTests/ModelsTests`
- DoD：对照原型 P4-B，四项指标与红色警示格一致。

**T3.2 环境异常态**

- 改动文件：`RunDetailView.swift`、`Components/HintBanner.swift`
- 实现要点：`status == "error"` 或 `summary.error != nil` 时顶部整宽红色横幅；四格指标全部显示 `—`；底部主按钮变「重试这次执行」
- 验收命令：用余额为 0 的账户跑真实模式复现（或用 fixture）
- DoD：绝不出现 0% 通过率；异常与未通过在视觉上可区分。

**T3.3 用例结果详情页（核心屏）**

- 改动文件：`Features/Result/CaseResultView.swift`、`Components/DiffSection.swift`
- 实现要点：
  - 期望在上、实际在下（`VStack`），缺失项红描边
  - `kinds` → 中文标签映射：`missing/extra/changed/extra_readonly/no_answer`
  - `suggestion` 非空才显示浅黄块；`stdout` 用 `DisclosureGroup` + `ScrollView(.horizontal)` + `.textSelection(.enabled)`
  - 导航栏「分享」→ `ShareLink`
- 验收命令：手工点失败行进详情，比对原型 P5
- DoD：五个差异类型均有真实样例可看；复制/分享可用。

### M4 打磨与验收

**T4.1 深色模式与 Dynamic Type 校验**

- 改动文件：`Core/Theme.swift`（`Color` 用 asset catalog 或 `UIColor { trait in }` 动态色）
- 验收命令：模拟器 Settings → Developer → Dark Appearance；字体调到 XXL 走查
- DoD：无对比度问题；XXL 下不截断、不重叠（P0 标签、指标带、按钮）。

**T4.2 无障碍标签**

- 改动文件：各列表行与徽标
- 实现要点：`accessibilityLabel("DE-01 搜索命中，通过，耗时 1.4 秒")`；状态徽标不靠颜色单独表意
- 验收命令：VoiceOver 走查三条主路径
- DoD：每个可点元素有可读标签；状态可被朗读。

**T4.3 UI 测试与手工可用性**

- 改动文件：`UITests/CoreFlowsUITests.swift`、`Sources/Core/UITestMode.swift`（`-ui-testing 1` 时返回 fixture）
- 验收命令：
  ```bash
  ./Scripts/test.sh
  ```
- DoD：三条主路径 / 空态 / 连接失败 共 5 条 UI 用例稳定通过；手工可用性测试 3 人 × 3 任务完成率 ≥ 80%。

---

## 4. 接口契约（客户端消费口径）

> 字段定义以 [PRD §15](./PRD-test-platform.md) 为准，本节只写"客户端怎么用"。

| 调用 | 何时 | 客户端处理 |
|---|---|---|
| `GET /healthz` | 设置页"测试连接"、App 启动 | 取 `cases` 数字展示「已连接 · N 条用例」 |
| `GET /api/cases?q=&category=&level=&page=&page_size=` | 列表、搜索、筛选、刷新 | 只渲染 `input_preview`，完整输入在详情取 |
| `GET /api/cases/{id}` | 进详情 | 展示 4 组只读信息 |
| `POST /api/runs` | 执行（单条/批量） | 201 → 立即 push 进度页；错误按 §T2.1 映射 |
| `GET /api/runs/{id}` | 进度页 1s、记录页 2s | `pass_rate == nil` 时显示"进行中"，不显示百分比 |
| `GET /api/runs/{id}/results` | 结果页 | 渲染概览 + 逐条 + 差异 |

必须按 `code` 分支，**不得按 `error` 文案分支**（文案会改，码不会）。

---

## 5. 关键实现骨架

### 5.1 错误模型

```swift
enum APIError: Error {
    case transport(URLError)                 // 连不上：地址错/服务未启动
    case api(status: Int, code: String, message: String)
    case decoding(String)

    var userMessage: String { ... }          // 三段式文案，页面直接展示
    var recovery: RecoveryAction { ... }     // .retry / .openSettings / .backToList / .none
}
```

### 5.2 轮询器（可测）

```swift
struct Poller {
    var interval: Duration = .seconds(1)
    func run<T>(fetch: @escaping () async throws -> T,
                isDone: @escaping (T) -> Bool,
                onUpdate: @escaping (T) -> Void) async throws
}
```

`Tests/PollingTests.swift` 注入 `ContinuousClock` 的替身，断言：达到 `isDone` 后不再调用 `fetch`。

### 5.3 主题令牌（与原型一致）

```swift
enum Theme {
    static let ink = Color(hex: 0x1D4E63)
    static let inkLight = Color(hex: 0x22657F)
    static let pass = Color(hex: 0x1B7A4B)
    static let fail = Color(hex: 0xC0392B)
    static let warn = Color(hex: 0xA86400)
    static let running = Color(hex: 0x0A6ED1)
}
```

深色模式用 `Color(UIColor { trait in ... })` 返回 `#7FB3C6` 等对应值，不在视图里判断 `colorScheme`。

---

## 6. 脚本约定

```bash
# Scripts/build.sh
set -euo pipefail
cd "$(dirname "$0")/.."
xcodegen generate
xcodebuild -project FlomoTest.xcodeproj -scheme FlomoTest \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro' \
  build | xcbeautify

# Scripts/test.sh
set -euo pipefail
cd "$(dirname "$0")/.."
xcodebuild test -project FlomoTest.xcodeproj -scheme FlomoTest \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro' \
  -only-testing:FlomoTestTests -only-testing:FlomoTestUITests | xcbeautify

# Scripts/run.sh
set -euo pipefail
DEV=$(xcrun simctl list devices available | grep "iPhone 17 Pro (" | grep -oE "[0-9A-F-]{36}" | head -1)
xcrun simctl bootstatus "$DEV" -b
APP=$(xcodebuild -showBuildSettings -scheme FlomoTest 2>/dev/null | awk '/BUILT_PRODUCTS_DIR/{d=$3}/FULL_PRODUCT_NAME/{n=$3}END{print d"/"n}')
xcrun simctl install "$DEV" "$APP"
xcrun simctl launch "$DEV" com.zengzini.flomotest
```

静态检查（每次提交前）：

```bash
cd ios-client && swiftlint lint --strict Sources
```

---

## 7. 测试计划

### 7.1 单元测试（`Tests/`）

| 文件 | 覆盖 |
|---|---|
| `APIClientTests` | URL 查询参数拼装、snake_case 解码、6 个错误码映射、超时归为 transport、非 2xx 无 JSON 体时兜底 |
| `ModelsTests` | `pass_rate == nil` 不出百分比、`p0_failed` 警示条件、`kinds` 空数组表示一致、`input_preview` 原样使用 |
| `PollingTests` | 到达终态后停止、取消立即退出、间隔可注入 |

### 7.2 UI 测试（`UITests/`，走 `-ui-testing 1` 假数据）

| 用例 | 断言 |
|---|---|
| 跑单条 | 列表 → 点执行 → 进度页出现 → 终态显示通过率 |
| 跑一批 | 选择 2 条 → 底部按钮显示 (2) → 进度页 total=2 |
| 看失败 | 结果页点失败行 → 差异段出现「缺失」 |
| 空列表 | 显示「还没有用例」且有一个主操作 |
| 连接失败 | 显示红色「连接失败」+ 建议文案 |

### 7.3 门禁口径

| 项 | 要求 |
|---|---|
| `swiftlint --strict` | 零告警 |
| 单测 | 全绿，且上述 3 个文件的核心分支均被覆盖 |
| UI 测试 | 5 条全绿，连续跑 2 次不 flaky |
| 手工可用性 | 3 人 × 3 任务，独立完成率 ≥ 80%，无"卡住 > 60 秒" |
| 视觉一致性 | 与 `ui-prototype/ios/index.html` 逐屏对比，偏差仅允许系统控件固有差异 |

---

## 8. 不作范围（本轮明确不做）

iPad/横屏、登录、用例增删改、趋势图、推送、离线缓存、多语言、Widget、真机分发、
CI 接入（GitHub Actions）、接口改动。

---

## 9. 验收清单（逐条勾）

| # | 验收项 | 对应需求 | 判定 |
|---|---|---|---|
| 1 | 设置页可改地址、测试连接显示「已连接 · N 条用例」 | FR-1.1/1.2 | 手工 |
| 2 | 列表支持搜索、类别/级别筛选、组合生效 | FR-2.2/2.3 | 手工 + 单测 |
| 3 | 列表 4 态齐全，行高与原型一致 | FR-2.9 | 手工比对 |
| 4 | 详情只读、底部按钮可执行、停用态拦截 | FR-3.1–3.6 | 手工 |
| 5 | 单条执行 1 步进入进度页（≤500ms） | FR-4.1 | 计时 |
| 6 | 批量执行 3 步完成，0 选中禁用 | FR-2.6/4.5 | 手工 |
| 7 | 真实模式必弹成本确认 | FR-4.2 | 手工 |
| 8 | 6 个错误码各有正确文案与动作 | FR-4.3/4.4 | 单测 + 手工复现 409 |
| 9 | 进度每秒更新、终态停止轮询 | FR-5.1/5.2 | 日志观察 |
| 10 | 概览指标带正确，P0 失败反白 | FR-6.1/6.2 | 手工 |
| 11 | 环境异常显示「—」与红色横幅 | FR-6.3 | 手工 |
| 12 | 差异上下排，五类标签齐全 | FR-6.5 | 手工比对 P5 |
| 13 | 复制与分享可用 | FR-6.8 | 手工 |
| 14 | 深色模式与 XXL 字号不破版 | NFR | 手工 |
| 15 | VoiceOver 可读通三条主路径 | NFR | 手工 |
| 16 | 现有 Python 代码零改动 | 硬约束 | `git status` |

---

## 10. 里程碑依赖图

```text
M0（骨架）
 └─▶ M1（用例列表/详情）  ←── 依赖 /api/cases 已冻结
       └─▶ M2（触发执行/进度）  ←── 依赖 POST /api/runs 与进度字段
             └─▶ M3（结果与失败排查）  ←── 依赖 /results
                   └─▶ M4（打磨与验收）
```

关键路径：M0.3（网络层）→ M2.1（创建执行）→ M3.3（结果详情）。其余任务可并行。

---

## 11. 已知限制（必须写进设置页"关于"，不能只说给开发听）

| 限制 | 用户可见说明 |
|---|---|
| 仅模拟器/本地网络 | 「当前版本面向本地服务，手机访问电脑需同一局域网」 |
| 不支持用例编辑 | 「用例维护请在 Web 端进行」 |
| 执行期间不能发起新任务 | 「上一批未结束时无法开始新的执行」 |
| 真实模式有费用 | 「将调用真实模型，产生 token 消耗，余额不足会自动拦截」 |
| 无离线缓存 | 「断网时无法查看历史结果」 |
