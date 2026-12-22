# 2026-12-22 工作日报：SDD 规则落地 → Web 测试平台 → 移动端契约 → iOS 真机联调

- 日期：2026-12-22（11:48–18:28，30 个提交）
- 分支：`main`（本地领先远端，推送状态见 §10）
- 事实源：[PRD-test-platform](../PRD-test-platform.md) · [DEV-PLAN-test-platform](../DEV-PLAN-test-platform.md) · [PRD-ios-client](../PRD-ios-client.md) · [DEV-PLAN-ios-client](../DEV-PLAN-ios-client.md) · specs 四个功能文件
- 本文性质：当日工作记录与索引，**不作验收依据**；验收一律以 `specs/*/spec.md` 的证据表为准

## 0. 一句话结论

一天内从零建成三样东西并全部验证通过：**一套轻量 SDD 规则**、**一个可用的 Web 测试平台（离线+真实双模式）**、**一个能装到真机跑通三条主路径的 iOS 客户端**；仓库既有代码零改动，全部注释与文档齐备，剩两项必须真人执行的人工验证（VoiceOver 走查、3×3 可用性测试）与两条未交付任务（T1.4、T3.2）如实登记在第 10 节。

## 1. 今日产出总览

| # | 交付物 | 规模 | 状态 | 入口 |
|---|---|---|---|---|
| 1 | 轻量 SDD 流程规则 | 1 个规则文件（9 章 + 7 条硬门禁） | 完成，已入库并在全天强制生效 | [project_rules.md](../.trae/rules/project_rules.md) |
| 2 | Web 测试平台 `test_platform/` | 15 个生产模块 2402 行 + 测试 1579 行 | MVP 完成，116 条测试全绿，覆盖率 90.67% | [spec](../specs/test-platform/spec.md) · [交付总结](./test-platform-delivery-summary.md) |
| 3 | 移动端 JSON 接口契约 | 5 个接口 + 契约 spec | 完成并冻结，23 条接口测试 | [spec](../specs/api-json/spec.md) |
| 4 | iOS 客户端 `ios-client/` | 27 个源文件 + 7 个测试文件，Swift 共 5500 行 | 17 个 T 已交付、61 单测 + 6 UI 全绿，真机联调已通 | [spec](../specs/ios-client/spec.md) |

今日 Git 规模：**92 个文件、15993 行新增**（`git diff --shortstat af9786f^ HEAD`），其中无一行改动仓库既有业务代码（`src/`、`tests/`、`deepeval_test/` 全程未动，G3 门禁每日核对）。

## 2. 时间线（30 个提交）

| 时段 | 主线 | 提交 |
|---|---|---|
| 11:48 | SDD 规则 | `chore(rules)` 规则入库 |
| 12:13–12:47 | Web 平台立项与实现 | `docs(test-platform)` PRD + DEV-PLAN → `chore(sdd)` 台账 + UI 原型 → `feat(test-platform)` MVP → `fix` .env 加载 |
| 13:40–14:18 | 注释与交付文档 | 两轮中文注释补全 + 交付总结 |
| 15:04–15:18 | 移动端契约与 iOS 立项 | 5 个 JSON 接口 + 契约 spec → iOS PRD/DEV-PLAN/原型 → spec 立项 |
| 15:22–17:34 | iOS 功能开发 | T0.1→T4.3 共 17 个 T，逐个 T 一次提交 |
| 18:14–18:28 | 真机联调 | 签名配置 → Team ID 修正 → 默认地址与本地网络权限 |

## 3. 线一：轻量 SDD 流程落地

规则只做一件事：把「先规范、后编码、留痕迹」变成可判定的门禁，而不是又一份文档。

- **唯一事实源矩阵**：需求看 PRD、怎么做看 DEV-PLAN、视觉看原型、本次做什么看 `specs/<feature>/spec.md`、推导过程进 `notes/`。禁止第二份 PRD/计划。
- **spec 六块最小结构**：front-matter（含 `status`）、一句话目标、范围（含**不做项**）、可执行验收、任务表、证据表。
- **7 条硬门禁**：G1 无 spec 不动代码、G2 不做范围外、G3 不改既有代码、G4 不引入未声明依赖、G5 无证据不得 `done`、G6 测试不绿不提交，外加每阶段 5 条必跑命令。

**当日实际效果**：iOS 全程 17 个 T 每个 T 一次提交、每条验收命令留证据，累计 66 条证据、69 条偏差记录；偏差表反过来成了最有价值的资产——它记录的是「为什么和原计划不一样」，而不是「做了什么」。

## 4. 线二：Web 测试平台（`test_platform/`）

### 4.1 架构与关键取舍

```text
浏览器 ──HTTP──▶ FastAPI (app.py)
                   ├─ services/cases.py   → SQLite(test_cases)
                   ├─ services/runs.py    → SQLite(test_runs / run_results)
                   ├─ services/balance.py → DeepSeek /user/balance（60s 缓存）
                   └─ executor.Runner（串行队列）
                        └─ 子进程 python -m test_platform.worker（NDJSON）
                             ├─ offline：ReplayLLM 固定决策（可复现、零成本）
                             └─ real   ：DeepSeek 自主决策（逐条重建 client）
                                  └─ src/agent_client → MCP stdio → src/server → src/flomo
```

| 取舍 | 理由 | 代价 |
|---|---|---|
| 子进程而非线程执行用例 | `run_agent` 改全局 `llm_client`、往 stdout `print`、内部 `asyncio.run`，线程方案会污染服务日志并并发串台 | 进程启动开销；`worker.py` 覆盖率无法被父进程采集（92%，已如实记录） |
| 串行队列 | 单实例单用户，用串行换零竞态 | 并发提交返回 409，吞吐受限 |
| Jinja2 + 原生 JS | 无 npm、无构建，测试人员零环境成本 | 前端交互复杂度上限低 |
| 详情页实时重算差异 | 判定口径调整后历史记录自动按新口径展示 | 每次打开详情多一次计算 |

### 4.2 判定口径（当前版本）

1. 期望工具为空 → 实际必须一次工具都不调；
2. 期望非空 → 期望序列须是实际序列的**保序子序列**，且有最终回答；
3. 多余调用：只读（`search_note`/`read_note`）记「多余·只读」**不判失败**；写/删仍判失败（安全底线）；
4. 环境故障与用例失败严格分层：单条失败=未通过，整批因环境问题没跑成=**异常**并给出原因，绝不显示 0% 通过率。

### 4.3 联调中发现并修复的 10 个真实缺陷

| # | 现象 | 根因 | 修复 |
|---|---|---|---|
| 1 | 404 走不到自定义页 | 只注册 FastAPI 处理器，Starlette 抛自己的类型 | 注册基类 `StarletteHTTPException` |
| 2 | 超时后 run 永远 running | 异常只在队列线程外层捕获 | `run_once` 内兜底并把未完成行标 error |
| 3 | 列表页空白 | 服务层返回 `items`，模板遍历 `cases` | 视图显式映射 + 断言 |
| 4 | 失败原因露出 `missing` 英文代号 | 模板直接渲染内部 kind | 中文标签映射，导出保留机器字段 |
| 5 | 真实模式 0 步无回答只说"未通过" | agent 日志被丢弃、`agent_client` 吞异常返回 None | 日志落 `stdout` 字段；空回答升级为错误；402 映射可行动文案 |
| 6 | 批量真实执行第 2 条起必失败 | `AsyncOpenAI` 连接池绑定已关闭的事件循环 | 每条用例前重建 client |
| 7 | "先 read 再 delete"被判多余 | 判定要求序列完全相等 | 保序子序列 + 只读宽容 |
| 8 | 有用例执行记录就删不掉 | 设计成"有引用禁止删除" | 允许删除、历史留存、详情页左连接兜底 |
| 9 | 11 条全 402 却显示 0% | 环境故障与用例失败未分层 | 整批发 `fatal`，run 与行标「异常」 |
| 10 | 充值后仍被余额预检拦截 | `.env` 只在 `import src.agent_client` 时加载，服务父进程从不导入 | `create_app` 显式 `load_project_env()` |

第 10 条最值得记：**执行链路正常、预检链路异常**——worker 子进程自己会加载 `.env`，所以现象是"明明有 Key 却说没有"，排障方向极易被带偏到接口层。

### 4.4 服务端接口面

页面路由 7 条（用例 CRUD/执行/结果/帮助）+ 移动端 JSON 接口 6 条（`/api/cases`、`/api/cases/{id}`、`/api/runs` POST、`/api/runs` GET、`/api/runs/{id}`、`/api/runs/{id}/results`、`/api/balance`）。后者为 iOS 客户端需要而新增，契约冻结在 [specs/api-json](../specs/api-json/spec.md)，客户端不再因展示需求变更接口。

## 5. 线三：移动端 JSON 接口契约

- 5 个计划内接口 + 1 个执行记录列表（T2.4 时发现服务端只有 `POST /api/runs`，无法凭空造数据，按移动端契约暴露 `run_service.list_runs`，不重复实现分页）+ 1 个余额接口（T4.0 时按 FR-1.5 补）。
- 全部字段用 `decodeIfPresent` 兼容历史记录缺失列：老执行记录点开不许白屏。
- 余额查询失败返回 **200 + `state=unknown`** 而非 5xx：余额是附加信息，查不到不代表服务不可用。
- `pass_rate` 未结束时一律 `null`（列表与详情同口径），避免同一批数据在两个页面显示不同结论。

## 6. 线四：iOS 客户端（`ios-client/`）

### 6.1 交付内容

- 工程：XcodeGen 声明式生成（`.xcodeproj` 不入库），iOS 17.0，**零第三方依赖**，ATS 仅放行 `NSAllowsLocalNetworking`。
- 三 Tab：用例（只读+多选执行）/ 执行记录 / 设置（地址、连通性、余额、关于）。
- 已交付 T：T0.1 T0.2 T0.3 T1.1 T1.2 T1.3 T2.1 T2.2 T2.3 T2.4 T3.1 T3.3 T4.0 T4.1 T4.2 T4.3（T1.4、T3.2 见 §10）。
- 测试：61 条单测（2 条 `LIVE_SERVER_URL` 门控跳过）+ 6 条 UI 用例（含"真实模式必须弹确认面板"）。

### 6.2 三个值得记的技术判断

1. **UI 测试只替换最底层 `URLProtocol`**，不用 FakeClient。若在 ViewModel 层塞假实现，UI 测试跑的是假代码路径，解码/分页/错误映射可能与线上分叉，测试就失去意义。
2. **排查"刷新不了"不是加按钮就完事**：根因是页脚写着"下拉可刷新"，而用户停在列表底部，向下拖只会往回滚。修复是三件事——导航栏加刷新按钮、页脚改成「共 N 条」、同关键词重载改静默刷新（不清空列表、不丢滚动位置）。
3. **语义色不能直接当按钮底色**：深色模式下语义色为当文字用会调亮，直接当填充会变成"浅蓝底白字"，对比度反而更差；因此拆出 `inkFill`/`failFill` 两个填充令牌，保持深底白字。

### 6.3 真机联调（当日最后一段）

| 环节 | 结果 |
|---|---|
| 签名链 | 真机构建失败根因是缺 Apple WWDR G3 中间证书；导入后签名通过 |
| Team 配置 | 从单 target 提到工程级 `settings.base`——两个测试 bundle 也要签，逐个 target 配一遍会在新增 target 时再漏 |
| 网络通路 | 手机与 Mac 同 Wi-Fi，`Info.plist` 补 `NSLocalNetworkUsageDescription`，默认地址改为 Mac 局域网 IP |
| 服务端日志 | 手机侧 `GET /healthz`、`/api/cases`、`/api/balance`、`/api/runs`、`/api/runs/34`、`/api/runs/34/results`、`POST /api/runs → 201`、`GET /api/runs/46` 全部 200/201，run 46 `status=passed` |
| 真机 UI 测试 | **主动止损**：`xctrunner` 必须在线向 Apple 申请 profile，本机 Apple ID 登录超时（-1001）。UI 链路已由模拟器 6 条用例覆盖，真机改走人工操作 + 服务端日志核对 |

## 7. 代码注释核查（用户关切项一）

按「能读懂、能改、能测」的标准逐文件核过，结论：**生产代码注释完整**，一处遗漏已补齐。

| 范围 | 核查方式 | 结果 |
|---|---|---|
| `test_platform/` 生产代码 | AST 扫描 15 个模块的公共函数 docstring | **78/78 全覆盖**（本轮补上 `ApiError.__init__` 一行说明，之前是 77/78） |
| `test_platform/` 关键分支 | 人工复核 executor/judging/services | 复杂判断均有"为什么"注释（例：为何子进程、为何串行、为何只读宽容） |
| iOS `Sources/` 27 个文件 | 逐文件统计注释行 + 抽样阅读 | 每个类型都有文档注释（`///`）交代设计意图与约束；关键行为、坑点、取舍处均有行内注释 |
| iOS 纯布局段落 | 抽样阅读 | 部分 SwiftUI 布局无注释，属**有意为之**：声明式布局自解释，逐行写"这里加个 HStack"是噪声 |

iOS 注释密度抽样（注释行/总行）：`Models.swift` 95/313、`CaseListModel.swift` 84/316、`APIError.swift` 37/150、`Theme.swift` 36/90、`APIClient.swift` 24/111、`RunDetailView.swift` 20/349、`CaseResultView.swift` 6/122。密度低的都是结构简单的布局文件，其文件头仍写清了页面结构与排序理由。

另外清掉一处**过期注释连带过期文案**：进度页原本留着「单条用例的差异与建议正在接入，当前可在 Web 端查看」，而 T3.3 已实现逐条结果详情，这行会误导用户以为功能缺失，已删除并复跑测试。

## 8. 文档核查（用户关切项二）

| 文档 | 定位 | 状态 |
|---|---|---|
| [PRD-test-platform.md](../PRD-test-platform.md) | Web 平台需求与验收口径（含 §15 移动端接口契约） | 完整（v1.1，15 章） |
| [DEV-PLAN-test-platform.md](../DEV-PLAN-test-platform.md) | Web 平台技术方案与任务拆解 | 完整 |
| [PRD-ios-client.md](../PRD-ios-client.md) | iOS 客户端需求与验收 | 完整（v1.1） |
| [DEV-PLAN-ios-client.md](../DEV-PLAN-ios-client.md) | iOS 任务级实现要点 | 完整 |
| [ui-prototype/index.html](../ui-prototype/index.html) / [ios/index.html](../ui-prototype/ios/index.html) | Web 与 iOS 视觉基准 | 完整，视觉冲突以其为准 |
| `specs/{test-platform,real-agent-mode,api-json}/spec.md` | 三个已完工功能的验收证据 | `status: done` |
| [specs/ios-client/spec.md](../specs/ios-client/spec.md) | iOS 验收证据 + 偏差 | `status: doing`（66 条证据、69 条偏差；两项人工验证未执行，不标 `done`） |
| [notes/test-platform-delivery-summary.md](./test-platform-delivery-summary.md) | Web 平台交付总结与使用手册 | 完整（10 条缺陷、测试证据、遗留事项） |
| 本文 | 当日工作日报 | 完整 |

缺口：**iOS 端没有独立交付总结**。取舍是先不新建——iOS 的范围/取舍/证据已在 `specs/ios-client/spec.md`（66 条证据 + 69 条偏差）与本文 §6 中，再写第三份属文档冗余（违反规则 §0）。若需要对外宣讲材料，再单独提。

## 9. 今日验证证据汇总（最后一次全量）

| 检查 | 命令 | 结果 |
|---|---|---|
| 平台静态检查 | `.venv/bin/python -m ruff check test_platform` | All checks passed |
| 平台测试 | `.venv/bin/python -m pytest test_platform/tests -q --cov=test_platform --cov-fail-under=80` | **116 passed**，覆盖率 **90.67%** |
| 旧套件回归 | `.venv/bin/python -m pytest tests/ deepeval_test/tests -q` | **113 passed, 1 skipped**（Windows 原生加载面登记 N/A） |
| iOS 单测 | `bash ios-client/Scripts/test.sh all` | **61 passed / 2 skipped / 0 failures** |
| iOS UI 测试 | 同上（含 `FlomoTestUITests`） | **6 passed / 0 failures**，`Test Succeeded` |
| 服务端接口 | `.venv/bin/pytest test_platform/tests/test_api_json.py -q` | 23 passed（6 个 JSON 接口契约） |
| 真机链路 | 服务端日志核对 | 读写主路径全通，run 46 `passed` |

注：交付总结中记录的 93 条平台测试是 14:18 时的快照；T2.4/T4.0 新增接口测试后为 116 条，两者不矛盾。

## 10. 未完成与风险（如实清单）

| # | 事项 | 性质 | 处置建议 |
|---|---|---|---|
| 1 | **T1.4 用例详情页未交付** | 真缺口 | 列表行当前不可点进详情。**本轮明确不做**（时间不足，已开工的代码全部回滚，工作区与最后一次提交一致）；后续需新建 `Features/Cases/CaseDetailView.swift` 并对齐原型 P2（含停用态） |
| 2 | **T3.2 环境异常态只做了一半** | 部分缺口 | 进度页已有红色横幅（`progress.error`），但结果页指标带未按 A6 在 `summary.error != nil` 时降级。**本轮明确不做**，原因同上；后续改 `metrics(for:)` 一处即可闭合 |
| 3 | VoiceOver 三条主路径走查 | 必须真人 | 标签已补齐（`accessibilityLabel/Value/Hint` + 多字段行合并），需开 VoiceOver 逐项听 |
| 4 | 可用性测试 3 人 × 3 任务 ≥80% | 必须真人 | 上线前人工项，已保留在 spec |
| 5 | 真机 UI 自动化 | 已止损 | `xctrunner` 需在线申请 profile，本机 Apple ID 登录超时；不建议继续投入 |
| 6 | GitHub 推送 | 阻塞 | 30 个提交仍在本地，SSH/HTTPS 均超时，需确认代理或凭据 |
| 7 | CI 未接入 | 待办 | 建议独立 workflow，仅装 `test_platform/requirements.txt` + 主依赖 |
| 8 | 根目录 `pytest` 收集冲突 | 既有问题 | `tests/` 与 `langchain-implementation/tests/` 的 `flomo` 模块互相遮蔽，需包隔离 |

## 11. 下一步建议（按性价比排序）

1. 排期补 T3.2 与 T1.4（A6 与原型 P2 的验收空白都在这里）——两项都在 spec 内、改动面小，但**本轮因时间不足停手**，不要留在"以为做完了"的状态里。
2. 打通推送，把这 34 个提交落到远端，避免单点丢失。
3. 接 CI：三条命令（ruff、平台套件、旧套件回归）即可，iOS 先只跑单测（UI 用例 46 秒，可按需触发）。
4. 参数级工具比对（当前只比工具名与顺序）：建议接 DeepEval，不在平台内自造 LLM 评分。
