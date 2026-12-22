# 2026-12-22 工作总结

> 覆盖范围：本日全部 53 个提交（`af9786f` → `0bfc52a`），重点记录下午到晚上的 Android 客户端从 0 到 1，
> 以及由此暴露并修复的「接口字段类型漂移」缺陷与配套的契约快照门禁。
> 上午的 Web 测试平台 / iOS 客户端交付详见 `notes/test-platform-delivery-summary.md` 与 `notes/2026-12-22-工作总结.md`。

## 0. 一句话结论

今天从零交付了第三个客户端（Android），并在它身上抓出一个**只在真实模式才复现**的接口契约缺陷；
修完没有停在"改代码"，而是把"字段类型靠手抄样本猜"这个根因一起收口成了三端共用的契约快照门禁。
所有改动已推送，`main` 与 `origin/main` 一致。

## 1. 交付规模

| 维度 | 数字 |
|---|---|
| 提交总数 | 53 |
| 改动文件 | 170 |
| 新增行数 | 24,218 |
| 其中 Android 客户端 + 契约快照 | 74 文件 / 6,742 行 |
| 测试代码占 Android 改动 | 1,408 行单测 + 163 行 UI 测试（占 41%） |

Android 代码分布：`src/main` 3,785 行 · `src/test` 1,408 行 · `src/androidTest` 163 行 · `src/debug`（fixture）189 行 · 配置/脚本/文档 369 行。

## 2. 五条交付线

| # | 交付线 | 状态 | 关键产出 |
|---|---|---|---|
| 1 | 轻量 SDD 规范体系 | 完成 | `.trae/rules/project_rules.md`、`specs/_template/spec.md` |
| 2 | Web 测试平台（离线 + 真实双模式） | 完成 | `test_platform/`、用例管理、执行器、余额预检 |
| 3 | 移动端 JSON 接口 | 完成 | 6 个接口 + 统一错误体（`specs/api-json/`） |
| 4 | iOS 客户端 | 完成（2 处主动放弃） | 真机可跑，54 条单测 + 6 条 UI 测试 |
| 5 | **Android 客户端** | **完成 17/17 任务** | Compose 单 Activity + 三 Tab，63 单测 + 7 UI 测试 |
| 6 | **接口契约快照门禁** | **完成 8 接口** | 8 份样本 + 17 条服务端断言 + 两端解码测试 |

## 3. 时间线

| 时间 | 事件 |
|---|---|
| 11:48–14:18 | 建立 SDD 规则 → 测试平台 MVP → 补齐中文注释与交付总结 |
| 15:07–15:27 | 移动端 JSON 接口定稿；iOS 客户端立项（PRD/UI/开发计划） |
| 15:52–17:34 | iOS 完成 T0.1–T4.3（含深色模式、无障碍、UI 测试） |
| 18:14–18:54 | iOS 真机签名链修复、本地网络权限；当日总结文档 |
| 19:37–19:44 | Android 立项：PRD / UI 设计 / 开发计划 / spec |
| 20:46–21:27 | **Android 完成 T0.1–T3.3**（16 个任务，41 分钟） |
| 21:30–22:00 | 环境自测：单测 54 条全绿；UI 测试首跑 7 条全挂 → 排障 |
| 22:00–22:20 | 修复 Espresso/API 37 不兼容、UI 测试首屏竞态、假绿断言 |
| 22:15–22:40 | 用户反馈在线模式报错 → 定位 `current` 类型错配 → 修复 + 契约快照落地 |
| 22:40 | 两个提交推送到远程 |

## 4. Android 客户端任务全表（17 项）

| 任务 | 内容 | 验收方式 | 结果 |
|---|---|---|---|
| T0.1 | 工程空壳跑通构建与启动 | `assembleDebug` + `am start -W` | 通过（冷启动 3020ms） |
| T0.2 | 构建/测试/安装三脚本 | 在 `/tmp` 下调用 | 通过 |
| T0.3 | 网络层 + 设置页打通 `/healthz` | 9 条单测 | 通过 |
| T1.1 | 数据模型与列表状态机 | 7 条单测（含防抖、请求乱序） | 通过 |
| T1.2 | 列表五态 + 骨架屏 | UI dump 验证 | 通过 |
| T1.3 | 筛选面板与多选态 | 参数单测 + 手工 | 通过 |
| T1.4 | 用例详情页 | 3 条单测 | 通过 |
| T2.1 | 创建执行与错误码映射 | 9 条单测（6 个 code 各一条） | 通过 |
| T2.2 | 真实模式确认面板 | 3 条单测 | 通过 |
| T2.3 | 进度页与轮询 | 3 条单测（终态即停） | 通过（晚间补缺陷修复） |
| T2.4 | 执行记录列表 | 3 条单测 | 通过 |
| T3.1 | 结果接口与指标带 | 4 条单测 | 通过 |
| T3.2 | 环境异常态（横幅 + 指标降级） | 5 条单测 | 通过 |
| T3.3 | 用例结果详情页 | 8 条单测 | 通过 |
| T4.1 | 深色模式与字体缩放 | `uimode night yes` + `font_scale 1.3` | 通过 |
| T4.2 | 无障碍标签 | TalkBack 三条主路径 | 通过 |
| T4.3 | Compose UI 测试 | `Scripts/test.sh all` | 通过（7 条，4 轮无 flake） |

架构取向：单 Activity + Compose + Navigation（三 Tab 各自保留返回栈）、零 DI 框架、
`ApiClient` 是唯一网络出口、五态用 `sealed interface` 表达互斥状态。

## 5. 三个技术难题（本次工作量的大头）

### 5.1 Espresso 3.6.1 与 API 37 不兼容 —— 7 条 UI 测试 100% 失败

**现象**：`NoSuchMethodException: android.hardware.input.InputManager.getInstance []`，堆栈落在 `Espresso.onIdle`。

**定位**：反编译比对版本差异后确认，3.6.1 在**构造**事件注入器时就反射调用 `InputManager.getInstance()`，
而该隐藏方法在新系统已删除——即使测试从不注入真实触摸事件，`onIdle` 也会崩。

**修复**：`espresso 3.6.1 → 3.7.0`、`androidx.test.ext:junit 1.2.1 → 1.3.0`。
3.7.0 的 `getInputManager()` 在 `SDK >= 23` 时改走 `Context.getSystemService`。

**方法要点**：先 `javap` 看 3.7.0 的字节码确认它真的改了实现，再动版本号——避免"升级试试看"式的瞎试。

### 5.2 UI 测试首屏竞态 —— 升级后仍有 3 条 10s 超时

**现象**：同一轮 7 条里 4 过 3 挂，挂的都是首个 `waitForText`。

**根因**：原写法是「装 fixture → `recreate()`」。但 `recreate()` 会复用 ViewModel，
`init` 里那次加载不会重跑——首屏请求到底走 fixture 还是走真实网络，取决于
DataStore 读地址与网络超时的赛跑。

**修复**：改用 `RuleChain.outerRule(FixtureRule()).around(composeRule)`，
fixture 在 Activity 启动**之前**装好；场景由方法上的 `@WithFixture` 声明。

**顺带修掉的假绿**：`assert(empty)` 是 Kotlin 的 `assert`，编译后受 `_Assertions.ENABLED` 保护，
Android 上默认关闭 → 该断言等于空跑。改成 `org.junit.Assert.assertTrue` 并带上实际节点数。

### 5.3 在线模式「响应格式异常」—— 只有在真实模式才复现的契约缺陷

**现象**：进「执行 #54」整页报 `加载失败：响应格式异常：可能客户端与服务端版本不一致`。

**根因**：`GET /api/runs/{id}` 的 `current` 服务端给的是对象 `{"case_id","name"}`，
Android 却建成了 `String?` → 反序列化失败 → `ApiError.Decoding`。

**为什么只有在线模式炸**：`current` 只在有 `running` 行时非 null。离线批秒级跑完，
首个轮询时早已 `finished`、`current = null`，所以一直是好的；真实模式单条要跑几秒，
首个轮询必然拿到对象 → 必现。iOS 端 `Models.swift` 本来就是 `Current?`，属 Android 单端漏配。

**修复**：新增 `RunningCaseDto(case_id, name)`，`current` 改该类型；页面取名字走
`runningCaseName`（`current.name` 优先、`current_case` 兜底）。

**实测证据**（模拟器 + 真实服务端，离线 6 条避免模型费用）：

```
✅ 捕到执行中：['正在执行：搜索命中']
✅ 执行中未报错，终态：['全部通过','已完成 6/6 · 通过 6 · 失败 0','通过率','100%',...]
```

## 6. 契约快照门禁（把根因收口）

### 6.1 为什么单测没挡住

原 `test_api_json.py` 的进度断言只覆盖"没有 running 行"的场景，`current` 恒为 null；
Android 的 fixture 是照着客户端的错误假设手写的。**两边都自洽，于是都没红。**

### 6.2 落地内容

| 层 | 内容 |
|---|---|
| 样本 | `specs/api-json/samples/` 8 份真实响应，服务端 pytest 与 Android/iOS 单测共用同一份 |
| 服务端 | `test_contract_snapshot.py` 17 条：8 接口形状比对 + 关键字段类型显式断言 |
| Android | test resources 挂载 samples，`ApiClientTest` 用 `getResource` 读取，不再手抄 JSON |
| iOS | `project.yml` 把 samples 打进测试 bundle，新增 `ContractSampleTests` 7 条 |
| CI | 不改 `python-ci.yml`，新测试由既有 pytest 步骤自动带上 |

### 6.3 设计演进：类型树 → 键路径集合

第一版按"键集合 + 每个字段的 JSON 类型"比对，**首跑就被现实打回**：

- `started_at` 在未开始的批次里是 `null`、终态是字符串；
- `p0_failed_cases` 常态是空列表，从空列表推不出元素类型。

单份样本表达不了"可空"与"空集合"，硬比类型会把正常数据判成漂移，门禁很快会没人信。改为两层：

| 层 | 抓什么 |
|---|---|
| 键路径集合（`items[].started_at`）必完全一致 | 字段改名、删除、嵌套层级变化 |
| 关键字段类型显式断言（`current` 是 dict、终态 `pass_rate` 是 int、`blocks_execution` 是 bool） | 类型漂移——即本次线上缺陷那一类 |

### 6.4 负向验证（门禁是否真的会红）

| 改动 | 期望 | 实测 |
|---|---|---|
| 服务端 `current` 改成字符串 | 红，报 `current 应为对象，实际 str` | ✅ 2 条红 |
| 样本 `input_preview` 改名 | 红，diff 列出多/少的键路径 | ✅ 1 条红 |
| 样本 `current` 改成字符串 → Android 单测 | 红 | ✅ `执行中进度 current 是对象` 红 |

判据提醒：负向验证要看**红得对**——`JsonDecodingException` / `current 应为对象` 是门禁生效；
若是 `Network` / `找不到契约样本` 则是环境问题，不算门禁在起作用。

## 7. 最终验证证据

| 套件 | 命令 | 结果 |
|---|---|---|
| 平台接口 + 契约 | `pytest test_platform/tests -q --cov=test_platform --cov-fail-under=80` | **133 passed**，覆盖率 **91.19%** |
| 协议 trace | `python tests/check_trace.py test_trace.jsonl` | **PASS** |
| 旧套件回归 | `pytest tests/ deepeval_test/tests -q --cov=src --cov-fail-under=90` | **113 passed / 1 skipped** |
| Android 单测 | `cd android-client && bash Scripts/test.sh unit` | **63 passed** |
| Android UI | `bash Scripts/test.sh ui` | **7 passed**（连跑 4 轮无 flake） |
| iOS 单测 | `cd ios-client && bash Scripts/test.sh unit` | **68 tests / 0 failures / 2 skipped** |
| 服务端零改动 | `git diff --stat test_platform/services/` | 无输出 |

## 8. 工程决策与取舍

| 决策 | 取舍 |
|---|---|
| UI 测试替换**最底层 OkHttp**，而非在 ViewModel 塞假数据 | 后者会让 UI 测试跑另一套代码，线上解码错误照样漏网；代价是 `ApiClient` 多一个测试钩子（release 恒为 null，零开销） |
| fixture 放 `src/debug` 而非 `src/main` | 假数据不进 release 包；代价是 androidTest 只能用 debug 变体跑 |
| 契约快照只比形状、不比数值 | 比全文会让快照随每次执行漂移，报警无意义 |
| 不做快照自动更新 | 快照变化必须是人先确认服务端改动是有意的，否则门禁退化成"记录当前行为" |
| iOS 不为 `case_detail` 造模型 | T1.4 已按用户决定放弃，造一个没人用的模型属反向工程；该接口由服务端断言 + Android 解码覆盖 |

## 9. 遗留项与风险

| # | 项 | 影响 | 建议 |
|---|---|---|---|
| 1 | `compileSdk 36` 跑在 API 37 镜像上，AGP 8.6 官方只支持到 35 | 已用 `suppressUnsupportedCompileSdk` 压制；工具链随时可能卡死 | 单独开 spec 升级 AGP + compileSdk |
| 2 | Android 设置页、用例结果页无 UI 级测试 | 改动这两处只能靠手工回归 | 补 2 条 Compose 测试 |
| 3 | UI 测试未进 CI | 依赖模拟器，托管 runner 成本高 | 暂维持本地/自托管执行 |
| 4 | 契约快照只覆盖 8 个 JSON 接口 | HTML 路由与 `/export` 未纳入 | 不是移动端依赖面，按需再扩 |
| 5 | iOS 缺 `case_detail` 模型 | 该接口仅两端覆盖中的一端 | 补 iOS 详情页时一并加 |
| 6 | 真机（非模拟器）Android 未验证 | 局域网权限、明文 HTTP 配置可能有差异 | 参照 iOS 真机联调流程走一遍 |

## 10. 下一步建议（按性价比）

1. **先升级工具链**：AGP 8.6 已超期服役，拖得越久一次升级牵动的依赖越多。
2. **补 Android 剩余 UI 测试**：设置页改地址后的三类失败提示、结果页差异区渲染。
3. **把负向验证脚本化**：今天三个负向验证都是手工改文件再还原，容易漏还原；可做成 `Scripts/verify-contract.sh`，跑完自动复原并断言"红得对"。
4. **失败可诊断性**：`waitForText` 超时只报"Condition still not satisfied"，建议失败时 dump 语义树，省掉反复加 sleep 试错。

## 11. 附录

### 常用命令

```bash
# 服务端（模拟器经 10.0.2.2 访问宿主机）
.venv/bin/python -m test_platform --port 8090

# Android
cd android-client && bash Scripts/install.sh      # 起 AVD + 装包 + 启动
bash Scripts/test.sh unit | ui | all

# iOS
cd ios-client && bash Scripts/test.sh unit

# 契约门禁
.venv/bin/pytest test_platform/tests/test_contract_snapshot.py -q
```

### 关键文件索引

| 用途 | 路径 |
|---|---|
| Android 规格与证据 | `specs/android-client/spec.md` |
| 契约快照规格 | `specs/api-contract-snapshot/spec.md` |
| 契约样本 | `specs/api-json/samples/` |
| Android 网络出口 | `android-client/app/src/main/java/com/zengzini/flomotest/core/ApiClient.kt` |
| Android UI 测试 | `android-client/app/src/androidTest/java/com/zengzini/flomotest/CoreFlowsTest.kt` |
| 契约断言 | `test_platform/tests/test_contract_snapshot.py` |
