---
id: ios-client
status: doing          # 范围与验收已确认（2026-12-22）；T0.1–T0.3、T1.1 已完成，按 T 顺序施工
owner: zengzini
updated: 2026-12-22
sources:
  - PRD-ios-client.md §1–§12（目标/范围/FR-1~FR-7/接口缺口/交付阶段）
  - PRD-test-platform.md §15（5 个 JSON 接口契约，唯一事实源）
  - DEV-PLAN-ios-client.md §3（任务级拆解与实现要点，本文件不复制）
  - ui-prototype/ios/index.html（P1 列表五态、P2 详情、P3 执行记录、P4-A/B 执行详情、P5 差异详情、P6 设置）
---

# iOS 客户端（只读查用例 / 触发执行 / 看结果）规格

## 1. 目标

在 iPhone 17 Pro 模拟器上，用 SwiftUI 客户端直连本机 8080 服务，跑通「查用例 → 触发执行 → 看结果」三条主路径；所有数据只走 PRD §15 已冻结的 5 个 JSON 接口，工程零第三方依赖。

## 2. 范围

**做**

- 新增独立工程 `ios-client/`（XcodeGen 生成 `.xcodeproj`），iOS 17.0 部署目标，ATS 仅放行 `NSAllowsLocalNetworking`
- 消费 PRD §15 的 5 个接口：`GET /api/cases`、`GET /api/cases/{id}`、`POST /api/runs`、`GET /api/runs/{id}`、`GET /api/runs/{id}/results`；另用既有 `GET /healthz` 做连通性检测
- 三 Tab 导航：用例 / 执行记录 / 设置；用例与结果**只读**
- 默认离线模式；切真实模式必须二次确认（防误烧 token）
- 轮询：执行进度 1s、记录列表 2s，进终态立刻停；离开页面/进后台取消
- 错误一律按 `code` 分支（`insufficient_balance` / `model_key_missing` / `run_in_progress` / `case_not_found` / `empty_selection` / `invalid_mode` / `not_found`），文案用三段式
- 环境异常态（`status=error`）四格指标显示 `—`，绝不显示 0%

**不做**（不做项必须有，否则范围等于没定）

- 用例增删改、复制、启停——手机端只读（PRD-ios-client §3 不做）
- 服务端任何改动：接口已冻结，见 `specs/api-json/spec.md`；若必须改，另开 spec
- 登录/多用户/权限（服务端无鉴权）
- 真机部署、TestFlight、App Store 上架
- 「重跑失败用例」子集重跑 → 本轮只提供「重试这次执行」（整批重跑）
- 深色全量适配与 VoiceOver 全量走查 → 只在 M4 抽查（见 §6 偏差表，若要求提前请驳回本条）
- 引入任何第三方库（网络/图表/依赖注入均用系统能力）

## 3. 验收

| # | 验收项 | 判定方式（可直接执行） |
|---|---|---|
| A1 | 空壳可构建、可启动，三 Tab 可切换无崩溃 | `cd ios-client && xcodegen generate && xcodebuild -project FlomoTest.xcodeproj -scheme FlomoTest -destination 'platform=iOS Simulator,name=iPhone 17 Pro' build \| xcbeautify \| tail -5` → `** BUILD SUCCEEDED **`，再 `./Scripts/run.sh` |
| A2 | 设置页连通真实后端 | 后端 `.venv/bin/python -m test_platform --port 8080` 运行中，点「测试连接」显示「已连接 · N 条用例」且 N == `/healthz` 的 `cases`；把地址改 `:9999` 显示红色失败并给可行动建议 |
| A3 | 列表与详情字段正确 | 列表页条目数与 `curl -s 'http://127.0.0.1:8080/api/cases'` 的 `total` 一致；搜索/类别/级别组合筛选后 `total` 与接口一致；进入详情无编辑入口 |
| A4 | 触发执行成功 | 选 1 条离线执行 → 抓包/日志显示 `POST /api/runs` 返回 **201**，进度页 1s 刷新直到 `finished=true` |
| A5 | 错误码六分支各有单测 | `xcodebuild test -only-testing:FlomoTestTests/APIClientTests` 全绿（`insufficient_balance`、`model_key_missing`、`run_in_progress`、`case_not_found`、`empty_selection`、`invalid_mode`） |
| A6 | 结果页口径与原型一致 | 对照 P4-B：`finished=false` 不渲染通过率；`summary.error != nil` 或 `status=error` 时四格全 `—` 且顶部红色横幅；`diffs[].kind=="ok"` 且 `kinds==[]` 时显示一致 |
| A7 | 轮询会停 | 进终态后 dump 网络日志，确认不再有 `GET /api/runs/{id}`；离开页面同样停止 |
| A8 | 未污染服务端 | `git status --porcelain` 不含 `test_platform/`、`tests/`、`deepeval_test/` 的修改；`.venv/bin/pytest test_platform/tests -q --cov=test_platform --cov-fail-under=80` 仍 113 passed |

## 4. 任务

> 实现要点、代码骨架、脚本内容见 `DEV-PLAN-ios-client.md` §3/§5/§6；此处只列"改哪个文件、用什么命令验收"。

| T | 任务 | 改动文件（`ios-client/` 下） | 依赖 | 验收命令 |
|---|---|---|---|---|
| T0.1 | 生成工程跑通空壳 | `project.yml`、`Sources/App/FlomoTestApp.swift`、`RootTabView.swift`、`Core/Theme.swift` | — | `xcodegen generate` + `xcodebuild build` |
| T0.2 | 构建/测试/运行脚本 | `Scripts/build.sh`、`test.sh`、`run.sh` | T0.1 | `./Scripts/build.sh && ./Scripts/run.sh` |
| T0.3 | 网络层 + 设置页打通 `/healthz` | `Core/APIClient.swift`、`APIError.swift`、`AppSettings.swift`、`ServerStatus.swift`、`Features/Settings/SettingsView.swift` | T0.1 | 手工：A2 |
| T1.1 | 数据模型与列表请求 | `Core/Models.swift`、`Features/Cases/CaseListModel.swift` | T0.3 | `xcodebuild test -only-testing:FlomoTestTests/ModelsTests` |
| T1.2 | 列表页四态 + 骨架屏 | `CaseListView.swift`、`CaseRowView.swift`、`Components/SkeletonRow.swift`、`EmptyState.swift` | T1.1 | `./Scripts/run.sh` 手工核对 P1 五态 |
| T1.3 | 筛选面板与多选态 | `Components/FilterPill.swift`、`Sheets/FilterSheet.swift`、`CaseListView.swift` | T1.2 | 筛选参数拼装单测 + 手工 |
| T1.4 | 用例详情页 | `Features/Cases/CaseDetailView.swift` | T1.1 | 手工比对 P2（含停用态） |
| T2.1 | 创建执行与错误码映射 | `APIClient.swift`、`APIError.swift`、`CaseListModel.swift` | T1.1 | `xcodebuild test -only-testing:FlomoTestTests/APIClientTests`（A5） |
| T2.2 | 真实模式确认面板 | `Sheets/ModeConfirmSheet.swift` | T2.1 | 手工：真实模式必弹、离线绝不弹 |
| T2.3 | 执行进度页与轮询 | `Features/Runs/RunDetailModel.swift`、`RunDetailView.swift`、`Core/Polling.swift` | T2.1 | 手工：A4 + A7 |
| T2.4 | 执行记录列表 | `Features/Runs/RunListModel.swift`、`RunListView.swift` | T2.3 | 轮询开关单测 + 手工 |
| T3.1 | 结果接口与指标带 | `Core/Models.swift`、`RunDetailModel.swift`、`Components/MetricBand.swift` | T2.3 | `xcodebuild test -only-testing:FlomoTestTests/ModelsTests` + 对照 P4-B |
| T3.2 | 环境异常态 | `RunDetailView.swift`、`Components/HintBanner.swift` | T3.1 | 余额为 0 或 fixture 复现（A6） |
| T3.3 | 用例结果详情页 | `Features/Result/CaseResultView.swift`、`Components/DiffSection.swift` | T3.1 | 手工比对 P5；五种 `kind` 各有样例 |
| T4.1 | 深色与 Dynamic Type 抽查 | `Core/Theme.swift` | T1.2–T3.3 | 模拟器深色 + XXL 字体走查 |
| T4.2 | 无障碍标签 | 各列表行与徽标 | T4.1 | VoiceOver 走三条主路径 |
| T4.3 | UI 测试与手工可用性 | `UITests/CoreFlowsUITests.swift`、`Sources/Core/UITestMode.swift` | T4.2 | `./Scripts/test.sh`；5 条 UI 用例稳定通过 |

## 5. 证据

| 日期 | T | 命令 | 结果摘要 | 结论 |
|---|---|---|---|---|
| 2026-12-22 | T0.1 | `xcodegen generate` | 生成 `FlomoTest.xcodeproj`（App + Tests 两个 target、iOS 17.0、ATS 仅 `NSAllowsLocalNetworking`） | 通过 |
| 2026-12-22 | T0.1 | `xcodebuild -scheme FlomoTest -destination 'platform=iOS Simulator,name=iPhone 17 Pro' build` | `** BUILD SUCCEEDED **`，无 error/warning（仅 AppIntents 无依赖的常规提示） | 通过 |
| 2026-12-22 | T0.1 | `simctl install` + `launch com.zengzini.flomotest` | PID 41289 启动，4s 后进程仍存活（`launchctl list` 可见），`DiagnosticReports` 无崩溃日志 | 通过 |
| 2026-12-22 | T0.1 | `simctl io screenshot` | 截图可见三个 Tab（用例/执行记录/设置）与墨青占位页，导航标题正确 | 通过（Tab 点击切换留 T4.3 UI 测试断言，本轮只做目视） |
| 2026-12-22 | T0.2 | 在 `/tmp` 下 `bash …/Scripts/build.sh` | `Build Succeeded`（脚本自切工程根，证明可从任意目录执行） | 通过 |
| 2026-12-22 | T0.2 | 在 `/tmp` 下 `bash …/Scripts/run.sh` | 自动找到 iPhone 17 Pro（UDID 由 awk 解析）、安装并拉起，PID 41961，退出码 0 | 通过（修掉了 `-showBuildSettings` 缺 `-destination` 的坑） |
| 2026-12-22 | T0.2 | 在 `/tmp` 下 `bash …/Scripts/test.sh` | `Executed 1 test, 0 failures` → `Test Succeeded` | 通过 |
| 2026-12-22 | T0.3 | `bash ios-client/Scripts/test.sh` | 16 passed：`APIClientTests` 7 条（解码/六类错误/URL 拼装/超时/Content-Type）、`AppSettingsTests` 8 条、Smoke 1 条 | 通过 |
| 2026-12-22 | T0.3 | `TEST_RUNNER_LIVE_SERVER_URL=http://127.0.0.1:8080 bash Scripts/test.sh` | `testLiveHealthCheckAgainstRealServer` 通过：模拟器真实请求宿主 `/healthz` → `{"status":"ok","db":"ok","cases":12}` → 状态 `.connected(cases: 12)` | 通过（同时验证 ATS `NSAllowsLocalNetworking` 生效，打桩测试绕不过这一点） |
| 2026-12-22 | T0.3 | `curl -m 3 http://127.0.0.1:8080/healthz` | `http=200`、`{"status":"ok","db":"ok","cases":12}`，与客户端解码结果一致 | 通过 |
| 2026-12-22 | T1.1 | `xcodebuild test -only-testing:FlomoTestTests/ModelsTests` | Executed 11 tests, 1 skipped（联调那条未开门控）, 0 failures：snake_case 全字段映射、120 字 preview 不二次截断、`loaded`/`empty`/`failed`（500、解码失败、client 为 nil）五分支、请求参数 `page=1&page_size=50&q=<百分号编码>`、三次连续输入只发 1 次请求、旧响应不覆盖新响应、`cancelPending` 后 0 请求 | 通过 |
| 2026-12-22 | T1.1 | `TEST_RUNNER_LIVE_SERVER_URL=http://127.0.0.1:8080 xcodebuild test -only-testing:FlomoTestTests/ModelsTests` | 12 passed / 0 skipped：模拟器真实请求 `/api/cases` → 解码 12 条，`items.count == min(total,50) == 12`，编号无重复 | 通过（DoD「真实接口返回 12 条并正确解码」已自动化） |
| 2026-12-22 | T1.1 | `bash Scripts/test.sh`（全量） | 28 tests、2 skipped（两条 `LIVE_SERVER_URL` 门控）、0 failures | 通过（T0.x 的 16 条无回归） |
| 2026-12-22 | T1.1 | `git status --porcelain` | 仅 `?? ios-client/Sources/Core/Models.swift`、`?? ios-client/Sources/Features/Cases/`、`?? ios-client/Tests/ModelsTests.swift`，无已跟踪文件被改 | 通过（G3） |

## 6. 偏差与决策

| 日期 | 原规格 | 实际做法 | 原因 |
|---|---|---|---|
| 2026-12-22 | PRD Q3 的「重跑失败用例」 | 本轮只做「重试这次执行」（整批） | 子集重跑需服务端支持 `case_ids` 过滤 + 新接口语义，属新功能，另开 spec |
| 2026-12-22 | 深色/无障碍排在 M4 | 保持 M4，不提前 | 先保证 P0 三条主路径可用；若验收要求「深色必须全覆盖」则需调整，开工前确认 |
| 2026-12-22 | 规范要求六块含证据 | 本 spec 证据表随每个 T 追加 | 未完工前不得标 `done`；G5 禁止空证据 |
| 2026-12-22 | T0.1 改动文件只列 4 个 | 追加 `Tests/SmokeTests.swift`、`ios-client/.gitignore` | 单测 target 必须至少一个源文件才能链接；`.xcodeproj` 与生成的 `Info.plist` 属构建产物，不入库 |
| 2026-12-22 | `DEV-PLAN §6` 的 `run.sh` 取 app 路径方式 | 改为带 `-destination` 的 `-showBuildSettings` | 实测不带 `-destination` 会解析到 `Debug-iphoneos` 导致 `simctl install` 报 `No such file`；已在 T0.2 修正 |
| 2026-12-22 | 脚本应可直接 `./Scripts/xx.sh` 执行 | 无需人工处理，脚本落盘即 `755` | 更正 T0.2 时的判断：当时误以为缺可执行位，实测磁盘模式为 `rwxr-xr-x`，直接执行通过；T0.3 提交时把索引模式从 `100644` 修正为 `100755` |
| 2026-12-22 | T0.3 改动文件 5 个 | 追加 `FlomoTestApp.swift`、`RootTabView.swift` 两处最小改动 | `AppSettings` 必须从根注入，否则设置页与后续列表页各持一份状态 |
| 2026-12-22 | T0.3 验收含"点按钮看三态" | 增加一条不打桩的联调用例（`LIVE_SERVER_URL` 门控），UI 点击仍待人工 | `URLProtocol` 桩绕过 ATS，只有真连才能证明 `NSAllowsLocalNetworking` 配对了；点击动作无法脚本化，留 30 秒人工确认 |
| 2026-12-22 | `test.sh` 只跑测试 | 追加 `xcodegen generate` | 新增源文件不在旧工程里，表现为 `cannot find 'AppSettings' in scope`；已实测踩到 |
| 2026-12-22 | T1.1 改动文件 2 个 | 追加 `Tests/ModelsTests.swift` | 验收命令本身就指向 `-only-testing:FlomoTestTests/ModelsTests`，没有测试文件则该命令跑不出用例（G5 会因空证据拦截） |
| 2026-12-22 | T1.1 实现要点只写"防抖 300ms" | 追加请求令牌 `generation`，过期响应整包丢弃 | 防抖只减少请求数、不保证响应顺序：快速改关键词时旧响应后到会把列表刷回上一次结果，且本地几乎复现不出来；单测 `testStaleResponseDoesNotOverwriteNewerState` 已锁死该行为 |
| 2026-12-22 | T1.1 验收只列桩测试 | 追加 `LIVE_SERVER_URL` 门控的真实接口用例 | 桩绕过了 ATS 与真实 JSON，只有真连才能证明"服务端字段与模型对得上"；沿用 T0.3 已有的门控模式，不影响默认 `test.sh` 的离线可跑性 |
| 2026-12-22 | 测试桩各自定义 | `ModelsTests` 直接复用 `APIClientTests.swift` 里的 `StubURLProtocol` | 同一个 target 内重复定义两份 `URLProtocol` 会让 `protocolClasses` 命中哪个变得不确定；复用也避免以后改桩要改两处 |
