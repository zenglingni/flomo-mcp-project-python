---
id: ios-client
status: doing          # 已交付：T0.1–T0.3、T1.1–T1.3、T2.1–T2.4、T3.1/T3.3、T4.0–T4.3（证据见 §5，66 条）
                       # 未闭合：T1.4 用例详情页、T3.2 结果页异常态四格降级、VoiceOver 走查与可用性测试（须人工）
                       # 依据 G5，未闭合即不标 done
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
| T2.4 | 执行记录列表（含服务端 `GET /api/runs`） | `test_platform/api.py`、`test_platform/tests/test_api_json.py`、`Features/Runs/RunListModel.swift`、`RunListView.swift` | T2.3 | `.venv/bin/pytest test_platform/tests/test_api_json.py -q` + 轮询开关单测 + 手工 |
| T4.0 | 设置页补全（FR-1.5：余额 + 关于；含服务端 `GET /api/balance`） | `test_platform/api.py`、`test_platform/tests/test_api_json.py`、`Core/Models.swift`、`Features/Settings/SettingsView.swift` | T2.4 | `.venv/bin/pytest test_platform/tests/test_api_json.py -q` + 余额解码单测 + 手工 |
| T2.2 | 真实模式确认面板 | `Features/Cases/ModeConfirmSheet.swift`、`CaseListModel.swift`、`CaseListView.swift` | T4.0 | 单测（离线不弹 / 余额拦截 / 模式进请求体）+ 手工 |
| T4.1 | 深色模式与 Dynamic Type | `Core/Theme.swift`、`Components/FilterPill.swift`、`MetricBand.swift`、`CaseRowView.swift`、`CaseListView.swift` | T2.2 | `xcrun simctl ui <udid> appearance dark` 截图 + `content_size extra-extra-extra-large` 截图 |
| T4.3 | UI 测试与手工可用性 | `Core/UITestMode.swift`、`UITests/CoreFlowsUITests.swift`、`project.yml`、`Scripts/test.sh` | T4.1 | `bash Scripts/test.sh all`（61 单测 + 6 UI 用例） |
| T4.2 | 无障碍标签 | `Components/MetricBand.swift`、`DiffSection.swift`、`FilterPill.swift`、`CaseRowView.swift`、`RunListView.swift`、`RunDetailView.swift` | T4.3 | `bash Scripts/test.sh all`（不回归）+ VoiceOver 人工走查 |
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
| 2026-12-22 | T1.2 | `xcodebuild build` | `** BUILD SUCCEEDED **`，新增 4 个视图文件编译零 warning（仅 AppIntents 无依赖的常规提示） | 通过 |
| 2026-12-22 | T1.2 | `bash Scripts/test.sh` | Executed 33 tests, 2 skipped, 0 failures：新增 `CaseRowFormattingTests` 5 条（工具中文名映射、空工具显式写"不调用工具"、未知工具原样回退、`MM-dd` 切分、畸形日期原样返回） | 通过 |
| 2026-12-22 | T1.2 | `bash Scripts/run.sh` + `simctl io screenshot` | 列表页真实数据渲染：绿点 + 等宽编号 + 名称 + 类别/P0 深底/工具蓝字等宽/`12-22`，行高 72pt 与骨架一致；搜索框常驻、提示「搜索名称或指令」 | 通过（有数据态） |
| 2026-12-22 | T1.2 | 改 App 沙盒 `server.baseURL=http://127.0.0.1:9999` 后重启 + 截图 | 失败态正确渲染：标题「加载失败」+「连接失败：无法连接服务器…请确认服务已启动」+ 主按钮「重试」，无白屏、无错位 | 通过（失败态） |
| 2026-12-22 | T1.2 | 恢复 `server.baseURL=8080` 后重启 + 截图 | 列表恢复 12 条正常展示，失败态无残留 | 通过 |
| 2026-12-22 | T1.2 | 空态 / 搜索无结果 | 未截图核对 | **未验证**：两种空态共用同一 `EmptyState` 组件（失败态截图已证组件渲染正常），文案分支由状态机单测覆盖；模拟器内点击输入无自动化工具（`idb` 未安装），留人工或 T4.3 UI 测试补齐（见偏差表） |
| 2026-12-22 | T1.2 修复 | 实机操作反馈「没法刷新」+ 截图 | 根因：页脚写着"下拉可刷新"，但用户停在列表**底部**，向下拖只会往回滚，手势不触发刷新；且页面无其它刷新入口 | 已修（见偏差表三条）：导航栏加刷新按钮、页脚改为「共 N 条」、同关键词重载改为静默刷新 |
| 2026-12-22 | T1.2 修复 | `bash Scripts/test.sh` | Executed 34 tests, 2 skipped, 0 failures：新增 `testReloadUpdatesDataInPlace`（第二次加载原地更新条数、`isRefreshing` 必复位、状态保持 `.loaded`） | 通过 |
| 2026-12-22 | T1.2 修复 | `bash Scripts/run.sh` + 截图 | 导航栏右上角出现刷新按钮（圆形 ↻），列表加载后不再转圈 | 通过（按钮点击留人工，逻辑由上述单测覆盖） |
| 2026-12-22 | T1.3 | `xcodebuild build` | `** BUILD SUCCEEDED **`，`FilterPill` / `FilterSheet` 编译零 warning | 通过 |
| 2026-12-22 | T1.3 | `bash Scripts/test.sh` | Executed 37 tests, 2 skipped, 0 failures：新增 3 条筛选参数单测（组合筛选进查询串、空筛选不发参数、筛选与搜索叠加） | 通过 |
| 2026-12-22 | T1.3 | `curl '…/api/cases?category=边界场景&level=P1&page=1&page_size=50&q='` | `total=2`，返回 `DE-02`、`DE-08` 均为 `边界场景/P1`，证明客户端参数名与服务端一致 | 通过 |
| 2026-12-22 | T1.3 | `bash Scripts/run.sh` + 截图 | 搜索框下方出现三个胶囊：`类别 ⌄`、`级别 ⌄`、`共 12 条`，固定在列表上方不随滚动移动 | 通过（面板与改选交互留人工，见偏差表） |
| 2026-12-22 | T1.3 | 多选态（勾选/全选/底部执行栏/0 选中置灰） | 本轮未实现 | **推迟**：见偏差表首条 |
| 2026-12-22 | T2.1 | `xcodebuild test -only-testing:FlomoTestTests/APIClientTests` | Executed 10 tests, 0 failures：新增 3 条覆盖 6 个错误码 → `switchToOffline` / `showCurrentRun(runID:)` / `refreshList` / `retry`；409 解出 `current_run_id=7`；transport/decoding 兜底 retry | 通过（A5） |
| 2026-12-22 | T2.1 | `xcodebuild test -only-testing:FlomoTestTests/ModelsTests` | Executed 21 tests, 1 skipped, 0 failures：停用用例不可勾选、0 选中不发请求、提交体 `case_ids` 排序后为 `["DE-01","DE-03"]` 且 `mode=offline`、成功后清空勾选、409 文案带 `#9` 且保留勾选、余额不足映射 `switchToOffline` | 通过 |
| 2026-12-22 | T2.1 | `curl -X POST /api/runs -d '{"case_ids":["DE-02"],"mode":"offline"}'` | `http=201`，`{"run_id":34,"accepted":1,"mode":"offline"}`，与 `CreateRunResponse` 解码字段一致 | 通过 |
| 2026-12-22 | T2.1 | `bash Scripts/test.sh` | Executed 45 tests, 2 skipped, 0 failures（较 T1.3 的 37 条新增 8 条） | 通过 |
| 2026-12-22 | T2.1 | `bash Scripts/run.sh` + 截图 | 导航栏左上出现「选择」、右上刷新按钮保留；列表与筛选胶囊正常 | 通过（进入多选态后的勾选/全选/执行栏交互留人工，逻辑由单测覆盖） |
| 2026-12-22 | T2.3 | `xcodebuild build` | `** BUILD SUCCEEDED **`，`Polling` / `RunDetailModel` / `RunDetailView` 零 warning | 通过 |
| 2026-12-22 | T2.3 | `bash Scripts/test.sh` | Executed 50 tests, 2 skipped, 0 failures：新增 `PollingTests` 5 条——未结束时 `pass_rate` 解成 `nil`、终态后仅 2 次请求即停、`stop()` 后计数不再增长、终态后 `start()` 不再轮询、失败即停且 `retry()` 可恢复 | 通过（A7 已自动化） |
| 2026-12-22 | T2.3 | `curl /api/runs/34` | `{"id":34,"status":"passed","done":1,"total":1,"finished":true,"pass_rate":100,"current":null,...}`，字段与 `RunProgress` 完全对齐 | 通过 |
| 2026-12-22 | T2.3 | `bash Scripts/run.sh` | 安装启动成功；进度页需从列表「执行选中」进入，点击无法脚本化 | **未截图**：页面渲染未见人眼确认，交互逻辑由单测覆盖（见偏差表） |
| 2026-12-22 | T3.1 | `xcodebuild build` | `** BUILD SUCCEEDED **`，`MetricBand` / `RunResults` 零 warning | 通过 |
| 2026-12-22 | T3.1 | `bash Scripts/test.sh` | Executed 52 tests, 2 skipped, 0 failures：新增结果解码（P0 失败计数、`p0_failed_cases`、中文 `kind_labels`、`latency_ms`）与「终态只拉一次结果」两条；同时修正 2 条旧断言（`/results` 请求不该算进轮询计数） | 通过 |
| 2026-12-22 | T3.1 | `curl /api/runs/34/results` | `summary` 10 个字段（`p0_failed/p0_failed_cases/pass_rate/elapsed_ms/error/finished`）与 `results` 15 个字段（含 `kinds/kind_labels/latency_ms`）与 `RunResults` 完全对齐 | 通过 |
| 2026-12-22 | T3.1 | `bash Scripts/run.sh` | 安装启动成功，列表与筛选正常 | 通过；**指标带视觉未截图**（同 T2.3：进度页不可脚本化进入） |
| 2026-12-22 | T3.3 | `xcodebuild build` | `Build Succeeded`，`DiffSection` / `CaseResultView` / `StatusBadge` 零 warning | 通过 |
| 2026-12-22 | T3.3 | `bash Scripts/test.sh` | Executed 54 tests, 2 skipped, 0 failures：新增真实失败样本解码（`diffs.kind=missing`、`answer=null`、`trace` 单步、`stdout` 行数）与老记录缺字段降级为空数组两条 | 通过 |
| 2026-12-22 | T3.3 | `curl /api/runs/27/results`（真实失败批次，11 条全失败） | 确认契约：`diffs=[{expected,actual,kind}]`、`trace=[{step,tool,arguments,ok}]`、`kinds/kind_labels` 成对、`stdout` 为多行文本；`kind` 取值与 `judging.KIND_LABELS` 一致（ok/missing/extra/changed/extra_readonly/no_answer） | 通过 |
| 2026-12-22 | T3.3 | `bash Scripts/run.sh` + 人工对比 P5 | 安装启动成功 | **未截图**：需从「逐条结果」点进，点按不可脚本化（见偏差表） |
| 2026-12-22 | T2.4 | `.venv/bin/pytest test_platform/tests/test_api_json.py -q` | 22 passed：新增 2 条（列表字段契约、终态标记与 `pass_rate`）；`ruff check test_platform` 全绿 | 通过 |
| 2026-12-22 | T2.4 | `curl http://127.0.0.1:8081/api/runs?page_size=2`（临时实例，避免干扰 8080） | `total=34`，返回 `{"id":34,"status":"passed","total":1,"pass_rate":100,"started_at":"2026-12-22 16:33:54","finished":true}`，字段与 `RunSummary` 对齐 | 通过 |
| 2026-12-22 | T2.4 | `bash Scripts/test.sh` | Executed 57 tests, 2 skipped, 0 failures（新增 3 条轮询开关用例）；连跑 3 次全绿 | 通过 |
| 2026-12-22 | T2.4 | 轮询开关（A6/DoD） | 全部终态 → 只发 1 次请求；有执行中 → 第 3 次转终态后立即停；空列表 → 1 次后进空态 | 通过（自动化） |
| 2026-12-22 | T2.4 | `bash Scripts/run.sh` | 安装启动成功；需重启 8080 服务后新路由才生效 | 通过；**列表视觉未截图**（Tab 可切换但点按不可脚本化） |
| 2026-12-22 | T4.0 | `.venv/bin/pytest test_platform/tests/test_api_json.py -q` | 23 passed（新增余额契约 1 条：`state/available/total/currency/error/blocks_execution` 六字段）；`ruff` 全绿 | 通过 |
| 2026-12-22 | T4.0 | `bash Scripts/test.sh` | Executed 58 tests, 2 skipped, 0 failures（新增余额四态解码） | 通过 |
| 2026-12-22 | T4.0 | `bash Scripts/run.sh` | 安装启动成功，设置页新增「模型账户余额」「关于」两段 | 通过；**视觉未截图**（见偏差表） | **待人工**：需重启 8080 后进设置页看余额 |
| 2026-12-22 | T2.2 | `bash Scripts/test.sh` | Executed 61 tests, 2 skipped, 0 failures：新增 3 条——离线不弹确认、余额 `blocks_execution` 驱动面板禁用、真实模式请求体 `mode=real` / 切离线后 `mode=offline` | 通过 |
| 2026-12-22 | T2.2 | 手工：切真实模式 → 点执行 | 预期弹面板「使用真实模型执行？」+ 余额行 + 三个动作 | **待人工**：面板需点按触发，`simctl` 无法点击 |
| 2026-12-22 | T4.1 | `xcrun simctl ui … appearance dark` + 截图 | 列表页深色：背景分层正常，编号浅青可读，P0 胶囊/工具蓝字/日期灰字对比度达标 | 通过（首轮截图即暴露问题，见偏差表） |
| 2026-12-22 | T4.1 | `xcrun simctl ui … content_size extra-extra-extra-large` + 截图 | 3XL 字号下筛选胶囊、编号、P0 标签、日期列均无截断与重叠 | 通过 |
| 2026-12-22 | T4.1 | 停服后重启 App + 截图 | 首轮「重试」按钮是**浅蓝底白字**（对比度不足）；改用 `Theme.inkFill` 后为深青底白字，清晰可读 | 通过（修复后复测） |
| 2026-12-22 | T4.1 | `bash Scripts/test.sh` | Executed 61 tests, 2 skipped, 0 failures（字号/配色改动无回归） | 通过 |
| 2026-12-22 | T4.3 | `xcodebuild test -only-testing:FlomoTestUITests` | 6 条 UI 用例首轮全绿（列表渲染 / 离线执行进进度页 / 真实模式弹确认面板 / 执行记录进详情 / 空态 / 连接失败给重试） | 通过 |
| 2026-12-22 | T4.3 | `bash Scripts/test.sh all` | 61 单测（2 skipped）+ 6 UI，0 failures | 通过（CI 口径） |
| 2026-12-22 | T4.2 | `bash Scripts/test.sh all` | 加无障碍标签后全套不回归：61 单测 + 6 UI，0 failures | 通过 |
| 2026-12-22 | T4.2 | VoiceOver 走查三条主路径 | 未执行 | **待人工**：需要人在模拟器/真机上开 VoiceOver 逐项听，无法脚本化（见偏差表） |
| 2026-12-22 | 真机联调 | iPhone 16e（iOS 26.6.2）连 Mac 的 `:8090 --allow-public`，`tail` 服务端日志 | 日志出现来自手机的 `GET /healthz`、`GET /api/cases`、`GET /api/balance`、`GET /api/runs`、`GET /api/runs/34`、`GET /api/runs/34/results`、`POST /api/runs → 201`、`GET /api/runs/46` 全 200/201；run 46 `status=passed` | 通过（真机读写链路已通） |
| 2026-12-22 | 真机 UI 测试 | `xcodebuild test -destination 'id=00008140-…' -only-testing:FlomoTestUITests` | 首轮 `TEST FAILED`：`Signing for "FlomoTestUITests"/"FlomoTestTests" requires a development team` | 失败 → 已修：Team 从单 target 提到工程级 `settings.base`（见偏差表） |
| 2026-12-22 | 真机 UI 测试 | 加 `-allowProvisioningUpdates -allowProvisioningDeviceRegistration` 重跑 | 仍 `TEST FAILED`：先 `No profiles for 'com.zengzini.flomotest.uitests.xctrunner'`，再 `Unable to log in with account 'zenglingni@163.com' (error -1001)` | **失败并止损**：`xctrunner` 必须在线上向 Apple 申请 profile，而本机 Apple ID 登录超时。真机 UI 测试不再追求；UI 链路已由模拟器 6 条用例覆盖（见上），真机改走人工操作 + 服务端日志核对 |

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
| 2026-12-22 | T1.2 改动文件 4 个 | 追加 `RootTabView.swift`（占位页 → `CaseListView`）、`Tests/CaseRowFormattingTests.swift` | 不换掉占位页，列表页在 App 里不可达（无法验收）；日期与工具标签的映射是纯函数，用单测锁住比肉眼比对可靠 |
| 2026-12-22 | T1.1 的 `CaseListModel(client:)` 持有初始化快照 | 改为 `CaseListModel(makeClient:)`，每次请求解析；连带 `ModelsTests` 9 处构造点改为闭包 | 快照会导致"设置页改了地址、列表仍打旧服务"，现象是设置显示已连接而列表为空，排障方向会被带偏。此项修改属 T1.1 已提交代码，破例原因是它与 T1.2 的可用性直接冲突（G3 按"同一功能内存量调整"记录） |
| 2026-12-22 | 原型 P1 行 2 是单工具标签 | 多个期望工具合成一个标签（`写入笔记 + 读取笔记`），空数组显示 `不调用工具` | 原型只画了单工具场景；N 个标签在窄屏会挤掉日期。合并后宽度可控且不丢信息，空数组显式写出避免被读成"没限制" |
| 2026-12-22 | 原型未规定工具中文名来源 | 客户端内置 `write/search/read/delete_note` 四个标签，未知工具原样显示 | 移动端接口契约已冻结、只返回原始工具名（`specs/api-json`）；服务端 `config.py::TOOL_LABELS` 的标签同步照抄。不新增接口字段，避免为纯展示改动已冻结契约 |
| 2026-12-22 | 原型骨架屏为无限循环高光动画 | 改为呼吸式透明度动画，并在系统「减弱动态效果」开启时完全静态 | 高光扫动对前庭敏感用户是负担，且 SwiftUI 无内置 shader，自绘渐变动画收益低于成本；T4.1 深色走查时再评估观感 |
| 2026-12-22 | T1.2 验收要求手工核对五态 | 有数据/失败两态用模拟器截图核对；空态与搜索无结果暂未截取 | 环境无 UI 自动化（`idb`/`fbsimctl` 均未安装，`simctl` 不支持点击输入）；两态共用失败态已验证的 `EmptyState` 组件，文案分支有单测。正式闭环留 T4.3 `CoreFlowsUITests` |
| 2026-12-22 | 真机签名只配 App target | `DEVELOPMENT_TEAM`/`CODE_SIGN_STYLE` 从 `FlomoTest` 的 target 设置提到工程级 `settings.base` | 真机跑测试时两个测试 bundle 各自也要签名，逐个 target 配一遍会在新增 target 时再次漏配；提到工程级一次覆盖，模拟器侧仍由 `sdk=iphonesimulator*` 条件关闭签名 |
| 2026-12-22 | 原型页脚写「下拉可刷新 · 共 12 条」 | 改为只写「共 N 条」 | 实测反馈：用户滚到列表底部看到这行字就往下拖，而在底部下拉只会往回滚，刷新不触发，被判定为"功能坏了"。提示语放在手势失效的位置等于误导 |
| 2026-12-22 | 原型 P1 导航栏只有「选择」 | 追加右上角刷新按钮（↻），刷新中显示转圈并禁用 | 下拉刷新只在列表顶部生效，用户滚到中段/底部时没有任何刷新手段，而"改了服务地址回来要看新数据"是高频动作。原型不含该控件，属对原型的补充，不是替换 |
| 2026-12-22 | 刷新时状态切到 `.loading`（清空列表出骨架屏） | 同关键词重载改为静默刷新：保留旧列表，仅更新数据；换关键词才出骨架 | 清空会把滚动位置一起丢掉，刷新后视图跳回顶部，像"页面重新进了一次"；静默刷新也让下拉刷新的控件不会在手指还没抬起时被换掉 |
| 2026-12-22 | T1.3 含「筛选面板与多选态」两部分 | 本轮只交付筛选（胶囊 + 类别/级别面板 + 参数拼装）；多选态推迟到 T2.1 一并做 | 勾选用例的唯一用途是触发执行，而执行链路（`POST /api/runs` + 错误码映射）属 T2.1。现在做会得到一个点了没反应的按钮，或一个只能勾选不能用的选择态；DoD 里「停用用例不可勾选」「0 选中按钮置灰」也随多选态一起推迟验收 |
| 2026-12-22 | 原型计数胶囊文案「全部 12 条」 | 改为「共 N 条」 | 筛选生效后该胶囊显示的是**筛选后**条数，写「全部」与数字自相矛盾；改成「共 N 条」与页脚口径统一 |
| 2026-12-22 | T1.3 改动文件只列 3 个 | 追加 `CaseListModel.swift`（筛选状态与请求参数）、`Tests/ModelsTests.swift`（3 条参数单测） | 筛选参数必须在网络请求里发出，模型不接收筛选就等于没做；参数拼装属核心逻辑，spec 验收命令本就要求"筛选参数拼装单测" |
| 2026-12-22 | 服务端未提供类别/级别枚举接口 | 客户端写死 `核心功能/边界场景/异常处理` 与 `P0/P1`，与 `test_platform/config.py` 同步 | 移动端契约（`specs/api-json`）已冻结且只返回用例数据；为一个下拉列表新增接口不划算。代价是服务端改枚举时客户端要同步，记在此处备查 |
| 2026-12-22 | T1.3 验收含"手工点面板" | 参数正确性由单测 + `curl` 双向验证，UI 只截到胶囊渲染 | 环境无 UI 自动化（`idb` 未安装），面板点击无法脚本化；面板逻辑（`draft` → 应用 → 回调）为纯状态转发，风险集中在请求参数上，已由单测锁死 |
| 2026-12-22 | T1.3 推迟的多选态 | 随 T2.1 一并交付：选择/取消、全选、已选计数、执行按钮、0 选中置灰、停用行标「已停用 · 不可选」 | 执行链路就位后选择态才有意义；本轮补齐即关闭 T1.3 的遗留项 |
| 2026-12-22 | T2.1 改动文件只列 `APIClient` / `APIError` / `CaseListModel` | 追加 `Models.swift`（`CreateRunRequest` / `CreateRunResponse`）、`CaseListView.swift` / `CaseRowView.swift`（多选态 UI）、`RootTabView.swift`（标题交由列表页托管）、两个测试文件 | 创建执行的请求/响应模型必须落成强类型才能测；多选态是 T1.3 的遗留项；多选态标题要变成「已选 N 条」，外层再钉死 `navigationTitle("用例")` 会覆盖内层 |
| 2026-12-22 | `APIError.api` 只有 `code/message/status` | 增加 `currentRunID: Int?` 关联值 | 409 的"去看当前执行"要靠服务端给的 `current_run_id`；不解出来就只能对用户说"失败了"。属破坏性改动，已同步修 `APIClientTests` 的相等断言与模式匹配 |
| 2026-12-22 | DEV-PLAN 要求 409 能「跳到当前执行」、余额不足可「改用离线」 | 本轮只做到"文案里带 `#runID`"与"映射出 `switchToOffline`/`showCurrentRun`"，按钮与跳转未接 | 执行进度页属 T2.3、真实模式确认面板属 T2.2，现在接按钮会得到点了没反应的控件。映射本身已用单测锁死，后续接 UI 时只需读 `recovery` |
| 2026-12-22 | 创建成功后应跳进度页 | 改为弹窗「已创建执行 #N / 共 N 条已提交（离线模式）」 | 进度页在 T2.3 才有；弹窗是当前能给的最短闭环，且不假装页面已存在 |
| 2026-12-22 | 提交顺序按勾选顺序 | `case_ids` 排序后提交 | 同样的选择产生同样的请求体，日志与断言可比对；服务端按给定顺序执行，与本轮目标无关 |
| 2026-12-22 | T2.3 改动文件只列 `Polling` / `RunDetailModel` / `RunDetailView` | 追加 `Models.swift`（`RunProgress`）、`CaseListView.swift`（成功跳转 + 409「查看当前执行」） | 进度模型必须强类型才能解码与断言；不接导航则进度页不可达，`openedRun` 也无处落地 |
| 2026-12-22 | T2.1 遗留的「查看当前执行」按钮与"成功后跳进度页" | 本轮一并接上：成功后直接 `navigationDestination` 进进度页；409 弹窗多一个「查看当前执行」按钮 | 进度页就位后这两个出口才有落点，T2.1 的偏差项就此关闭 |
| 2026-12-22 | 轮询失败后的行为未规定 | 请求失败立即停止轮询，显示失败态 + 「重试」 | 每秒刷一条同样的错误既费流量又盖住真正原因；停在失败态让用户看清一次，比"自动重试到恢复"更可控 |
| 2026-12-22 | 进度页需人工观察 0/12 → 终态 | 未做截图核对，改用毫秒级间隔的单测验证轮询行为 | 环境无 UI 自动化（`idb` 未安装），进度页只能从列表点进；轮询正确性（含 A7）已由 5 条单测锁死，剩余风险仅限视觉呈现 |
| 2026-12-22 | T3.1 改动文件只列 `Models` / `RunDetailModel` / `MetricBand` | 追加 `RunDetailView.swift`（指标带与逐条结果渲染）、`Tests/PollingTests.swift`（2 条新用例） | 拉了结果却不展示等于无法验收；"终态只拉一次"属轮询逻辑的自然延伸，放在 `PollingTests` 里与停止条件同处，回归时一眼能看全 |
| 2026-12-22 | 逐条结果列表未在 T3.1 任务名里出现 | 本轮一并渲染只读行（编号/名称/状态徽标/耗时/失败原因），点行进详情留 T3.3 | 指标带只有四个数字，看不到"哪条挂了、为什么"；失败原因直接写副标题是原型 P4-B 的硬要求。详情页的差异分区属 T3.3 |
| 2026-12-22 | 结果接口失败的处理未规定 | 独立 `resultsFailure` + 「重试」，不把整页打成失败态 | 进度本身是成功的，缺的只是明细；把整页变成"失败"会让用户误以为执行没跑到 |
| 2026-12-22 | 原型「P0 失败」格反白变红 | 按原型实现：实心红底 + 白字 + 下方一句「P0 未通过，本次判为不通过」 | 92% 通过率配 1 条 P0 失败，只给数字会被读成"基本没问题"；这层结论必须由界面说出来 |
| 2026-12-22 | T3.3 改动文件只列 `CaseResultView` / `DiffSection` | 追加 `Models.swift`（`RunDiff` / `TraceStep` + `RunResultItem` 补字段）、`RunDetailView.swift`（逐条行改成可点进详情）、`Components/StatusBadge.swift`（徽标抽出复用） | 详情页字段不落进模型就没有数据源；不可点进等于页面不可达；同一"未通过"徽标要在三处出现，重复实现迟早配色漂移 |
| 2026-12-22 | 服务端新字段（`diffs` / `trace` / `answer` / `stdout`） | 全部用 `decodeIfPresent` 降级（缺省空数组 / `nil` / 0） | 早期执行记录没有这些列，严格解码会让"点开一条老记录"整页崩；历史数据不该成为白屏的理由，已用老记录样本单测锁住 |
| 2026-12-22 | 原型标注「共 N 行（展开）」 | 原始日志默认 `DisclosureGroup` 折叠，展开后横向可滚、纵向限高 260 | 日志是证据不是内容；一次展开上百行会把手势滚动变成"滑不到底" |
| 2026-12-22 | T3.3 验收要求对照 P5 人工比对 | 未截图，仅做了契约与解码验证 | 页面要经过「执行 → 终态 → 点逐条结果」三级触发，`simctl` 无法点击；渲染逻辑为纯布局，风险集中在字段映射，已由 2 条解码单测覆盖 |
| 2026-12-22 | T2.4 计划只改客户端（假定列表接口已存在） | 服务端新增 `GET /api/runs` + 2 条接口测试；spec 任务表与改动文件同步补上 | 服务端原本只有 `POST /api/runs` 与 `GET /api/runs/{id}/results`，没有列表接口，客户端无法凭空造数据。服务层 `run_service.list_runs` 已存在，只需按移动端契约暴露，不重复实现分页 |
| 2026-12-22 | 列表行想显示"创建时间" | 改用 `started_at`（排队中为 `null`，界面写"排队中"） | `test_runs` 表没有 `created_at` 列，只有 `started_at` / `finished_at`；凭空造时间会让排序与展示对不上 |
| 2026-12-22 | — | 列表的 `pass_rate` 未结束时也返回 `null` | 与进度接口同口径：客户端只需一套判断。若列表给 0 而详情给 null，同一批数据在两个页面显示不同结论 |
| 2026-12-22 | DEV-PLAN 无"设置页"任务（M4 原为深色模式/无障碍/UI 测试） | 按 PRD FR-1.5 新增 T4.0：余额 + 关于；服务端补 `GET /api/balance` | 用户明确要求先补设置页。FR-1.5 是 P1 需求且被 T2.2 真实模式依赖（确认面板要显示余额），先做可少一次返工 |
| 2026-12-22 | — | 余额查询失败返回 200 + `state=unknown`，不返回 5xx | 余额是附加信息，拿不到不代表服务不可用；返回 5xx 会让设置页把"余额查不到"误报成"连接失败" |
| 2026-12-22 | — | 客户端按 `state` 分支，不解析 `total` 是否为零 | "查不到余额"与"余额为零"是两种处境：前者不该拦用户，后者必须拦；靠数字判断会把未知当成零 |
| 2026-12-22 | T4.0 验收含手工看余额 | 未截图，仅服务端契约 + 四态解码单测 | 需重启 8080 新路由才生效，且设置页要手动进入；渲染为纯布局 |
| 2026-12-22 | T2.2 面板放在 `Sheets/ModeConfirmSheet.swift` | 实际放在 `Features/Cases/ModeConfirmSheet.swift` | 仓库没有 `Sheets/` 目录，`FilterSheet` 已在 `Features/Cases/`；多建一层目录只会让同类文件分居两处 |
| 2026-12-22 | 面板内选模式 | 模式选择器放在多选态工具栏，面板只做确认 | 让用户在点"执行"之前就想清模式，比把决定推迟到面板最后一步更安全；面板里再有模式切换等于给误触留了第二次机会 |
| 2026-12-22 | 余额不足时只给"知道了" | 弹窗增加「改用离线重试」 | 余额不足的出路不是"重试真实模式"（一定再失败），而是"换不花钱的方式把测试跑完"；一步直达比让用户自己去关弹窗再切模式少三次点击 |
| 2026-12-22 | 确认面板的余额要"设置页缓存" | 每次打开面板现查 `api/balance?force=true` | 缓存最多滞后 60 秒，而这 60 秒里用户可能刚充完值或刚花完；面板是"花钱前最后一次确认"，数字必须新鲜 |
| 2026-12-22 | T4.1 只列 `Core/Theme.swift` | 追加 `FilterPill` / `MetricBand` / `CaseRowView` / `CaseListView` 等视图的定宽字号与布局 | 只改颜色不动字号，3XL 下筛选胶囊与"共 N 条"会挤出屏外；DoD 明确要求 XXL 不截断不重叠 |
| 2026-12-22 | 语义色一套用于所有场景 | 拆出 `inkFill` / `failFill` 两个**填充色**令牌，填充不随外观变亮 | 首轮深色截图暴露：语义色在深色下调亮是为了当文字用，直接当按钮底色会变成"浅蓝底白字"，对比度反而更差。填充保持深底白字才是主按钮的常规做法 |
| 2026-12-22 | 筛选胶囊固定高度 30pt | 改为垂直 padding，去掉固定高度 | 固定高度在 Dynamic Type 放大后会把文字裁掉；胶囊应该由内容撑开 |
| 2026-12-22 | 筛选胶囊一行 `HStack` | 改横向 `ScrollView` | 3XL 下三个胶囊超出屏宽，`Spacer` 挤压会把「共 12 条」压成省略号；滚动保证每个胶囊完整可读 |
| 2026-12-22 | T4.3 计划加 `Sources/Core/UITestMode.swift` 返回 fixture | 实现为**替换最底层 `URLProtocol`**，`AppSettings.makeClient()` 默认会话取 `UITestMode.session` | 若在 ViewModel 层塞假实现，UI 测试跑的是假代码路径，解码/分页/错误映射可能与线上分叉；只换传输层则上层全是生产代码 |
| 2026-12-22 | T4.3 写 5 条 UI 用例 | 实际 6 条：追加「真实模式必须弹确认面板」（本轮新功能，最该有回归） | 5 条覆盖的是主路径与两种异常；T2.2 的面板是唯一"会花钱"的入口，缺回归风险最高 |
| 2026-12-22 | 视图层无测试标识 | 加 `case-row-<id>` / `select-mode-toggle` / `submit-run` / `confirm-start` / `confirm-use-offline` 五个 identifier | 按文案匹配会在改文案时静默失效；编号类标识符与业务数据一一对应，失败时也更容易定位 |
| 2026-12-22 | DoD 另含"手工可用性测试 3 人 × 3 任务 ≥80%" | 本轮未做 | 需要真人参与，无法由我执行；已保留在 spec 里作为上线前人工项 |
| 2026-12-22 | `Scripts/test.sh` 只跑单测 | 改为一参数三档：`all`（默认）/ `unit` / `ui` | CI 与开发时的需求不同：改一行视图只想跑 5 秒单测，验收才需要 50 秒全量 |
| 2026-12-22 | T4.2 验收靠 VoiceOver 走查 | 标签已补齐，走查未执行 | 走查必须真人开 VoiceOver 逐项听，无法脚本化；已按"看不见颜色也能听懂"的标准补到关键元素（指标带四格、期望工具缺失态、轨迹步骤、差异行、进度数字、列表行） |
| 2026-12-22 | 原计划只做模拟器 | `project.yml` 签名条件改为按 SDK 区分，并写入 `DEVELOPMENT_TEAM` | 真机安装必须签名；原写法（全量 `CODE_SIGNING_ALLOWED: NO`）产出的包无法安装。Team 写进工程定义是为了 regenerate 不丢 |
| 2026-12-22 | 无障碍只加 `accessibilityLabel` | 同时补 `accessibilityValue` 与 `accessibilityHint`，并对多字段行用 `accessibilityElement(children: .ignore)` 合并 | 合并前 VoiceOver 会把"3 / 12"读成"三 斜杠 十二"；`Value` 用来表达状态（已启用/已停用/需要关注），`Hint` 表达"点两下会发生什么" |
| 2026-12-22 | 打包交付 | 新增 `Scripts/ExportOptions.plist` + `dist/flomo-test-0.1.0.ipa` | 与 Android 对齐交付可安装产物；个人免费团队只能走 development 导出，描述文件内设备 7 天后需重签 |
| 2026-12-22 | 真机默认地址 | `DefaultServerURL` 由 192.168.232.215 改为 192.168.1.200 | Mac 换网络后旧地址不可达；真机首次启动读的是 Info.plist 里的默认值 |
| 2026-12-22 | 真机安装验证 | 未执行：`devicectl` 报 device unavailable | iPhone 当前未连接；IPA 已产出，设备接上后用 `xcrun devicectl device install app --device <id> dist/flomo-test-0.1.0.ipa` 安装 |
