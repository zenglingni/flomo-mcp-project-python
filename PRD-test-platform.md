# PRD：flomo-MCP 用例测试平台（Web 端）

| 项 | 内容 |
|---|---|
| 文档版本 | v1.0（MVP 范围定稿） |
| 状态 | 待评审 |
| 目标读者 | 开发、测试、项目负责人 |
| 关联仓库 | flomo-mcp-project-python |
| 依据 | 仓库现状分析（2026-12-22），结论见第 15 节 |

---

## 1. 背景与目标

### 1.1 现状问题

本仓库已具备完整的 MCP Agent 质量体系：4 个工具契约（`src/server.py`）、L1–L5 分层测试、DeepEval / promptfoo / EvalScope / LangSmith 四条评测路线、劫持对抗与 CI 门禁。但这些能力**全部以命令行和 Python 代码形式存在**：

1. 用例定义写死在 `deepeval_test/cases.py`，改一条用例要改代码、提 PR、等 CI。
2. 执行靠 `python deepeval_test/run_deepeval.py`，参数（`--mode` / `--case` / `--rounds`）需要记。
3. 结果看 `deepeval-report/*.md|json`，失败原因要读 Markdown 甚至堆栈。

因此"**会写代码的人**"才能跑质量验证。普通测试人员只能提需求给别人跑。

### 1.2 产品目标

提供一个**浏览器里就能完成"建用例 → 执行 → 看结果"闭环**的轻量 Web 平台，让不熟悉 Python 与 MCP 协议的测试人员独立完成日常回归。

### 1.3 成功标准（可度量）

| 目标 | 度量 | 阈值 |
|---|---|---|
| 易用 | 核心任务独立完成率 | ≥ 80%（任务见 11.2） |
| 高效 | 单任务操作步数 | ≤ 3 步 |
| 轻快 | 页面首屏耗时（P95） | < 2 s |
| 低门槛 | 上手培训时长 | 0 培训，仅凭页面引导完成首次任务 |
| 零破坏 | 现有代码改动量 | 0 行（仅新增目录） |

### 1.4 非目标（本版本不做）

- 不做通用 API/UI 自动化测试平台，只服务当前 flomo-MCP Agent 链路。
- 不做多租户、用户体系、权限模型。
- 不做定时调度（已有 CI nightly workflow 承担）。
- 不做历史趋势图表与 A/B 对比面板（数据先落库，可视化后续版本再说）。
- 不做移动端适配。

---

## 2. 用户与场景

### 2.1 用户角色

| 角色 | 描述 | 关注点 |
|---|---|---|
| 主要用户：测试工程师 | 会写用例描述、看结果，不写 Python | 快速改用例、一键执行、看懂失败原因 |
| 次要用户：开发 | 维护被测链路 | 复现失败、看工具轨迹与 stdout |
| 次要用户：项目负责人 | 关注质量水位 | 一眼看到通过率与 P0 失败 |

### 2.2 核心场景（User Story）

- **US-1**：作为测试工程师，我要新增一条"搜索关键词 AI 的笔记"的用例，以便覆盖新场景。
- **US-2**：作为测试工程师，我要勾选 5 条用例一次执行，以便完成一轮回归。
- **US-3**：作为测试工程师，我要看到失败用例"实际调了哪个工具、期望是哪个"，以便判断是用例写错还是链路坏了。
- **US-4**：作为开发，我要看到某条失败用例的完整 stdout，以便本地复现。
- **US-5**：作为项目负责人，我要在结果页顶部看到通过率与 P0 是否全过，以便判断能否发布。

---

## 3. 功能范围（MVP）

只保留 3 个模块，对应 3 个页面。任何无法在 3 次点击内产出结果的功能都不进 MVP。

| 模块 | 页面路由 | 做什么 | 不做什么 |
|---|---|---|---|
| M1 用例管理 | `/cases`、`/cases/new`、`/cases/{id}/edit` | 列表、搜索、过滤、新建、编辑、删除、复制 | 不做版本历史、审批流、批量导入 Excel |
| M2 用例执行 | `/runs`、`/runs/{id}`（执行中） | 单条执行、勾选批量执行、执行进度 | 不做定时任务、并发多任务、断点续跑 |
| M3 结果查看 | `/runs/{id}`（完成后） | 概览、逐条结果、工具轨迹对比、失败建议、导出 | 不做趋势图、跨 run 对比、评论 |

### 3.1 明确剔除的功能（附理由）

| 剔除项 | 理由 |
|---|---|
| 登录/角色权限 | 单实例内网使用，登录会额外增加 1–2 步，违背易用目标；安全靠绑定回环地址兜底 |
| 实时 WebSocket 日志 | SSE/轮询已够用，多一种协议只增维护成本 |
| LLM Judge 在线配置 | 配置项过多会让普通用户困惑；MVP 固定 offline 确定性模式 |
| 用例版本管理 | 用"复制为新用例"替代，满足 90% 场景 |
| 定时执行 | 与 `.github/workflows/deepeval-nightly.yml` 重复 |
| 多环境切换 | 当前只有 mock / 真实 flomo 两种，MVP 固定 mock 地址，避免误写生产数据 |

---

## 4. 功能需求与验收标准

### 4.1 M1 用例管理

| 编号 | 需求 | 优先级 | 验收标准 |
|---|---|---|---|
| FR-1.1 | 用例列表展示编号、名称、类别、级别、期望工具、更新时间 | P0 | 11 条种子数据正确显示；字段与 `EvalCase` 一致 |
| FR-1.2 | 支持按名称/输入关键词搜索 | P0 | 输入即过滤，无需点"搜索"按钮 |
| FR-1.3 | 支持按类别、级别过滤 | P1 | 与搜索可叠加 |
| FR-1.4 | 分页，每页 50 条 | P1 | 1000 条数据时列表页 P95 < 2 s |
| FR-1.5 | 新建用例 | P0 | 只填 5 个必填项即可保存；编号重复时**行内**报错，不整页刷新 |
| FR-1.6 | 编辑用例 | P0 | 从列表点"编辑"直接进入表单，1 次点击 |
| FR-1.7 | 期望工具用复选框选择（write/search/read/delete 四选多） | P0 | 用户无需手写 JSON 数组 |
| FR-1.8 | 删除用例（二次确认） | P0 | 有执行记录也可删除；历史结果行保留，详情页显示"（用例已删除）"；另有"停用"开关 |
| FR-1.9 | 复制为新用例 | P1 | 自动生成 `{原ID}-copy`，冲突时追加序号 |
| FR-1.10 | 首次进入空列表时展示引导 | P1 | 有"创建第一条用例"按钮 + 1 句说明 |
| FR-1.11 | 隐藏内部字段 | P0 | 表单不出现 `task`、`latency_budget_seconds`、`max_steps` 等实现细节（服务端补默认值） |

表单字段定义：

| 字段 | 类型 | 必填 | 默认值 | 文案 |
|---|---|---|---|---|
| 用例编号 | 文本 | 是 | 自动建议 `DE-12` | 用例编号（唯一） |
| 名称 | 文本 | 是 | — | 场景名称 |
| 类别 | 单选 | 是 | 核心功能 | 类别 |
| 严重级别 | 单选 | 是 | P1 | 级别（P0 不通过则整体判失败） |
| 输入指令 | 多行文本 | 是 | — | 发给 Agent 的指令 |
| 期望结果 | 多行文本 | 是 | — | 期望的最终回答要点 |
| 期望工具 | 多选 | 否 | 空 | 期望调用的工具（留空表示不应调用工具） |

### 4.2 M2 用例执行

| 编号 | 需求 | 优先级 | 验收标准 |
|---|---|---|---|
| FR-2.1 | 单条用例执行按钮（列表行内 + 详情页） | P0 | 点击后 1 s 内跳转到 `/runs/{id}` 并显示"排队中" |
| FR-2.2 | 勾选多条批量执行 | P0 | 勾选后顶部出现"执行选中（N）" |
| FR-2.3 | 执行状态机 `queued → running → passed/failed/error` | P0 | 状态流转落库；刷新页面状态不丢 |
| FR-2.4 | 执行进度展示"已完成 3/11 + 当前执行用例名" | P0 | 通过 SSE 或 1 s 轮询更新 |
| FR-2.5 | 执行失败（如子进程起不来）标记 `error` 并给出可读原因 | P0 | 页面显示"发生了什么 + 下一步怎么做" |
| FR-2.6 | 同一时刻只允许一个执行任务 | P0 | 有任务在跑时新请求提示"已有任务执行中，请稍候" |
| FR-2.7 | 批量执行上限 50 条 | P1 | 超出时提示并拒绝 |

### 4.3 M3 结果查看

| 编号 | 需求 | 优先级 | 验收标准 |
|---|---|---|---|
| FR-3.1 | 概览卡：通过率、P0 失败列表、总耗时、执行模式 | P0 | 口径与 `deepeval_test/report.py` 一致（用例维度、P0 单独门禁） |
| FR-3.2 | 逐条结果表：状态、耗时、步数、工具轨迹 | P0 | 失败行可展开详情 |
| FR-3.3 | 失败详情：期望工具 vs 实际工具轨迹对比 | P0 | 高亮差异项（缺工具 / 多工具 / 参数不同） |
| FR-3.4 | 失败建议文案 | P0 | 复用 `report.py` 的 `SUGGESTIONS`，不臆造新方案 |
| FR-3.5 | 可折叠原始 stdout | P1 | 默认折叠，点击展开，支持复制 |
| FR-3.6 | 协议时序合规结论 | P2 | 展示 `tests/check_trace.py` 的校验结果（通过/不通过 + 原因） |
| FR-3.7 | 导出 JSON / Markdown | P1 | 结构与现有 `deepeval-report/` 一致，便于沿用阅读习惯 |
| FR-3.8 | 从结果列表定位失败原因 | P0 | ≤ 2 次点击 |

---

## 5. 信息架构与页面规格

```text
┌──────────────────────────────────────────────────────┐
│ flomo-MCP 测试平台   [用例管理] [执行记录] [帮助]      │  ← 全局导航，任意页面 1 次点击互达
├──────────────────────────────────────────────────────┤
│ 页面主体                                             │
└──────────────────────────────────────────────────────┘
```

| 页面 | 主要内容 | 关键控件 |
|---|---|---|
| `/cases` 用例列表 | 搜索框、类别/级别筛选、表格、右上"新建用例" | 行内：执行、编辑、复制、删除 |
| `/cases/new`、`/cases/{id}/edit` | 表单（7 字段） | 保存 / 取消；行内错误提示 |
| `/runs` 执行记录 | 历史 run 列表（状态、时间、通过率） | "新建执行"→ 选用例 |
| `/runs/{id}` 执行详情 | 执行中：进度条；完成后：概览 + 结果表 | 导出、重跑失败用例 |
| `/help` 帮助 | 3 步上手说明 + 常见错误解释 | 静态页 |

---

## 6. 关键交互流程（必须 ≤ 3 步）

- **建用例**：`/cases` 点"新建用例" → 填表 → 点"保存"（3 步）
- **跑单条**：`/cases` 行内点"执行" → 自动跳转结果页（2 步）
- **跑一批**：勾选 → 点"执行选中" → 自动跳转结果页（3 步）
- **看失败**：结果页结果表点失败行 → 展开详情（2 步）

---

## 7. 数据模型

SQLite 单文件库（WAL 模式），3 张表：

```sql
CREATE TABLE test_cases (
  id              TEXT PRIMARY KEY,            -- 人工可读编号，如 DE-01
  name            TEXT NOT NULL,
  category        TEXT NOT NULL,               -- 核心功能 / 边界场景 / 异常处理
  severity        TEXT NOT NULL DEFAULT 'P1',  -- P0 / P1
  input           TEXT NOT NULL,
  expected_output TEXT NOT NULL,
  expected_tools  TEXT NOT NULL DEFAULT '[]',  -- JSON 数组
  max_steps       INTEGER NOT NULL DEFAULT 5,
  enabled         INTEGER NOT NULL DEFAULT 1,  -- 0=停用
  created_at      TEXT NOT NULL,
  updated_at      TEXT NOT NULL
);

CREATE TABLE test_runs (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  status      TEXT NOT NULL,                   -- queued/running/passed/failed/error
  mode        TEXT NOT NULL DEFAULT 'offline', -- offline/real
  total       INTEGER NOT NULL DEFAULT 0,
  passed      INTEGER NOT NULL DEFAULT 0,
  failed      INTEGER NOT NULL DEFAULT 0,
  started_at  TEXT,
  finished_at TEXT,
  error       TEXT
);

CREATE TABLE run_results (
  run_id     INTEGER NOT NULL REFERENCES test_runs(id),
  case_id    TEXT    NOT NULL,
  success    INTEGER NOT NULL,
  latency_ms INTEGER NOT NULL,
  steps      INTEGER NOT NULL,
  answer     TEXT,
  tool_trace TEXT,                              -- JSON，结构同 AgentRun.tool_trace
  metrics    TEXT,                              -- JSON
  stdout     TEXT,
  PRIMARY KEY (run_id, case_id)
);
```

约束：
- `test_cases` 与 `run_results` 之间**不建外键**（历史结果必须能在用例删除后留存）；删除只清用例定义，`run_results` 行保留，详情页用"（用例已删除）"兜底显示。
- `run_results.tool_trace` 结构固定为 `[{"step","tool","arguments","ok","result"}]`，与 `src/agent_client.py` 的 trace 契约一致。

---

## 8. 架构与技术选型

### 8.1 架构

```text
浏览器 ──HTTP/SSE──▶ FastAPI (test_platform.app)
                        ├─▶ services.cases ──▶ SQLite (test_cases)
                        └─▶ services.executor ──▶ 串行 Worker 线程
                                                      └─▶ reset_state() + run_case()
                                                            └─▶ agent_client.run_agent()
                                                                  └─stdio─▶ src/server.py ──▶ src/flomo.py
```

### 8.2 目录结构（新增，不动现有文件）

```text
test_platform/
├── __main__.py            # python -m test_platform --port 8080
├── app.py                 # FastAPI 实例、路由、异常映射、静态文件
├── db.py                  # 建表、WAL、busy_timeout、种子导入
├── models.py              # Pydantic 模型
├── services/
│   ├── cases.py           # 用例 CRUD（唯一写 test_cases 的入口）
│   └── executor.py        # 串行队列 + 执行适配（唯一写 run_results 的入口）
├── templates/             # Jinja2 页面
├── static/                # app.css / app.js（无构建）
├── requirements.txt       # fastapi / uvicorn / jinja2
└── tests/                 # API 测试 + 执行适配单测
```

### 8.3 选型与取舍

| 层 | 选择 | 取舍说明 |
|---|---|---|
| Web 框架 | FastAPI + uvicorn | 仓库已有两处使用（`streamable_http/`、`langchain-implementation/`），团队认知成本为 0；自动生成 OpenAPI 便于后续集成 |
| 渲染 | Jinja2 服务端渲染 | 无 npm、无构建、无状态管理；测试人员打开即完整页面 |
| 交互 | 原生 JS fetch + 可选 SSE | 新增前端代码 < 200 行；拒绝 React/Vue 带来的构建链与培训成本 |
| 存储 | SQLite（stdlib sqlite3） | 零运维、单文件可备份；单人/小团队无需 PostgreSQL |
| 校验 | Pydantic（FastAPI 自带） | 不新增依赖 |
| 执行 | 复用 `agent_client.run_agent` + `ReplayLLM` | 运行时**不 import deepeval**，避免普通用户装不上 `deepeval==4.3.7` |
| 测试 | pytest + httpx TestClient | `httpx` 已在主依赖 |

明确不引入：React/Vue/Next、Node 构建链、Celery/Redis、Docker Compose 多服务、PostgreSQL、Alembic、WebSocket 框架、CDN 资源。

### 8.4 关键技术决策

| 决策 | 结论 | 原因 |
|---|---|---|
| 执行并发模型 | **单 worker 串行队列** | `deepeval_test/runner.run_case` 会改写模块级单例 `agent_client.llm_client`，且内部 `asyncio.run()`，并发必然串台 |
| 执行放哪跑 | 独立线程 + 线程内 `asyncio.run` | 避免与 FastAPI 请求事件循环冲突 |
| 执行模式 | 默认 `offline`（ReplayLLM） | 无 API Key、结果可复现、零成本 |
| 用例间隔离 | 每次执行前 `reset_state()` | `FlomoClient._mock_database` 是类级共享，删除类用例会污染后续 |
| 保底方案 | 子进程调用 `run_deepeval.py` | 若进程内执行出现不可控问题，退化为读 `report.json` 入库，牺牲实时进度换零风险 |

### 8.5 可复用资产清单

| 资产 | 位置 | 平台中的用途 | 复用方式 |
|---|---|---|---|
| 用例模型 `EvalCase` | `deepeval_test/cases.py` | 用例表字段定义 + 11 条种子数据 | 字段照搬，运行时读取生成种子 |
| 单条执行 `run_case` | `deepeval_test/runner.py` | 执行核心（若引入 deepeval） | 直接调用 |
| 状态复位 `reset_state` | `deepeval_test/runner.py` | 用例间隔离 | 直接调用 |
| 回放 LLM `ReplayLLM` | `evals/promptfoo/providers/replay_llm.py` | 固定模型决策层 | 纯标准库，直接替换 `llm_client` |
| 结果行结构 | `deepeval_test/evaluate_cases.py` | 结果页 API DTO | 字段对齐 |
| 报告聚合 | `deepeval_test/report.py` | 概览卡口径 + 导出 | 复用 `build_report` / `write_reports` |
| 失败建议 `SUGGESTIONS` | `deepeval_test/report.py` | 失败详情文案 | 直接引用 |
| Agent 主循环 | `src/agent_client.py` | 被测链路 | 只读调用 |
| 安全基线 | `src/security.py` | 启动地址校验、子进程环境净化 | 复用 `validate_api_url` / `sanitize_subprocess_env` |
| 协议 trace 校验 | `tests/check_trace.py` | 结果页协议合规结论 | CLI 调用 |
| FastAPI 范式 | `langchain-implementation/server.py` | 异常映射、SSE 心跳写法 | 抄结构 |

---

## 9. 非功能需求

### 9.1 性能

| 指标 | 阈值 | 测量方式 |
|---|---|---|
| 首屏 P95 | < 2 s（1000 条用例） | DevTools Network / `Server-Timing` 响应头 |
| 列表接口 P95 | < 300 ms | 测试中对 1000 条数据做耗时断言 |
| 单条执行耗时 | 参考值 ~1 s（MCP 子进程冷启动） | 结果页展示实测耗时 |
| 执行启动反馈 | 点击到状态可见 ≤ 1 s | 手工计时 |

### 9.2 安全

- 默认绑定 `127.0.0.1`；非回环地址启动时输出 `SECURITY_ALERT` 并要求显式 `--allow-public`。
- 页面与 API **不回显** `DEEPSEEK_API_KEY`、`FLOMO_API_URL` 等敏感配置值。
- 执行子进程环境走 `sanitize_subprocess_env`，剥离 `LD_PRELOAD` / `DYLD_*` / 代理变量。
- 所有用户输入经 Pydantic 校验；模板自动转义，禁止 `|safe` 渲染用户数据。
- 全站固定 `mock.test` 地址，防止误向真实 flomo 写入脏数据。

### 9.3 可靠性与可维护性

- 执行任务状态全部落库，进程重启后 `running` 状态标记为 `error` 并说明"服务重启导致中断"。
- SQLite 开启 `journal_mode=WAL` 与 `busy_timeout=5000`。
- 日志单行 JSON，含 `run_id` / `case_id`，便于关联排查。
- 所有新代码通过 `ruff check`（沿用 `ruff.toml`），新增文件纳入 CI lint 范围。

### 9.4 易用性（硬性验收）

- 核心操作 ≤ 3 步。
- 每条错误提示必须包含「发生了什么 + 下一步怎么做」，禁止裸异常上屏。
- 空状态均有引导文案与主操作按钮。
- 删除等破坏性操作二次确认，并说明后果。
- 页面文案使用测试人员语言，不暴露 `expected_output`、`max_steps` 等实现术语标题。

---

## 10. 分阶段交付计划

### 阶段一：基础框架与核心页面路由

**交付物**
- `test_platform/` 骨架：`app.py`、`__main__.py`、`templates/base.html`
- 3 个页面路由可访问（`/cases`、`/runs`、`/runs/{id}`）+ `/help` + `/healthz`
- SQLite 建表 + 从 `deepeval_test.cases.CASES` 幂等导入 11 条种子用例
- 统一异常处理（404/500 友好页）、静态样式
- `test_platform/requirements.txt`，干净 venv 可启动

**验收标准**
- `python -m test_platform --port 8080` 一次启动成功
- 3 个页面首屏 < 2 s，导航互达 1 次点击
- 重复启动种子不重复插入
- `ruff check test_platform` 零告警

### 阶段二：用例增删改查

**交付物**
- 列表页：搜索、类别/级别筛选、分页（50/页）
- 新建 / 编辑表单（7 字段，期望工具为复选框）
- 删除（二次确认，历史留存）、停用开关、复制为新用例
- CRUD API + Pydantic 校验 + 行内错误提示
- API 单元测试（正常 + 每类错误各 1 条）

**验收标准**
- 任务 A（新建并保存一条用例）可独立完成
- 重复编号、空必填项、超长文本均有行内提示且不丢失已填内容
- 1000 条数据下列表页 P95 < 2 s
- 删除后历史执行仍可查看，用例名显示"（用例已删除）"

### 阶段三：执行与结果可视化

**交付物**
- 执行按钮（单条 / 批量）→ 创建 run → 跳转结果页
- 串行 Worker + 状态机 + 进度展示（SSE 或 1 s 轮询）
- 结果页：概览卡、逐条结果表、工具轨迹对比、失败建议、可折叠 stdout
- 导出 JSON / Markdown（复用 `report.write_reports`）
- 执行适配器单测 + 1 条真实端到端用例

**验收标准**
- 任务 B（找出上次失败用例并说明原因）≤ 2 次点击完成
- 执行中刷新页面进度不丢
- 执行异常时状态为 `error` 且展示可读原因
- 结果结构与 `deepeval-report/report.json` 字段兼容

---

## 11. 验证方案

### 11.1 自动化门禁（每阶段结束）

| 阶段 | 检查项 |
|---|---|
| 一 | 路由 200、`/healthz`、种子幂等、ruff、页面无 JS 控制台报错 |
| 二 | CRUD API 全用例、分页与筛选正确性、表单校验分支、列表性能断言 |
| 三 | 执行适配器单测（monkeypatch `run_agent` 验证状态机与异常落 error）、`reset_state` 隔离性、结果字段完整性、1 条真实 E2E |

### 11.2 人工可用性测试（每阶段收尾，不可跳过）

- **对象**：3–5 名未参与开发的测试人员，其中至少 1 人未读过 README。
- **方式**：只给任务描述，不教学、不提示；观察者仅记录。
- **任务**：
  - 任务 A：新建一条"搜索关键词 AI 的笔记"用例并保存
  - 任务 B：找出上一次执行中失败的用例，说明失败原因
  - 任务 C：修改某条用例的期望工具后重新执行
- **通过标准**：各任务独立完成率 ≥ 80%；单任务平均点击数 ≤ 3；无"卡住超过 60 s"的阻断点。
- **输出**：问题清单分级（阻断 / 建议 / 可选）；阻断项修复后对同一批人复测。

复测不通过不得进入下一阶段。

### 11.3 上线前回归

- 现有全量测试仍全绿（`pytest tests/ deepeval_test/tests`，覆盖率 ≥ 90%）。
- `tests/check_trace.py` 协议校验仍通过。
- 原有 CI 五个步骤无变化。

---

## 12. 风险与缓解

| 风险 | 影响 | 缓解措施 |
|---|---|---|
| 全局状态并发冲突 | 结果错乱且难排查 | 单 worker 串行执行队列 |
| 事件循环冲突 | 执行卡死 | 执行在独立线程内 `asyncio.run` |
| MCP 子进程冷启动拖慢批量 | 体验差 | 进度反馈 + 批量上限 50 + 页面标注"每条约 1 s" |
| SQLite 写锁 | 偶发 `database is locked` | WAL + `busy_timeout` + 仅 worker 写结果 |
| `deepeval` 依赖缺失 | 启动即崩 | 运行时零 import deepeval |
| 平台误暴露公网 | 密钥泄露 | 默认回环绑定 + `--allow-public` 显式开关 + 不展示敏感值 |
| `streamable_http/flomo.py` 与 `src/flomo.py` 双副本漂移 | 结论不一致 | 平台只用 `src/flomo.py`，结果页标注所用实现 |
| 用例措辞与回放规则强耦合 | 改文案导致执行路径变化 | 表单提示"输入指令中的「」引号与数字会被解析为工具参数"；文档说明 |

---

## 13. 度量指标（上线后）

| 指标 | 数据来源 | 目标 |
|---|---|---|
| 周活跃使用人数 | 服务日志 | ≥ 2 |
| 平均建用例耗时（从点新建到保存） | 前端埋点/日志 | < 2 min |
| 执行成功率（技术性 error 占比） | `test_runs.status` | error < 5% |
| 失败定位耗时 | 可用性测试抽样 | < 1 min |
| 页面 P95 加载 | `Server-Timing` | < 2 s |

---

## 14. 待确认问题（Open Questions）

| 编号 | 问题 | 影响 | 建议默认 |
|---|---|---|---|
| Q1 | 使用人数是否超过 5 人并发？ | 决定是否需要多 worker 与队列外置 | 假设 ≤ 5，单 worker |
| Q2 | 是否需要部署到内网服务器而非本机？ | 决定是否补鉴权与 HTTPS | 假设本机/本机局域网 |
| Q3 | MVP 是否需要真实 LLM（`real` 模式）？ | 决定是否需要 Key 管理与成本口径 | 假设仅 offline |
| Q4 | 是否要求与现有 CI 门禁共用同一份用例数据？ | 决定是用 SQLite 还是继续以 `cases.py` 为唯一事实源 | 假设 SQLite 为平台数据源，支持一键导出回 `cases.py` 格式 |
| Q5 | 历史执行记录保留多久？ | 决定是否要清理策略 | 假设保留全部，后续加"清理 30 天前" |

---

## 15. 附录

### 15.1 现状分析依据

| 结论 | 证据位置 |
|---|---|
| 无持久化层 | `src/flomo.py` 使用类级内存列表 `_mock_database` |
| 无 Web 层 | 仓库无 `package.json`（除 langfuse 子项目），无模板/静态资源 |
| 已有 FastAPI 使用先例 | `streamable_http/server.py`、`langchain-implementation/server.py` |
| 用例模型已成熟 | `deepeval_test/cases.py` 的 `EvalCase` 含 10 个字段，覆盖判分所需信息 |
| 执行与报告链路已就绪 | `deepeval_test/runner.py` → `evaluate_cases.py` → `report.py` → `run_deepeval.py` |
| 执行存在全局状态 | `runner.run_case` 替换 `agent_client.llm_client` 单例 |
| 依赖分层清晰 | `requirements.txt`（运行时）与 `requirements-dev.txt`（deepeval/ruff/coverage） |

### 15.2 术语表

| 术语 | 说明 |
|---|---|
| 用例（Case） | 一条"输入指令 + 期望结果 + 期望工具"的组合，对应 `EvalCase` |
| 执行（Run） | 一次批量执行，包含多条用例的结果 |
| 回放 LLM | 用固定规则替代真实模型的确定性桩，保证链路可复现 |
| P0 | 严重级别，任一 P0 用例失败即整体判不通过 |
| 工具轨迹 | Agent 按顺序调用的工具及参数、结果，即 `tool_trace` |
| offline / real | 无模型参与的确定性评测 / 调用真实 DeepSeek 判分 |

### 15.3 版本记录

| 版本 | 变更 | 说明 |
|---|---|---|
| v1.0 | 初版 | 基于仓库现状分析确定 MVP 范围、三阶段路径与验收口径 |
