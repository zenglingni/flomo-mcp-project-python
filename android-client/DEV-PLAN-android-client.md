# 开发计划：flomo-MCP 测试平台 Android 客户端

| 项 | 内容 |
|---|---|
| 版本 | v1.0 |
| 日期 | 2026-12-22 |
| 关联 | [PRD](./PRD-android-client.md)（做什么、验收口径） · [UI 设计](./UI-DESIGN-android-client.md)（视觉与组件规格） · [Web PRD §15](../PRD-test-platform.md)（接口契约，唯一事实源） · [api-json spec](../specs/api-json/spec.md) |
| 本文职责 | 只写"怎么做、命令级验收"；需求不复制，视觉不复制 |

---

## 0. 已定技术决策（开工前先认这 8 条）

| # | 决策 | 理由 / 代价 |
|---|---|---|
| 1 | 单模块 `:app` 起步 | MVP 只有 3 个 Tab，拆模块只会增加 Gradle 配置与跨模块可见性问题；等要复用给第二个 App 再拆 |
| 2 | Compose + Material 3，**关闭动态取色** | 品牌色优先，三端一致；代价是放弃壁纸适配（本项目不需要） |
| 3 | OkHttp + kotlinx.serialization | 契约是 JSON；`ignoreUnknownKeys = true` + 可选字段，兼容服务端加字段与历史记录缺列 |
| 4 | DataStore Preferences 只存 1 个键 | 只有服务地址要持久化；其余全是内存态，杀进程即清，避免"带着上次的筛选进来" |
| 5 | 状态机用 `StateFlow<UiState>`，不用 LiveData | 与 Compose 的 `collectAsStateWithLifecycle` 天然配合；协程测试可直接断言状态序列 |
| 6 | 轮询用 `Flow` + `repeatOnLifecycle(STARTED)` | 进后台自动停，不必手写生命周期回调；这是 Android 端最容易漏的一条 |
| 7 | UI 测试只替换**最底层 HTTP 拦截器** | 若在 ViewModel 层塞假数据，UI 测试跑的是假代码路径，解码/错误映射可能与线上分叉（iOS 端已验证过这个取舍） |
| 8 | 明文 HTTP 用白名单配置，不开全局开关 | 只放行 `10.0.2.2`、`127.0.0.1` 与**具体**局域网 IP，等价于 iOS 的 `NSAllowsLocalNetworking`（换 IP 需重新打包） |

### 环境前置（已实测就绪，开工前再跑一遍）

```bash
java -version                      # 需 17+
echo $ANDROID_HOME                 # ~/Library/Android/sdk
adb version                        # 37.0.3
ls $ANDROID_HOME/platforms          # android-37.0
ls $ANDROID_HOME/build-tools        # 36.0.0
~/Library/Android/sdk/emulator/emulator -list-avds   # Medium_Phone_API_37.0
```

已知缺口：系统无 `gradle`（用 wrapper）；`adb devices` 当前为空（先启动 AVD）；磁盘可用 34 G。

---

## 1. 交付边界

### 1.1 允许新增

- `android-client/` 整个目录（工程、脚本、测试）
- 仅此一项。仓库其余文件**一行不改**。

### 1.2 禁止修改（每次提交前 `git status` 自检）

- `src/`、`tests/`、`deepeval_test/`、`test_platform/`：服务端与既有测试套件
- `ios-client/`：iOS 端已交付，不因 Android 端调整
- 根目录的 PRD / DEV-PLAN / 原型：视觉与需求基准

自检命令：

```bash
git status --porcelain | grep -vE '^(A|\?\?) (android-client/|specs/android-client/|notes/)' \
  && echo "❌ 改到了范围外文件" || echo "✅ 只动了新增文件"
```

---

## 2. 目标目录与文件职责

```text
android-client/
├── settings.gradle.kts
├── build.gradle.kts                    # 插件版本统一在此声明
├── gradle/libs.versions.toml           # 版本目录：所有依赖版本只在这里写
├── gradlew / gradle/wrapper/           # wrapper 必须入库，保证他人构建一致
├── Scripts/
│   ├── build.sh                        # assembleDebug
│   ├── test.sh                         # 单测 / UI 测试 / 全量 三档
│   └── install.sh                      # 启动 AVD + 安装 + 启动 App
└── app/
    ├── build.gradle.kts                # compileSdk 37 / minSdk 26 / targetSdk 37
    ├── src/main/AndroidManifest.xml    # 只声明 INTERNET
    ├── src/main/res/xml/network_security_config.xml   # 明文白名单
    └── src/main/java/com/zengzini/flomotest/
        ├── MainActivity.kt             # 单 Activity + Scaffold + 底部导航
        ├── core/
        │   ├── ApiClient.kt            # 唯一网络出口（OkHttp + 序列化）
        │   ├── ApiError.kt             # 错误三分类 + 错误码→界面动作
        │   ├── ApiModels.kt            # 与契约一一对应的数据类
        │   ├── SettingsStore.kt        # DataStore：只存 baseUrl
        │   └── Polling.kt              # 轮询 Flow（可注入间隔）
        ├── ui/theme/                   # Color / Type / Theme / ExtendedColors
        ├── ui/components/              # MetricBand / HintBanner / StatusBadge / EmptyState / SkeletonRow
        ├── feature/cases/              # 列表、详情、筛选、模式确认（各 ViewModel + Screen）
        ├── feature/runs/               # 记录列表、进度/结果页
        ├── feature/result/             # 用例结果详情
        └── feature/settings/           # 设置页
    ├── src/debug/java/.../UITestMode.kt            # fixture 拦截器（只在 debug 变体）
    ├── src/test/java/...                           # JVM 单测
    └── src/androidTest/java/...                    # Compose UI 测试
```

**职责红线**

1. 只有 `ApiClient` 能构造 `OkHttpClient` / `Request`；页面里出现 URL 就说明有第二套请求逻辑。
2. ViewModel 不引用任何 `androidx.compose.*` 类型；Screen 不直接调用 `ApiClient`。
3. 颜色、字号、间距只从 `ui/theme` 取；组件里出现 `Color(0xFF...)` 视为不规范。

---

## 3. 里程碑与任务拆解

> 一次只做一个 T，做完立刻跑该 T 的验收命令并在 `specs/android-client/spec.md` 证据表追加一行。

### M0 工程骨架（先让空壳跑起来）

**T0.1 生成工程并跑通空壳**

- 改动：`settings.gradle.kts`、`build.gradle.kts`、`gradle/libs.versions.toml`、`app/build.gradle.kts`、`AndroidManifest.xml`、`MainActivity.kt`、`ui/theme/*`
- 实现要点：
  - 用 Android Studio「Empty Compose Activity」向导生成，**不手写版本号**；生成后把版本统一搬进 `libs.versions.toml`
  - `compileSdk 37` / `targetSdk 37` / `minSdk 26`；`namespace = "com.zengzini.flomotest"`
  - Manifest 只声明 `android.permission.INTERNET`，`android:usesCleartextTraffic` 保持默认（由 `network_security_config` 决定）
  - `enableEdgeToEdge()` + `Scaffold` + `NavigationBar` 三个 Tab 占位
- 验收：
  ```bash
  cd android-client && ./gradlew :app:assembleDebug
  bash Scripts/install.sh
  adb shell am start -W -n com.zengzini.flomotest/.MainActivity   # TotalTime 有值即启动成功
  ```

**T0.2 构建 / 测试 / 安装三个脚本**

- 改动：`Scripts/build.sh`、`test.sh`、`install.sh`
- 实现要点：
  - `install.sh` 自己找 AVD（`emulator -list-avds` 取第一个）、`adb wait-for-device`、`adb install -r`、`am start`
  - `test.sh` 一个参数三档：`all`（默认）/ `unit` / `ui`；`ui` 档先确保设备在线
  - 脚本从任意目录可执行（`cd "$(dirname "$0")/.."`）
- 验收：
  ```bash
  cd /tmp && bash /path/to/android-client/Scripts/build.sh && bash /path/to/android-client/Scripts/test.sh unit
  ```

**T0.3 网络层 + 设置页打通 `/healthz`**

- 改动：`core/ApiClient.kt`、`core/ApiError.kt`、`core/SettingsStore.kt`、`feature/settings/SettingsScreen.kt`、`res/xml/network_security_config.xml`
- 实现要点：
  - `network_security_config.xml` 白名单：`10.0.2.2`、`127.0.0.1`、`192.168.0.0/16` 等；`cleartextTrafficPermitted="true"` 仅对白名单域
  - 默认地址模拟器 `http://10.0.2.2:8080`；真机留空 + 引导文案
  - `ApiError` 三分类：`Transport` / `Api(code, message, status, currentRunId)` / `Decoding`，并给出 `userMessage` 与 `suggestion`
  - 设置页三态：检测中 / 已连接 · N 条用例 / 失败（三类原因：地址错、服务未起、明文被拦）
- 验收：
  ```bash
  .venv/bin/python -m test_platform --port 8080        # 仓库根下启动服务
  bash android-client/Scripts/install.sh
  curl -s http://127.0.0.1:8080/healthz          # 返回里的 cases 与设置页显示的 N 比对
  ```

### M1 用例列表与详情（只读）

**T1.1 数据模型与列表请求状态机**

- 改动：`core/ApiModels.kt`、`feature/cases/CaseListViewModel.kt`
- 实现要点：
  - `@Serializable` + `@SerialName` 显式映射 snake_case，不用全局命名策略（与 iOS 同一理由：避免误伤其它接口字段）
  - 状态：`Idle / Loading / Loaded(items, total) / Empty / Failed(message, suggestion)`
  - 搜索防抖 300ms（`MutableStateFlow.debounce`）+ **请求令牌** `generation` 丢弃过期响应
  - 筛选参数为空时**不拼该参数**（不是传空串）
- 验收：
  ```bash
  ./gradlew :app:testDebugUnitTest --tests '*CaseListViewModelTest*'
  curl -s 'http://127.0.0.1:8080/api/cases?page=1&page_size=50'   # 返回里的 total 与界面「共 N 条」比对
  ```

**T1.2 列表页五态 + 骨架屏**

- 改动：`feature/cases/CaseListScreen.kt`、`ui/components/CaseRow.kt`、`SkeletonRow.kt`、`EmptyState.kt`
- 实现要点：行高 72dp 与骨架同高；五态齐全；页脚只写「共 N 条」；顶部刷新按钮 + 下拉刷新；同关键词重载静默刷新（保留列表与滚动位置）
- 验收：`./gradlew :app:assembleDebug` + 模拟器截图核对五态

**T1.3 筛选面板与多选态**

- 改动：`feature/cases/FilterSheet.kt`、`CaseListScreen.kt`、`CaseListViewModel.kt`
- 实现要点：类别/级别两个 `FilterChip` + 计数胶囊（横向滚动）；`ModalBottomSheet` 选择；多选态：勾选/全选/已选计数/0 选中禁用；停用行不可勾选
- 验收：筛选参数单测 + `curl '…/api/cases?category=边界场景&level=P1'` 比对 `total`

**T1.4 用例详情页（只读）**

- 改动：`feature/cases/CaseDetailViewModel.kt`、`CaseDetailScreen.kt`
- 实现要点：四区块（基本信息/输入指令/期望结果/期望工具）；`SelectionContainer` 可复制；底部固定「执行这条用例」；停用态 `HintBanner(warning)` + 按钮禁用；无编辑入口
- 验收：`./gradlew :app:testDebugUnitTest --tests '*CaseDetailViewModelTest*'` + 手工比对 UI 设计 §4 P2

### M2 触发执行（核心链路）

**T2.1 创建执行与错误码映射**

- 改动：`core/ApiClient.kt`（POST）、`core/ApiError.kt`（`runRecovery`）、`CaseListViewModel.kt`
- 实现要点：请求体 `{"case_ids":[...],"mode":"offline"|"real"}`；`case_ids` 排序后提交（同选择同请求体，便于比对日志）；六个错误码 → 动作映射：

  | code | 界面行为 |
  |---|---|
  | `insufficient_balance` / `model_key_missing` | 提示 + 「改用离线」，不跳进度页 |
  | `run_in_progress` | 提示 + 「查看当前执行」（用 `current_run_id`） |
  | `case_not_found` | 提示 + 回列表刷新 |
  | `empty_selection` / `invalid_mode` | 兜底通用错误（客户端前置校验应拦住） |
  | 其它 | 通用失败 + 重试 |
- 验收：`./gradlew :app:testDebugUnitTest --tests '*CreateRunTest*'`（六分支各一条）

**T2.2 真实模式确认面板**

- 改动：`feature/cases/ModeConfirmSheet.kt`、`CaseListViewModel.kt`
- 实现要点：`ModalBottomSheet`；展示实时余额（进面板时 `force=true` 拉一次）；余额 `blocksExecution=true` 时主按钮**直接禁用**（不让用户点了再收 422）；离线模式绝不弹
- 验收：单测（离线不弹 / 余额拦截 / 模式进请求体）+ 手工点一次

**T2.3 执行进度页与轮询**

- 改动：`feature/runs/RunDetailViewModel.kt`、`RunDetailScreen.kt`、`core/Polling.kt`
- 实现要点：
  - `Polling.progress(interval = 1s)` 返回 `Flow`；`repeatOnLifecycle(STARTED)` 收集
  - 停止条件：终态 / 请求失败 / 页面不可见 / 协程取消——四者缺一就会出现"退到后台还在打接口"
  - 终态才拉一次 `/results`；拉失败只影响明细区，不把整页打成失败
  - 进度页**无主按钮**
- 验收：
  ```bash
  ./gradlew :app:testDebugUnitTest --tests '*PollingTest*'
  adb logcat -c && <进页面等终态> && adb logcat -d | grep -c '/api/runs/'   # 终态后计数不再增长
  ```

**T2.4 执行记录列表**

- 改动：`feature/runs/RunListViewModel.kt`、`RunListScreen.kt`
- 实现要点：2 秒轮询，全部终态即停；行内显示编号/状态/通过率/模式/开始时间；`started_at` 为 null 显示「排队中」
- 验收：单测（三种轮询开关场景）+ `curl 'http://127.0.0.1:8080/api/runs?page_size=2'`

### M3 结果与失败排查

**T3.1 结果接口与指标带**

- 改动：`core/ApiModels.kt`（`RunResults`）、`RunDetailViewModel.kt`、`ui/components/MetricBand.kt`
- 实现要点：四格（通过率/P0 失败/总耗时/模式）；未终态不渲染；P0>0 该格反色 + 结论句；所有新字段可选解码
- 验收：`./gradlew :app:testDebugUnitTest --tests '*ResultsDecodingTest*'` + `curl /api/runs/{id}/results`

**T3.2 环境异常态**

- 改动：`ui/components/HintBanner.kt`、`RunDetailScreen.kt`
- 实现要点：`status=error` 或 `summary.error != nil` → 顶部 `HintBanner(error)`；通过率与 P0 失败显示「—」，**耗时与模式保留**（真实已知信息不该抹掉）
- 验收：用 fixture 构造异常批次截图核对（对应 UI 设计 V8）

**T3.3 用例结果详情页**

- 改动：`feature/result/CaseResultScreen.kt`、`ui/components/DiffSection.kt`、`StatusBadge.kt`
- 实现要点：期望/实际上下排列 + 五类 `kind` 中文标注；无回答显式写「没有产出最终回答」；日志默认折叠、横向滚动、限高 260dp
- 验收：单测（真实失败样本 + 老记录缺字段）+ 手工比对 UI 设计 §4 P5

### M4 打磨与验收

**T4.0 设置页补全（余额 + 关于）**

- 改动：`feature/settings/SettingsScreen.kt`、`core/ApiModels.kt`
- 实现要点：余额四态（ok/insufficient/nokey/unknown）；`unknown` 不报错、不拦用户；关于里写明「模拟器 10.0.2.2 / 真机局域网 IP」
- 验收：单测四态解码 + 手工看一次

**T4.1 深色与字体缩放**

- 改动：`ui/theme/*`、列表行与筛选胶囊布局
- 实现要点：所有色走主题；`sp` 字号；筛选胶囊改 `FlowRow`/横向滚动；去掉固定高度
- 验收：`adb shell cmd uimode night yes` + `adb shell settings put system font_scale 1.3` 后截图

**T4.2 无障碍标签**

- 改动：各列表行、指标带、进度、横幅
- 实现要点：`semantics(mergeDescendants = true)` + `contentDescription`；状态补 `stateDescription`；图标按钮必须有描述
- 验收：TalkBack 走三条主路径（录屏）

**T4.3 Compose UI 测试**

- 改动：`src/debug/java/.../UITestMode.kt`、`src/androidTest/java/.../CoreFlowsTest.kt`
- 实现要点：`UITestMode` 以 OkHttp `Interceptor` 形式替换响应（只换传输层）；用例覆盖：列表渲染 / 进详情 / 离线执行进进度页 / 真实模式必弹确认 / 空态 / 连接失败给重试
- 验收：
  ```bash
  bash Scripts/test.sh all      # 单测 + UI 测试
  ```

---

## 4. 接口契约（客户端消费口径）

字段定义不复制，见 [Web PRD §15](../PRD-test-platform.md) 与 [api-json spec](../specs/api-json/spec.md)。客户端只记四条铁律：

1. `pass_rate` 未结束时是 `null` → 界面显示「进行中」，**绝不显示 0%**。
2. `summary.error != nil` 表示整批未真正执行 → 与"用例未通过"是两件事，界面必须分开表达。
3. 所有可选字段用可选类型 + 默认值解码，历史记录缺列不许崩。
4. 内部代号（`missing` 等）不上界面，只显示 `kind_labels` 的中文。

---

## 5. 关键实现骨架

### 5.1 错误模型

```kotlin
sealed interface ApiError {
    data class Transport(val detail: String) : ApiError
    data class Api(
        val code: String,
        val message: String,
        val status: Int,
        val currentRunId: Int? = null,
    ) : ApiError
    data class Decoding(val detail: String) : ApiError
}

/** 创建执行失败后界面该给的出路；视图只按枚举分支，不比较字符串。 */
enum class RunRecovery { SwitchToOffline, ShowCurrentRun, RefreshList, Retry }

val ApiError.runRecovery: RunRecovery
    get() = when (this) {
        is ApiError.Api -> when (code) {
            "insufficient_balance", "model_key_missing" -> RunRecovery.SwitchToOffline
            "run_in_progress" -> RunRecovery.ShowCurrentRun
            "case_not_found" -> RunRecovery.RefreshList
            else -> RunRecovery.Retry
        }
        else -> RunRecovery.Retry
    }
```

### 5.2 列表请求：防抖 + 请求令牌

```kotlin
private var generation = 0

fun search(keyword: String) {
    searchJob?.cancel()
    searchJob = viewModelScope.launch {
        delay(300)                       // 防抖只减少请求数，不保证顺序
        val token = ++generation
        val page = runCatching { repo.listCases(keyword = keyword, page = 1) }
            .getOrElse { error ->
                if (token == generation) _state.value = State.Failed(error.userMessage, error.suggestion)
                return@launch
            }
        if (token != generation) return@launch   // 过期响应整包丢弃
        _state.value = if (page.items.isEmpty()) State.Empty else State.Loaded(page.items, page.total)
    }
}
```

### 5.3 轮询

```kotlin
object Polling {
    val progressInterval = 1.seconds

    fun <T> loop(
        interval: Duration = progressInterval,
        fetch: suspend () -> T,
        isTerminal: (T) -> Boolean,
    ): Flow<T> = flow {
        while (currentCoroutineContext().isActive) {
            val value = fetch()
            emit(value)
            if (isTerminal(value)) return@flow
            delay(interval)
        }
    }
}

// Screen 侧：页面不可见即停，回来自动续上
LifecycleResumeEffect(Unit) { onPauseOrDispose { vm.stop() } }
```

### 5.4 明文白名单

```xml
<!-- res/xml/network_security_config.xml -->
<network-security-config>
    <base-config cleartextTrafficPermitted="false" />
    <domain-config cleartextTrafficPermitted="true">
        <domain includeSubdomains="false">10.0.2.2</domain>
        <domain includeSubdomains="false">127.0.0.1</domain>
        <!-- 真机调试时把 Mac 的局域网 IP 逐一加进来，例如： -->
        <domain includeSubdomains="false">192.168.232.215</domain>
    </domain-config>
</network-security-config>
```

> 注意：`domain-config` 只接受**具体域名或 IP 字面量**，不接受 CIDR 网段（写 `192.168.0.0` 不会匹配 `192.168.1.5`）。局域网换 IP 后必须改这份配置重新打包，否则表现为"请求直接失败且界面无提示"——排障先看 `adb logcat | grep -i cleartext`。

### 5.5 UI 测试的传输层替换

```kotlin
// src/debug/java/.../UITestMode.kt
class FixtureInterceptor : Interceptor {
    override fun intercept(chain: Interceptor.Chain): Response {
        val request = chain.request()
        val fixture = fixtureFor(request.method, request.url.encodedPath)
        return Response.Builder()
            .request(request).protocol(Protocol.HTTP_1_1)
            .code(fixture.status)
            .message("fixture")
            .body(fixture.body.toResponseBody("application/json".toMediaType()))
            .build()
    }
}
```

只替换这一层，`ApiClient`、Repository、ViewModel、导航全部跑生产代码——UI 测试才具备回归价值。

---

## 6. 脚本约定

| 脚本 | 职责 | 关键点 |
|---|---|---|
| `Scripts/build.sh` | `./gradlew :app:assembleDebug` | 从任意目录可执行；失败即退出（`set -euo pipefail`） |
| `Scripts/test.sh` | 三档：`all` / `unit` / `ui` | `ui` 档先 `adb wait-for-device`；`all` = 单测 + UI |
| `Scripts/install.sh` | 起 AVD（未运行则 `emulator -avd` 后台启动）→ `adb install -r` → `am start` | AVD 名可用 `AVD=xxx` 覆盖 |

---

## 7. 测试计划

| 层级 | 位置 | 覆盖 | 判定 |
|---|---|---|---|
| L1 单元 | `src/test` | 解码、状态机、防抖与令牌、轮询停止、错误码映射 | `testDebugUnitTest` 全绿 |
| L2 网络 | `src/test` + MockWebServer | 六错误码、超时、畸形 JSON | 每个码一条断言 |
| L3 UI | `src/androidTest` | 六条主/异常路径 | `connectedDebugAndroidTest` 全绿 |
| L4 契约 | `curl` 对照 | 列表 `total`、执行 201、结果字段 | 与界面数字一致 |

**门禁**：单测覆盖率 ≥ 70%（Compose 布局代码不追覆盖率，逻辑层必须高）；`./gradlew :app:lintDebug` 无 Error；提交前 `git status` 只含新增文件。

---

## 8. 不作范围（本轮明确不做）

- 平板/横屏/折叠屏适配、多语言
- 上架 Google Play、release 签名与混淆
- 离线缓存、断点续传
- 推送通知（内网无 FCM）
- 自定义 App 图标与启动图（M4 后另议）
- 服务端任何改动

---

## 9. 验收清单（逐条勾）

| # | 项 | 命令/方式 |
|---|---|---|
| 1 | 空壳可构建可启动 | `./gradlew :app:assembleDebug` + `am start -W` |
| 2 | 设置页连通 | 显示「已连接 · N 条用例」，N 与 `/healthz` 一致 |
| 3 | 列表条数与筛选 | 与 `curl /api/cases` 的 `total` 逐项一致 |
| 4 | 触发执行 | `POST /api/runs` 返回 201 并进进度页 |
| 5 | 六错误码分支 | 单测覆盖，各一条 |
| 6 | 轮询会停 | 终态后 `logcat` 不再出现该接口 |
| 7 | 结果口径 | 未终态无指标带；异常显示「—」+ 红横幅 |
| 8 | 服务端零改动 | `git status` 只含 `android-client/` |
| 9 | 深色与最大字号 | 截图无截断重叠 |
| 10 | TalkBack | 三条主路径朗读完整 |

---

## 10. 里程碑依赖图

```text
T0.1 ─▶ T0.2 ─▶ T0.3 ─▶ T1.1 ─▶ T1.2 ─▶ T1.3 ─▶ T1.4
                                    └────▶ T2.1 ─▶ T2.2
                                              ├──▶ T2.3 ─▶ T3.1 ─▶ T3.2
                                              │             └──▶ T3.3
                                              └──▶ T2.4 ─▶ T4.0
                                                        └──▶ T4.1 ─▶ T4.2 ─▶ T4.3
```

关键路径：`T0.1 → T0.3 → T1.1 → T2.1 → T2.3 → T3.1 → T3.3`。M4 的四项可并行。

---

## 11. 已知限制（要写进设置页「关于」，不只说给开发听）

1. **只支持明文 HTTP 的局域网地址**：地址不在白名单内会连接失败；换网段需要改 `network_security_config.xml` 重新打包。
2. **模拟器必须用 `10.0.2.2`**，填 `127.0.0.1` 连的是模拟器自己。
3. **无鉴权**：服务端本身没有登录，任何能访问该地址的人都能触发执行，仅限可信局域网。
4. **无后台任务**：App 退到后台即停止轮询，回来才会补状态；不做常驻通知。
5. **debug 签名**：APK 不能上架，仅供内部安装。
