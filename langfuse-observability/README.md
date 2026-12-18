# flomo-langfuse-observability

基于 **Langfuse（v6 SDK + OpenTelemetry）** 的独立可观测性验证工程：覆盖 Trace 创建、Span 管理（含嵌套）、
Event / Score 记录、批量上报、异常链路捕获，并同时用 **Mock OTLP 服务**与**真实 Langfuse Cloud** 验证上报链路。

- 语言 / 运行时：TypeScript 5.7 + Node.js >= 22（实测 Node 22.23）
- 核心依赖：`@langfuse/tracing`、`@langfuse/otel`、`@langfuse/client`（均 6.2.0）+ `@opentelemetry/sdk-node` 0.208.0
- 测试框架：Vitest（12 条用例，全部离线可跑）

> 本目录是独立工程，不依赖也不修改仓库内其他模块。

---

## 目录结构

```text
langfuse-observability/
├── package.json            # 依赖与脚本（dev / start / verify / examples / test）
├── tsconfig.json           # 类型检查（noEmit）
├── tsconfig.build.json     # 构建（输出 dist/）
├── .env.example            # 环境变量模板（复制为 .env 使用）
├── .gitignore              # node_modules / dist / .env 不入库
├── src/
│   ├── config.ts           # 配置加载与启动期校验（缺失即抛 ConfigError）
│   ├── logger.ts           # 结构化 JSON 日志（敏感字段自动脱敏）
│   ├── tracing.ts          # Langfuse v6 封装：runTrace / span / event / score / flush
│   ├── scenarios.ts        # 4 个业务场景：basic / nested / custom / error
│   ├── main.ts             # CLI：demo、verify（带退出码约定）
│   └── index.ts            # 对外导出
├── examples/
│   ├── basic-trace.ts      # 示例 1：基础追踪
│   ├── nested-spans.ts     # 示例 2：嵌套 span
│   └── custom-attributes.ts# 示例 3：自定义属性 + 评分
└── tests/
    ├── config.test.ts      # 配置校验 7 条
    └── tracing.test.ts     # 上报链路 5 条（本地 Mock OTLP）
```

---

## 安装

```bash
cd langfuse-observability
npm install
```

> 依赖已锁定 Langfuse 6.2.0 与 OTel 0.208.0：v6 的 `@langfuse/otel` 要求
> `@opentelemetry/exporter-trace-otlp-http` 在 `>=0.202 <0.300` 区间，
> 与镜像上最新的 0.303.x 不兼容，因此不能直接升到最新 OTel。

---

## 环境变量配置

```bash
cp .env.example .env
# 编辑 .env，填入控制台 Project Settings → API Keys 的密钥
```

| 变量 | 必填 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `LANGFUSE_PUBLIC_KEY` | 是 | — | `pk-lf-...`，缺失且未关闭上报时启动直接失败 |
| `LANGFUSE_SECRET_KEY` | 是 | — | `sk-lf-...`，同上 |
| `LANGFUSE_HOST` | 否 | `https://cloud.langfuse.com` | **EU 区**用该值；**US 区**用 `https://us.cloud.langfuse.com`；自建填实例地址 |
| `LANGFUSE_ENABLED` | 否 | `true` | `false` 时降级为 no-op，允许无密钥离线演示 |
| `LANGFUSE_FLUSH_AT` | 否 | `10` | 队列到达该条数立即导出 |
| `LANGFUSE_FLUSH_INTERVAL` | 否 | `2000` | 定时导出间隔（毫秒，内部换算为秒传给 SDK） |
| `LANGFUSE_REQUEST_TIMEOUT` | 否 | `10000` | 连通性校验超时（毫秒） |
| `LANGFUSE_ENVIRONMENT` | 否 | `local` | 控制台按环境过滤 |
| `LANGFUSE_RELEASE` | 否 | `flomo-langfuse-observability@1.0.0` | 版本标记 |
| `LOG_LEVEL` | 否 | `info` | `debug / info / warn / error` |

启动期校验规则：

1. 启用上报但缺 `PUBLIC_KEY`/`SECRET_KEY` → 抛 `ConfigError`，列出缺失项、修复步骤与降级方式，退出码 2；
2. `LANGFUSE_HOST` 非 http/https 或非法 URL → 明确报错；
3. 数值配置非法（如 `FLUSH_AT=0`）→ 指明变量名与合法范围；
4. 密钥只从环境变量/`.env` 读取，日志统一脱敏（如 `pk-lf-a…1dd0`）。

---

## 运行命令

| 命令 | 作用 | 退出码 |
| :--- | :--- | :--- |
| `npm run dev` | 开发模式跑 4 个场景（tsx，无需构建） | 0 成功 / 1 运行错误 / 2 配置错误 |
| `npm start` | 构建产物运行（需先 `npm run build`） | 同上 |
| `npm run verify` | 配置校验 + 真实连通性校验（`GET /api/public/projects`） | 0 可用 / 1 不可用 / 2 配置缺失 |
| `npm run example:basic` | 示例：基础追踪 | 同上 |
| `npm run example:nested` | 示例：嵌套 span | 同上 |
| `npm run example:custom` | 示例：自定义属性 + 评分 | 同上 |
| `npm test` | 12 条离线用例（配置 + Mock OTLP 上报） | 0 全通过 |
| `npm run typecheck` | 严格类型检查 | 0 无错误 |
| `npm run build` | 编译到 `dist/` | 0 成功 |

常用组合：

```bash
npm run verify                                  # 先确认密钥与区域
npm run dev                                     # 跑完整场景，输出 4 条 trace URL
npx tsx src/main.ts demo --scenario=nested      # 只跑某个场景
```

---

## 追踪模型（v6 / OTel）

| 概念 | 本工程落点 | 说明 |
| :--- | :--- | :--- |
| Trace | `write_note` / `search_note` / `read_note` / `delete_note` | 根 span 带 `langfuse.internal.is_app_root=true`，同 traceId 下聚合 |
| Span | `submit_webhook`、`parse_keyword`、`scan_store`、`load_from_store`、`check_permission` | 父 span 回调内再开 span，OTel active context 自动形成父子层级 |
| Event | `validate_input`、`keyword_normalized`、`cache_miss`、`record_access`、`error` | 以 `langfuse.observation.type=event` 上报，自动结束 |
| Score | `response_quality` | `POST /api/public/scores`，携带 traceId 与 environment |
| 自定义属性 | `userId` / `sessionId` / `tags` / `metadata` | 由 `propagateAttributes` 注入到该 trace 的所有 span |

上报链路：`@langfuse/tracing` 产生 OTel span → `LangfuseSpanProcessor` 批量 gzip 压缩 →
`POST {host}/api/public/otel/v1/traces`（Basic Auth）。
CLI 与示例结束前显式 `forceFlush()`，并在 `finally` 中 `shutdown()`，避免进程退出丢批次。

---

## 详细测试步骤（可直接复制执行）

> 前置：Node.js >= 22；如需云端验证，先在 `.env` 填好 US/EU 对应区域的密钥。

### 步骤 1：安装依赖

```bash
cd langfuse-observability
npm install
```

预期：`added N packages`，无 `ERESOLVE` 报错（依赖版本已在 package.json 锁定）。

### 步骤 2：类型检查（最快发现 API 变更）

```bash
npm run typecheck
```

预期：退出码 0，无输出。

### 步骤 3：离线单测（不触网，验证配置校验 + 上报协议）

```bash
npm test
```

预期：`Test Files 2 passed`、`Tests 12 passed`。失败时先看 `AssertionError` 的 expected/received。

### 步骤 4：构建与离线运行

```bash
npm run build
LANGFUSE_ENABLED=false npm start
```

预期：`dist/` 生成 js/d.ts/map；离线模式输出 4 条 traceId，`start_exit=0`，且**不会**发起任何网络请求。

### 步骤 5：真实连通性校验

```bash
npm run verify
```

预期：输出 `"ok":true,"status":200,"message":"连接成功，密钥有效"`，退出码 0。

常见失败：401 → 检查区域（项目在 US 区时必须用 `https://us.cloud.langfuse.com`）；超时 → 检查网络/自建地址。

### 步骤 6：跑完整场景并核对控制台

```bash
npm run dev
```

预期：输出 4 个 `results[]` 元素（basic/nested/custom/error），每条带 `traceId` 与 `traceUrl`；error 场景的 summary 为 `{"expectedFailure":true}`。

打开任一 `traceUrl` 应看到：

- nested：`search_note → parse_keyword → scan_store` 三级树，含 `cache_miss` 事件；
- custom：trace 上有 userId/sessionId/tags，`response_quality` 评分；
- error：`check_permission` 为 ERROR，error 事件带"权限不足"。

### 步骤 7：用 Public API 复核上报结果（可选）

把 `<traceId>` 换成步骤 6 输出中的值，并先把 `.env` 导出到当前 shell（`dotenv` 不会注入 `node -e`）：

```bash
set -a; source .env; set +a
node -e '
const auth="Basic "+Buffer.from(process.env.LANGFUSE_PUBLIC_KEY+":"+process.env.LANGFUSE_SECRET_KEY).toString("base64");
fetch(`${process.env.LANGFUSE_HOST}/api/public/v2/observations?fields=core,basic&limit=50&traceId=<traceId>`,{headers:{authorization:auth}})
  .then(r=>r.json()).then(b=>console.log((b.data??[]).map(o=>`${o.type}:${o.name}`)));
'
```

预期：打印该 trace 下的观测列表（如 `SPAN:search_note | SPAN:parse_keyword | SPAN:scan_store | EVENT:cache_miss`）。

### 步骤 8：负向验证（可选，验证错误提示）

> 说明：`.env` 会被自动加载，所以"删环境变量"无法模拟缺密钥；缺密钥分支由单测覆盖，
> 这里用"非法地址"和"假密钥"验证另外两条错误路径。

```bash
# 8.1 非法地址 → 应打印 URL 非法提示并以 2 退出
LANGFUSE_HOST=not-a-url npm run verify; echo "exit=$?"

# 8.2 假密钥 → 应 401 并以 1 退出（同名环境变量优先于 .env）
LANGFUSE_PUBLIC_KEY=pk-lf-dummy LANGFUSE_SECRET_KEY=sk-lf-dummy npm run verify; echo "exit=$?"
```

预期：8.1 打印 `LANGFUSE_HOST=not-a-url 不是合法 URL`、`exit=2`；8.2 打印"密钥无效或无权访问该项目（HTTP 401）"、`exit=1`。

---

## 功能验证方法

### 第 1 层：离线单测（不触网）

```bash
npm test
```

预期：`Tests 12 passed`。覆盖：

- 配置缺失 / 非法地址 / 非法数值 / 日志级别 / 密钥脱敏（7 条）；
- Mock OTLP 接收上报，断言 span / event / score 全部到达，Basic Auth 与 gzip 正常；
- 嵌套 span 的 `parentSpanId` 串联（`search_note → parse_keyword → scan_store → cache_miss`）；
- 自定义属性（`user.id`、`session.id`、tags、metadata）完整；
- 异常链路：`check_permission` span `level=ERROR` + `statusMessage`，error 事件同为 ERROR；
- `LANGFUSE_ENABLED=false` 时零上报。

### 第 2 层：Mock OTLP 端到端

测试内本地 HTTP 服务实现：

- `POST /api/public/otel/v1/traces`：接收 gzip JSON，解析 `resourceSpans[].scopeSpans[].spans[]`；
- `POST /api/public/scores`：接收评分数组；
- `GET /api/public/projects`：供 `verifyConnection` 使用。

断言无 HTTP 错误、span 数量与层级完全符合预期，即"无连接异常、无数据丢失"。

### 第 3 层：真实 Langfuse Cloud（已执行）

```bash
npm run verify   # 200 → 密钥有效
npm run dev      # 输出 4 条 trace URL
```

随后用 Public API 复核（`GET /api/public/v2/observations?traceId=...`）与控制台人工核对：

| 场景 | traceId（2026-12-18 实跑） | 服务端观测结果 |
| :--- | :--- | :--- |
| basic | `2b4c9dc34e9e513bec1b5313813f6a47` | `write_note` → `submit_webhook` + `validate_input` |
| nested | `7eef52a84c158d98727ae08133a44a1b` | `search_note` → `parse_keyword` → `scan_store`，含 `keyword_normalized`、`cache_miss` |
| custom | `9ea91b6754e023d0d795023b54f97baf` | `read_note`（user.id=user-42、session.id 已写入），`response_quality=1` 评分已入库（environment=local） |
| error | `37b7620c906944b2af657211b6a6dd13` | `delete_note` → `check_permission`(**ERROR**) + error 事件(**ERROR**，statusMessage 含"权限不足") |

控制台链接（同一工作区登录后可访问）：

- 项目：https://us.cloud.langfuse.com/project/cmxsq71i805eoad0ddqqvfnlv
- 示例 trace：https://us.cloud.langfuse.com/project/cmxsq71i805eoad0ddqqvfnlv/traces/7eef52a84c158d98727ae08133a44a1b

### 本次实际验证结果（2026-12-18，本机）

| 项目 | 结果 |
| :--- | :--- |
| `npm run typecheck` | 0 错误 |
| `npm test` | **12 passed**（2 个文件） |
| `npm run build` | 成功生成 `dist/` |
| 缺密钥执行 `verify` | 打印缺失项与修复步骤，退出码 **2** |
| 假密钥执行 `verify`（真实 Cloud） | HTTP **401** → "密钥无效或无权访问该项目"，退出码 **1** |
| 真实密钥执行 `verify` | HTTP **200**，"连接成功，密钥有效"，退出码 0 |
| 真实密钥执行 `npm run dev` | 4 个场景全部上报，退出码 0，输出 4 条 trace URL |
| Public API 复核 | 4 条 trace 的 span/event 树、ERROR 状态、score 均可见 |

---

## 常见问题排查

| 现象 | 原因 | 处理 |
| :--- | :--- | :--- |
| 启动报 `Langfuse 配置不完整`（退出码 2） | 缺 `LANGFUSE_PUBLIC_KEY`/`SECRET_KEY` | `cp .env.example .env` 填密钥；或 `LANGFUSE_ENABLED=false` 离线跑 |
| `verify` 返回 401（密钥确认无误） | **区域填错**（项目在 US 区却用了 EU 地址） | `LANGFUSE_HOST=https://us.cloud.langfuse.com` |
| `verify` 返回 401（区域正确） | 密钥错误 / 项目已删 | 控制台重新生成 API Keys |
| `verify` 报 `无法连接 Langfuse` | 网络不通 / 自建地址错误 | `curl -I $LANGFUSE_HOST/api/public/projects` 验证；自建确认端口与协议 |
| 控制台看不到 trace | 进程退出前未 flush | 调用 `shutdown()`/`flush()`；调低 `LANGFUSE_FLUSH_INTERVAL` 便于调试 |
| 只看到 trace 没有 span | span 未结束或未被导出 | 用 `trace.span()` 包裹逻辑；检查 `shouldExportSpan` 是否被自定义过滤 |
| 嵌套结构变成平级 | 在父 span 回调外创建子 span | 子 span 必须写在父 `span()` 的回调内（依赖 active context） |
| 评分未关联 trace | 直接调用 REST 未传 traceId | 使用 `trace.score()`，内部自动带 traceId |
| 日志里看不到上报错误 | `LOG_LEVEL=info` 过滤了 debug | 临时设 `LOG_LEVEL=debug` |
| 旧 SDK 上报观测返回 410/只成功 score | Langfuse v4 已下线旧 ingestion 观测写入（2026-11-16） | 使用本工程的 v6 + OTel 方案，不要退回 `langfuse@3.x` |

---

## 已知限制

1. **依赖版本被锁**：OTel 0.208 是为兼容 `@langfuse/otel` peer 区间所选，升级需同步验证。
2. **示例数据为内存 mock**：不含真实 flomo 网络调用，延迟数字不代表线上。
3. **评分关联的 API 复核有限**：`/api/public/v3/scores` 列表不返回 `traceId`，关联性由 Mock 测试断言请求体、控制台 UI 人工确认。
4. **v2 observations 分页不稳定**：翻页会重复返回同一页数据，建议按 `traceId` 精确查询或使用控制台。
5. **未接入 CI**：本目录独立于仓库既有流水线，如需纳管需单独加 job。
6. **`.env` 含真实密钥**：已在 `.gitignore` 中排除，禁止提交；密钥泄露需在控制台轮换。
