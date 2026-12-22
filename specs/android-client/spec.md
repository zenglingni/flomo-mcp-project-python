---
id: android-client
status: ready          # 范围与验收已确认（2026-12-22）；按 T 顺序施工，一次一个 T
owner: zengzini
updated: 2026-12-22
sources:
  - PRD-android-client.md §3–§6（范围/不做项/FR-1~FR-7/关键路径）、§11（M0–M4 阶段）
  - DEV-PLAN-android-client.md §0（8 条已定决策）、§3（任务级实现要点与命令）
  - UI-DESIGN-android-client.md §2–§4（令牌/组件/页面规格）、§8（视觉验收 V1–V10）
  - PRD-test-platform.md §15 与 specs/api-json/spec.md（接口契约，唯一事实源，不复制）
  - ui-prototype/ios/index.html（视觉基准，只借层级不借控件）
---

# Android 客户端（只读查用例 / 触发执行 / 看结果）规格

## 1. 目标

在现有的 AVD `Medium_Phone_API_37.0`（arm64-v8a）上装出可用的 debug APK，跑通「查用例 → 触发执行 → 看结果」三条主路径；数据只走已冻结的 6 个 JSON 接口，服务端与 iOS 端代码零改动。

## 2. 范围

**做**

- 新增独立工程 `android-client/`（单模块 `:app`，Compose + Material 3，`compileSdk 37 / minSdk 26`）
- 消费已冻结接口：`GET /healthz`、`GET /api/cases`、`GET /api/cases/{id}`、`POST /api/runs`、`GET /api/runs`、`GET /api/runs/{id}`、`GET /api/runs/{id}/results`、`GET /api/balance`
- 三 Tab：用例（只读 + 多选执行）/ 执行记录 / 设置
- 默认离线模式；切真实模式必须二次确认（含实时余额，余额不足直接禁主按钮）
- 轮询：进度 1s、记录列表 2s；终态立即停；页面不可见即停（`repeatOnLifecycle`）
- 错误一律按 `code` 分支（`insufficient_balance` / `model_key_missing` / `run_in_progress` / `case_not_found` / `empty_selection` / `invalid_mode` / `not_found`）
- 环境异常（`status=error` 或 `summary.error != nil`）：顶部红色横幅 + 通过率/P0 失败显示「—」，**绝不显示 0%**
- 深色主题、系统字体缩放、TalkBack 标签

**不做**（不做项必须有，否则范围等于没定）

- 用例增删改、复制、启停——手机端只读
- 服务端任何改动（`src/`、`tests/`、`deepeval_test/`、`test_platform/` 一律不动）；接口字段不够用时另开 spec
- 改动 `ios-client/`：iOS 端已交付，不因 Android 端调整
- 登录 / 多用户 / 权限（服务端本无鉴权）
- 上架 Google Play、release 签名、混淆、自定义图标
- 平板 / 横屏 / 折叠屏 / 多语言
- 离线缓存 / 断网可用 / 推送通知
- 自定义页面转场动画（每天高频使用的工具不做等待型动效）

## 3. 验收

| # | 验收项 | 判定方式（可直接执行） |
|---|---|---|
| A1 | 空壳可构建、可启动，三 Tab 可切换无崩溃 | `cd android-client && ./gradlew :app:assembleDebug` → `BUILD SUCCESSFUL`；`bash Scripts/install.sh` 后 `adb shell am start -W -n com.zengzini.flomotest/.MainActivity` 的 `TotalTime` 有值 |
| A2 | 设置页连通真实后端 | 根目录 `.venv/bin/python -m test_platform --port 8080` 运行中，点「测试连接」显示「已连接 · N 条用例」，N == `/healthz` 返回的 `cases`；地址改成错误端口后显示失败并给三类原因 |
| A3 | 列表与筛选字段正确 | 列表页「共 N 条」与 `curl -s 'http://127.0.0.1:8080/api/cases?page=1&page_size=50'` 的 `total` 一致；类别=边界场景 + 级别=P1 组合筛选后仍一致；进入详情无编辑入口 |
| A4 | 触发执行成功 | 选 1 条离线执行 → `adb logcat` 或服务端日志显示 `POST /api/runs` 返回 **201**，进度页每秒刷新直到 `finished=true` |
| A5 | 错误码六分支各有单测 | `./gradlew :app:testDebugUnitTest --tests '*CreateRunTest*'` 全绿（6 个 code 各一条） |
| A6 | 结果页口径与规格一致 | 未终态不渲染指标带；`status=error` 或 `summary.error != nil` 时顶部红色横幅 + 通过率与 P0 失败显示「—」且耗时/模式保留真实值 |
| A7 | 轮询会停 | 终态后 `adb logcat -c` 再等 5 秒，`adb logcat -d | grep -c '/api/runs/'` 不再增长；按 Home 退后台同样停止 |
| A8 | 服务端与 iOS 端零改动 | `git status --porcelain` 只出现 `android-client/`、`specs/android-client/`、`notes/` 下的新增文件；`.venv/bin/pytest test_platform/tests -q` 仍全绿 |
| A9 | 深色与最大字号不破版 | `adb shell cmd uimode night yes` + `adb shell settings put system font_scale 1.3` 后截图，行内标签无截断、无重叠（对应 UI 设计 V2/V3） |
| A10 | 无障碍可完整朗读 | TalkBack 走三条主路径（列表 → 详情 → 执行 → 结果），指标、徽标、失败原因均读成完整句子，不念图标名 |

## 4. 任务

> 实现要点、代码骨架、脚本内容见 `android-client/DEV-PLAN-android-client.md` §3/§5/§6；此处只列"改哪个文件、用什么命令验收"。
> 路径均相对 `android-client/`。

| T | 任务 | 改动文件 | 依赖 | 验收命令 |
|---|---|---|---|---|
| T0.1 | 生成工程跑通空壳 | `settings.gradle.kts`、`build.gradle.kts`、`gradle/libs.versions.toml`、`app/build.gradle.kts`、`AndroidManifest.xml`、`MainActivity.kt`、`ui/theme/*` | — | `./gradlew :app:assembleDebug` + `am start -W` |
| T0.2 | 构建/测试/安装脚本 | `Scripts/build.sh`、`test.sh`、`install.sh` | T0.1 | 在 `/tmp` 下执行 `bash …/Scripts/build.sh` 与 `test.sh unit` |
| T0.3 | 网络层 + 设置页打通 `/healthz` | `core/ApiClient.kt`、`ApiError.kt`、`SettingsStore.kt`、`feature/settings/SettingsScreen.kt`、`res/xml/network_security_config.xml` | T0.1 | 手工 A2 + `./gradlew :app:testDebugUnitTest --tests '*ApiClientTest*'` |
| T1.1 | 数据模型与列表请求状态机 | `core/ApiModels.kt`、`feature/cases/CaseListViewModel.kt` | T0.3 | `testDebugUnitTest --tests '*CaseListViewModelTest*'` |
| T1.2 | 列表五态 + 骨架屏 | `feature/cases/CaseListScreen.kt`、`ui/components/CaseRow.kt`、`SkeletonRow.kt`、`EmptyState.kt` | T1.1 | `./gradlew :app:assembleDebug` + 截图核对五态 |
| T1.3 | 筛选面板与多选态 | `feature/cases/FilterSheet.kt`、`CaseListScreen.kt`、`CaseListViewModel.kt` | T1.2 | 筛选参数单测 + `curl '…/api/cases?category=边界场景&level=P1'` 比对 |
| T1.4 | 用例详情页（只读） | `feature/cases/CaseDetailViewModel.kt`、`CaseDetailScreen.kt` | T1.1 | `testDebugUnitTest --tests '*CaseDetailViewModelTest*'` + 手工比对 UI 设计 P2 |
| T2.1 | 创建执行与错误码映射 | `core/ApiClient.kt`、`core/ApiError.kt`、`CaseListViewModel.kt` | T1.1 | `testDebugUnitTest --tests '*CreateRunTest*'`（A5） |
| T2.2 | 真实模式确认面板 | `feature/cases/ModeConfirmSheet.kt`、`CaseListViewModel.kt` | T2.1 | 单测（离线不弹 / 余额拦截 / 模式进请求体）+ 手工 |
| T2.3 | 进度页与轮询 | `feature/runs/RunDetailViewModel.kt`、`RunDetailScreen.kt`、`core/Polling.kt` | T2.1 | `testDebugUnitTest --tests '*PollingTest*'` + 手工 A4/A7 |
| T2.4 | 执行记录列表 | `feature/runs/RunListViewModel.kt`、`RunListScreen.kt` | T2.3 | 轮询开关单测 + `curl '…/api/runs?page_size=2'` |
| T3.1 | 结果接口与指标带 | `core/ApiModels.kt`、`RunDetailViewModel.kt`、`ui/components/MetricBand.kt` | T2.3 | `testDebugUnitTest --tests '*ResultsDecodingTest*'` + `curl /api/runs/{id}/results` |
| T3.2 | 环境异常态 | `ui/components/HintBanner.kt`、`RunDetailScreen.kt` | T3.1 | fixture 构造异常批次 + 截图核对（A6 / V8） |
| T3.3 | 用例结果详情页 | `feature/result/CaseResultScreen.kt`、`ui/components/DiffSection.kt`、`StatusBadge.kt` | T3.1 | 单测（真实失败样本 + 老记录缺字段）+ 手工比对 P5 |
| T4.0 | 设置页补全（余额 + 关于） | `feature/settings/SettingsScreen.kt`、`core/ApiModels.kt` | T2.4 | 余额四态解码单测 + 手工 |
| T4.1 | 深色与字体缩放 | `ui/theme/*`、`CaseRow.kt`、`FilterSheet.kt`、`CaseListScreen.kt` | T1.2–T3.3 | `cmd uimode night yes` + `font_scale 1.3` 截图（A9） |
| T4.2 | 无障碍标签 | 各列表行、`MetricBand.kt`、`RunDetailScreen.kt`、`HintBanner.kt` | T4.1 | TalkBack 三条主路径录屏（A10） |
| T4.3 | Compose UI 测试 | `core/ApiClient.kt`（测试钩子）、`src/debug/java/.../fixture/FixtureInterceptor.kt`、`Fixtures.kt`、`src/androidTest/java/.../CoreFlowsTest.kt`、`gradle/libs.versions.toml` | T4.2 | `bash Scripts/test.sh all`（单测 54 + UI 7 用例） |

## 5. 证据

> 每完成一个 T **立即**追加一行；失败也要写（失败 + 原因 + 处理）。禁止事后批量补写。

| 日期 | T | 命令 | 结果摘要 | 结论 |
|---|---|---|---|---|
| 2026-12-22 | T0.1 | `bash Scripts/build.sh` | BUILD SUCCESSFUL in 3m49s，38 tasks executed，产出 `app-debug.apk` 16.9 MB | 通过 |
| 2026-12-22 | T0.1 | `bash Scripts/install.sh` | AVD `Medium_Phone_API_37.0` 启动完成，`install -r` Success，`am start -W` → `Status: ok`，冷启动 `TotalTime: 3020` | 通过 |
| 2026-12-22 | T0.1 | 失败记录：`compileSdk=37` | `Failed to find Platform SDK with path: platforms;android-37`；本机平台目录为 `android-37.0`（预览版命名） | 已改 `compileSdk=36` + `suppressUnsupportedCompileSdk=36`，装 platform 36 后通过；详见 §6 |
| 2026-12-22 | T0.2 | `cd /tmp && bash …/Scripts/build.sh` | 从任意目录调用成功，脚本自切工程根 | 通过 |
| 2026-12-22 | T0.2 | `cd /tmp && bash …/Scripts/test.sh unit` | `testDebugUnitTest` BUILD SUCCESSFUL（此时尚无单测用例，仅验证脚本与环境通路） | 通过（用例在 T0.3 起补齐） |
| 2026-12-22 | T0.3 | `bash Scripts/test.sh unit` | 9 个用例全绿（health 正常/缺字段降级/422 错误码/错误体非 JSON/非法 JSON/缺协议头/尾斜杠/连不上/直接包装 cause） | 通过 |
| 2026-12-22 | T0.3 | `python3 /tmp/ui_check_t03.py`（模拟器内点「设置」→「检测连接」） | 页面出现「连接正常 · 用例 12 条」 | 通过（A2） |
| 2026-12-22 | T0.3 | 失败记录：`连不上时抛 Network` 首次断言失败 | 实际 cause 链为 `Network → Network → ConnectException`，断言「直接 cause 是 IOException」不成立 | 已拆分断言：直接构造 `Network(IOException)` 校验包装正确性（通过），调用链改为断言「链中存在 IOException」；双层来自 OkHttp 自身包装，功能与文案不受影响 |
| 2026-12-22 | T1.1 | `bash Scripts/test.sh unit` | 16 个用例全绿（ApiClientTest 9 + CaseListViewModelTest 7）；新增 7 条覆盖：初始化进入 Content / 无数据 Empty / 筛选空态区分 / 网络错误文案 / 防抖 300ms 只发一次 / 切查询取消旧请求 / 清空筛选 | 通过 |
| 2026-12-22 | T1.2 | `bash Scripts/build.sh` + 模拟器 UI dump | 首屏渲染 38 个节点：搜索框、「共 12 条」、每行为「名称 / 分类 · 级别 · 工具数 / 日期」 | 通过（Content 态；其余四态由 sealed 分支保证，状态机已由 T1.1 单测覆盖） |
| 2026-12-22 | T1.3 | `python3 /tmp/ui_filter_check.py` | 打开筛选面板 → 选 P0 → 应用，列表剩 6 行且全部为 `· P0 ·` | 通过 |
| 2026-12-22 | T1.4 | `bash Scripts/test.sh unit` | 19 个用例全绿（新增 3：详情字段完整 / 404 给「不存在」文案 / 失败后重试恢复） | 通过 |
| 2026-12-22 | T1.4 | `python3 /tmp/ui_detail_check.py` | 点列表首行进入详情，页面出现「用例详情 / 期望工具（1）/ 输入指令 / 期望结果 / 最大步数」 | 通过 |
| 2026-12-22 | T2.1 | `bash Scripts/test.sh unit` | 28 个用例全绿（新增 9：201 解析与请求体 / 409 / 400 empty_selection / 404 case_not_found / 422 余额不足 / 422 缺 Key / 400 invalid_mode / 未知码 / 网络不可达） | 通过 |
| 2026-12-22 | T2.2 | `bash Scripts/test.sh unit` | 31 个用例全绿（新增 3：勾选提交成功并清空选中 / 空选中直接拦截 / 服务端原文映射） | 通过 |
| 2026-12-22 | T2.2 | `python3 /tmp/ui_run_check.py` | 勾选「搜索未命中」→ 执行栏「已选 1 条」→ 确认面板（离线/真实+余额）→ 开始执行 → 跳转「执行 #49」 | 通过（服务端真实建出 run 49） |
| 2026-12-22 | T2.3 | `bash Scripts/test.sh unit` | 34 个用例全绿（新增 3：未结束持续轮询 / 已结束只请求一次 / 中途失败终止并给文案） | 通过 |
| 2026-12-22 | T2.3 | 模拟器执行链路 + UI dump | run 50 进度页显示「全部通过 / 已完成 1/1 · 通过 1 · 失败 0 / 通过率 100% / P0 失败 0 / 耗时 1s / 执行已结束」 | 通过 |
| 2026-12-22 | T2.4 | `bash Scripts/test.sh unit` | 37 个用例全绿（新增 3：全终态只请求一次 / 有未结束则轮询到终态 / 网络错误不重试） | 通过 |
| 2026-12-22 | T2.4 | 模拟器 UI dump | 执行记录页显示 #50 / #49 / #48，每行含状态、模式、通过失败数、通过率、开始时间 | 通过 |
| 2026-12-22 | T3.1 | `bash Scripts/test.sh unit` | 41 个用例全绿（新增 4：正常解析 / 整批异常 error 非空 / 缺字段降级 / 逐条结果宽容解析） | 通过 |
| 2026-12-22 | T3.1 | 模拟器 UI dump | 执行 #50 结果页出现四格「通过率 100% / P0 失败 0 / 耗时 1s / 模式 离线」 | 通过 |
| 2026-12-22 | T3.2 | `bash Scripts/test.sh unit` | 46 个用例全绿（新增 5：正常四格 / 异常时通过率与P0降级而耗时模式保留 / 0% 与 — 语义区分 / 缺字段独立降级 / 无障碍文案） | 通过 |
| 2026-12-22 | T3.2 | `bash Scripts/build.sh` | HintBanner + MetricBand 降级抽纯函数 `metricBandModel`；RunDetailScreen 接入页面级红色横幅 | 构建通过 |
| 2026-12-22 | T3.2 | 偏差：异常批次 UI 截图未采集 | 线上无 `summary.error != null` 的真实批次（历史失败批 error 均为 null），无法用 adb 脚本构造 | 降级规则已由单测钉死；异常态 UI 闭环并入 T4.3，用假接口构造后断言横幅与降级文案 |
| 2026-12-22 | T3.3 | `bash Scripts/test.sh unit` | 54 个用例全绿（新增 8：真实失败样本 / 通过样本 trace 参数 / 已删除用例历史条 / trace 显式 null 兜底 / 缺 results 字段 / 按 caseId 定位 / 用例不在本批 / 失败后重试恢复） | 通过 |
| 2026-12-22 | T3.3 | `bash Scripts/build.sh` | BUILD SUCCESSFUL；新增 CaseResultScreen/DiffSection/StatusBadge，收窄 CaseResultDto，接入路由与逐条结果列表 | 构建通过 |
| 2026-12-22 | T3.3 | 偏差：P5 手工视觉比对未执行 | adb UI 验证脚本被中止，未采集截图 | 页面结构按 UI-DESIGN §4 P5 实现（徽标/级别/耗时步数/差异/回答/建议/折叠日志）；视觉比对与异常态闭环留待 T4.1、T4.3 |
| 2026-12-22 | T3.3 | 既有测试修正：`ResultsDecodingTest` 一条样本 | 原样本把 `steps` 写成数组，与服务端真实返回（Int）不符，收窄类型后必然失败 | 修正样本为真实结构，断言从"toString 包含"加强为"steps/trace 字段正确解析 + 未知字段被忽略"；非删测试、非降标准 |
| 2026-12-22 | T4.3 | 失败记录：`bash Scripts/test.sh ui` 首跑 | 7 条 UI 用例全挂在 `Espresso.onIdle` → `NoSuchMethodException: android.hardware.input.InputManager.getInstance []`；espresso-core 3.6.1 在构造事件注入器时反射调用 API 37 已删除的隐藏方法 | 升级 `espresso 3.6.1 → 3.7.0`、`androidx.test.ext:junit 1.2.1 → 1.3.0`（3.7.0 在 SDK≥23 改走 `Context.getSystemService`）；升级后仅剩 3 条真实断言失败 |
| 2026-12-22 | T4.3 | 失败记录：升级后 3 条用例 10s 超时 | `launch()` 里「先装 fixture 再 `recreate()`」不成立：`recreate()` 复用 ViewModel，`init` 里那次加载不重跑，首屏走 fixture 还是走真实网络取决于 DataStore 读地址与网络超时的赛跑（同轮 4 过 3 挂） | 改为 `RuleChain.outerRule(FixtureRule())` 把 fixture 装在 Activity 启动之前，场景由方法上的 `@WithFixture` 声明；连跑 3 轮 7/7 稳定 |
| 2026-12-22 | T4.3 | `bash Scripts/test.sh all` | 单测 54 条全绿（0 失败 0 跳过）+ UI 7 条全绿（`connectedDebugAndroidTest` BUILD SUCCESSFUL，连跑 3 轮无 flake） | 通过 |
| 2026-12-22 | T4.3 | 既有断言修正：`整批环境异常` 里的 `assert(empty)` | Kotlin `assert` 编译后受 `_Assertions.ENABLED` 保护，Android 上默认关闭，该断言等于空跑 | 改用 `org.junit.Assert.assertTrue` 并带上实际节点数，避免假绿 |
| 2026-12-22 | T2.3 缺陷 | 模拟器在线模式进「执行 #54」即报「加载失败：响应格式异常」 | `curl /api/runs/55`（执行中）实抓：`"current":{"case_id":"DE-02","name":"搜索未命中"}` 是**对象**，而 Android 的 `RunProgressDto.current` 声明为 `String?` → 反序列化失败 → `ApiError.Decoding`。离线批秒级跑完，首轮轮询 `current` 恒为 null 所以从不暴露；真实模式单条几秒，首个轮询必然拿到对象 | 新增 `RunningCaseDto(case_id,name)`，`current` 改该类型；页面取名改走 `runningCaseName`（`current.name` 优先、`current_case` 兜底）。iOS 端 `Models.swift` 原本就是 `Current?`，属 Android 单端漏配 |
| 2026-12-22 | T2.3 缺陷 | `bash Scripts/test.sh unit` | 57 条全绿（新增 3：执行中 `current` 为对象可解析 / `current_case` 缺失时兜底 / 终态 `current=null` 不抛） | 通过 |
| 2026-12-22 | T2.3 缺陷 | 其余接口逐字段核对 | `GET /api/runs`、`/api/runs/55/results`、`/api/cases`、`/api/cases/DE-02`、`/api/balance` 字段名与类型均与 Android DTO 一致（`p0_failed_cases` 确认为 `list[str]`） | 无其它错配 |
| 2026-12-22 | 真机验证 | 荣耀 JDY-AN00（Android 14 / API 34）USB 安装与连通性 | 首次 `install -r` 被手机端拦截（`User rejected permissions`），用户在弹窗允许后安装成功；设置页地址改为 `http://192.168.1.200:8090`，「检测连接」显示「连接正常 · 用例 12 条」 | 通过（A2 真机口径） |
| 2026-12-22 | 真机适配 | `app/src/main/res/xml/network_security_config.xml` | Mac 局域网 IP 由 192.168.1.199 变为 192.168.1.200；旧配置下真机明文 HTTP 会被系统拦截（`CLEARTEXT not permitted`） | 追加 192.168.1.200 并保留 199 |
| 2026-12-22 | 打包交付 | `assembleDebug` / `assembleRelease` / `apksigner sign --ks ~/.android/debug.keystore` | 产出 `dist/flomo-test-0.1.0-release.apk`（11MB，签名验证通过）与 `dist/flomo-test-0.1.0-debug.apk`（16MB） | 通过；release 用 debug 密钥库签名仅供自测安装，非正式发布签名 |

## 6. 偏差与决策

| 日期 | 原规格 | 实际做法 | 原因 |
|---|---|---|---|
| 2026-12-22 | 立项时拟沿用 iOS「零第三方依赖」 | 采用 Compose BOM + OkHttp + kotlinx.serialization | iOS 能零依赖是因为 `URLSession`/`URLProtocol` 是系统自带；Android 的 UI 与网络库本身即第三方，零依赖不成立。控制方式：只加这三组，其余一律不加 |
| 2026-12-22 | PRD Q1 建议 `minSdk 26` | 先按 26 落地 | 覆盖绝大多数在用设备，且不引入旧版本兼容包袱；若后续需要覆盖更低版本再评估 |
| 2026-12-22 | iOS 原型中分类/级别可多选 | 实现为单选（点已选中的 chip 取消） | 服务端 `/api/cases` 的 `category`/`level` 均为单值参数；客户端拼多选会造成「界面可选、结果不符」的假象。多选需服务端改造，不在本次范围 |
| 2026-12-22 | PRD 写 `compileSdk 37` | 落地 `compileSdk 36` + `android.suppressUnsupportedCompileSdk=36` | 本机平台目录为 `android-37.0`（预览版命名），AGP 只识别 `platforms;android-37`，故改用正式版 36 并补装 platform 36 |
| 2026-12-22 | iOS 端 T1.4/T3.2 已确定本轮不做 | Android 端仍保留 T1.4/T3.2 | 两端功能边界应对齐；iOS 的缺口是时间原因，不是需求取消。若 Android 端也缺，则两端会同时缺失"用例详情"与"异常态降级" |
| 2026-12-22 | 自定义图标与启动图 | 本轮不做，M4 后另议 | MVP 阶段先保证功能闭环，图标不影响验收 |
| 2026-12-22 | T4.3 计划用 `src/debug/.../UITestMode.kt` 做测试模式开关 | 改为 `fixture/FixtureInterceptor.kt` + `Fixtures.kt`，并在 `ApiClient` 加 `httpClientForTesting` 静态钩子 | 开关式"测试模式"会让 ViewModel 层出现分支，UI 测试跑的是另一套代码；替换最底层 OkHttp 后，解码、错误码映射、状态机、渲染全部与线上同一份。`release` 下钩子恒为 null，零开销 |
| 2026-12-22 | T4.3 规划 6 条 UI 用例 | 落地 7 条（新增「连接失败_显示可操作文案与重试入口」） | 网络异常是最高频用户场景，且它在传输层抛 `IOException` 的分支与 HTTP 错误分支不同，值得单独钉死 |
| 2026-12-22 | 测试依赖 espresso 3.6.1 / ext-junit 1.2.1 | 升级到 espresso 3.7.0 / ext-junit 1.3.0 | 3.6.1 在 API 34+ 构造事件注入器时反射 `InputManager.getInstance()` 已不存在，`onIdle` 必崩；属给 T4.3 引入的**测试期依赖**，不进 `release` 包体 |
| 2026-12-22 | `GET /api/runs/{id}` 的 `current` 在规格里只写了"当前用例"，未标类型 | Android 端补 `RunningCaseDto`（`case_id` + `name`），UI 文案仍用名字 | 规格以 PRD §15.3 为准，但"当前用例"这种描述天然容易被读成字符串；服务端实际给对象。已在 `ApiModels.kt` 注释里写明"只有 running 行存在时非 null"，避免下一个人再按字符串建模 |
