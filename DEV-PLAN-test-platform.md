# 开发计划：flomo-MCP 用例测试平台 MVP

| 项 | 内容 |
|---|---|
| 版本 | v1.0（可直接执行） |
| 对应需求 | `PRD-test-platform.md` v1.0 |
| 对应设计 | `ui-prototype/index.html` v1.0（12 画板） |
| 交付形态 | 新增 `test_platform/` 目录，单进程 Web 服务 |
| 硬约束 | 现有代码、配置、CI 工作流零改动 |

---

## 0. 已定技术决策（开工前先认这 6 条）

| 编号 | 决策 | 理由 | 不可行时的退路 |
|---|---|---|---|
| ADR-1 | 执行器用**子进程**（`python -m test_platform.worker`），不用线程 | `run_agent` 会改全局 `llm_client`、`print` 到 stdout、内部 `asyncio.run`；子进程一次性解决状态污染、日志污染、事件循环冲突三个问题 | 退回单线程串行（需把 print 重定向到 stderr，且全进程仅一个执行任务） |
| ADR-2 | 进度用**1 秒轮询** `/api/runs/{id}`，SSE 作为后续增强 | 零额外依赖、断线可恢复、实现 20 行内 | 后续加 `/api/runs/{id}/stream` |
| ADR-3 | 存储用**stdlib sqlite3 + WAL**，不用 ORM/Alembic | 零运维、单文件可备份；3 张表无需迁移框架 | — |
| ADR-4 | 页面用 **Jinja2 服务端渲染 + 原生 JS**，无 npm 构建 | 普通测试人员打开即用；与现有仓库技术栈一致 | — |
| ADR-5 | 运行时**不 import deepeval** | `deepeval==4.3.7` 只在 `requirements-dev.txt`，普通用户装不上 | 复用 `deepeval_test/report.py` 做导出（需 dev 依赖） |
| ADR-6 | CI **新增独立 workflow**，不改现有 4 个 | 遵守「原有配置零改动」 | 在现有 `python-ci.yml` 追加 2 个 step |

依赖清单（写入 `test_platform/requirements.txt`，其余全部复用主依赖）：

```text
fastapi>=0.115
uvicorn>=0.30
jinja2>=3.1
# 复用主 requirements.txt 已声明的：httpx、mcp、openai、python-dotenv、pytest
```

已验证：项目 `.venv` 中 fastapi 0.168.3 / uvicorn / jinja2 / httpx / mcp / openai 均可导入；`deepeval_test.cases` 与 `evals.promptfoo.providers.replay_llm` 均可**在未安装 deepeval 的环境下**导入。

---

## 1. 交付边界

### 1.1 允许新增

```text
test_platform/**                      全部新代码
.github/workflows/test-platform-ci.yml 新增 CI（新文件，不动旧文件）
DEV-PLAN-test-platform.md             本文档
```

### 1.2 禁止修改（提交前用 `git status` 自检）

```text
src/**  tests/**  deepeval_test/**  evals/**  streamable_http/**  langchain-implementation/**
langfuse-observability/**  langsmith-observability/**
requirements.txt  requirements-dev.txt  pytest.ini  ruff.toml  README.md  PRD-test-platform.md
.github/workflows/python-ci.yml  l5-nightly.yml  deepeval-nightly.yml  redteam-nightly.yml
```

自检命令：

```bash
git status --porcelain | grep -v '^?? ' && echo "❌ 有已跟踪文件被改" || echo "✅ 仅新增文件"
```

---

## 2. 目标目录与文件职责

| 文件 | 职责 | 约行数 | 对应 PRD | 对应画板 |
|---|---|---|---|---|
| `test_platform/__main__.py` | argparse（`--host --port --db --allow-public`）+ uvicorn 启动 | 45 | 8.2 | — |
| `test_platform/config.py` | ROOT / DB 默认路径 / 工具中文名映射 / 离线提示文案 | 30 | — | — |
| `test_platform/app.py` | FastAPI 实例、全部路由、异常处理器、Jinja 环境、启动钩子 | 260 | FR-1.x~3.x | 全部 |
| `test_platform/db.py` | 连接（WAL/busy_timeout）、`ensure_schema()`、`seed_cases()` | 120 | 7 | — |
| `test_platform/models.py` | `CaseIn`（校验）、`CaseOut`、`RunProgress` | 90 | FR-1.5/1.7 | P2 |
| `test_platform/executor.py` | 单 worker 队列、子进程拉起、NDJSON 消费、状态落库 | 190 | FR-2.1~2.7 | P4-A |
| `test_platform/worker.py` | 子进程：读库取用例 → 回放 LLM 跑 Agent → 打 NDJSON | 120 | FR-2.3 | — |
| `test_platform/judging.py` | 通过判定（工具序列 + 回答非空）、P0 汇总 | 70 | FR-3.1/3.3 | P4-B |
| `test_platform/report.py` | 概览聚合、JSON/Markdown 导出 | 110 | FR-3.1/3.7 | P4-B |
| `test_platform/services/cases.py` | 用例 CRUD、重复 ID、引用保护、复制 | 160 | M1 | P1/P2 |
| `test_platform/services/runs.py` | 建 run、查进度、查详情 | 140 | M2 | P3/P4 |
| `test_platform/templates/base.html` | 框架：导航、页头、message flash | 90 | — | 00 |
| `test_platform/templates/_macros.html` | badge/tag/chip/note/pager/empty 宏 | 85 | — | 组件库 |
| `test_platform/templates/cases_list.html` | 列表 + 四态 | 125 | FR-1.1~1.4 | P1 |
| `test_platform/templates/case_form.html` | 表单 + 行内错误 | 115 | FR-1.5~1.11 | P2 |
| `test_platform/templates/runs_list.html` | 执行记录 | 80 | M2 | P3 |
| `test_platform/templates/run_detail.html` | 执行中 / 已完成两种形态 | 165 | FR-3.1~3.8 | P4-A/B |
| `test_platform/templates/help.html` | 三步 + FAQ | 60 | — | P5 |
| `test_platform/templates/404.html`、`500.html` | 友好错误页 | 20 各 | 9.4 | 状态矩阵 |
| `test_platform/static/app.css` | 设计令牌 + 组件（从原型抽取） | 380 | 9.4 | 标注页 |
| `test_platform/static/app.js` | 轮询、手风琴、删除确认、批量勾选 | 95 | FR-2.4/3.6 | P1/P4 |
| `test_platform/tests/*` | 6 个测试文件 | 见 §8 | — | — |

---

## 3. 里程碑与任务拆解

> 每个任务都给出**改动文件**、**实现要点**、**验收命令**。验收命令可直接粘贴执行，返回预期结果即通过。

### M0 脚手架（无业务逻辑，先让空壳跑起来）

#### T0.1 建包与依赖

- 新增：`test_platform/__init__.py`、`requirements.txt`、`config.py`、`static/`、`templates/`、`services/__init__.py`、`tests/__init__.py`
- 要点：
  - `config.py` 暴露 `ROOT = Path(__file__).resolve().parents[1]`，并把 `ROOT` 插入 `sys.path`（让 `src` / `deepeval_test` / `evals` 可导入）
  - `TOOL_LABELS = {"write_note": "写入笔记", "search_note": "搜索笔记", "read_note": "读取笔记", "delete_note": "删除笔记"}`
- 验收：

```bash
.venv/bin/pip install -r test_platform/requirements.txt
.venv/bin/python -c "import test_platform.config as c; print(c.ROOT.name, len(c.TOOL_LABELS))"
# 预期：flomo-mcp-project-python 4
```

#### T0.2 数据库与种子

- 新增：`db.py`
- 要点：
  - `connect()`：`sqlite3.connect(DB, check_same_thread=False)` + `PRAGMA journal_mode=WAL` + `busy_timeout=5000` + `row_factory=sqlite3.Row`
  - `ensure_schema()` 执行 §5 DDL（`CREATE TABLE IF NOT EXISTS`）
  - `seed_cases()`：从 `deepeval_test.cases.CASES` 读 11 条，`INSERT OR IGNORE`；**幂等**
  - 把 `latency_budget_seconds` 不落库（MVP 不做延迟门禁）
- 验收：

```bash
.venv/bin/python -c "
from test_platform.db import ensure_schema, seed_cases, connect
ensure_schema(); seed_cases(); seed_cases()
print(connect().execute('select count(*) from test_cases').fetchone()[0])"
# 预期：11（重复执行仍是 11）
```

#### T0.3 FastAPI 空壳 + 健康检查

- 新增：`app.py`、`__main__.py`、`templates/base.html`、`templates/404.html`、`templates/500.html`、`static/app.css`
- 要点：
  - `create_app(db_path) -> FastAPI` 工厂（测试要用临时库）
  - 挂 `/healthz`、`/static`、`Jinja2Templates`
  - 启动钩子：`ensure_schema()` → `seed_cases()` → `mark_interrupted_runs()`（把残留 `queued/running` 置 `error`，原因「服务重启导致中断」）
  - 全局异常处理器：HTTPException → 404/500 模板；其他异常 → 日志 + 500 模板
  - `--allow-public` 未给且 host 非回环时，打印 `SECURITY_ALERT` 并退出码 2
- 验收：

```bash
.venv/bin/python -m test_platform --port 8080 &
sleep 2 && curl -s localhost:8080/healthz
# 预期：{"status":"ok","db":"ok","cases":11}
curl -s -o /dev/null -w '%{http_code}\n' localhost:8080/nope   # 预期 404
```

**M0 完成定义**：空壳可启动、健康检查返回用例数、404 走友好页、种子幂等、`ruff check test_platform` 零告警。

---

### M1 用例管理（CRUD）

#### T1.1 校验模型

- 新增：`models.py`
- 要点：
  - `CaseIn` 字段：`id`（`^[A-Za-z0-9_-]{2,20}$`）、`name`（1–60）、`category`（枚举三项）、`severity`（`P0/P1`）、`input`（1–2000）、`expected_output`（1–2000）、`expected_tools`（子集四工具，允许空）
  - 自定义校验：`expected_tools` 去重保序；`id` 自动转大写
  - 错误信息用中文，键名与表单字段同名（模板据此定位到字段下方）
- 验收：`pytest test_platform/tests -q -k model`

#### T1.2 用例服务层

- 新增：`services/cases.py`
- 接口：

```python
def list_cases(conn, *, q="", category="", level="", page=1, size=50) -> tuple[list[Row], int]
def get_case(conn, case_id: str) -> Row | None
def create_case(conn, data: CaseIn) -> str          # 重复 ID 抛 DuplicateCaseId
def update_case(conn, case_id: str, data: CaseIn) -> None
def delete_case(conn, case_id: str) -> None         # 有 run_results 引用 → 抛 CaseInUse
def duplicate_case(conn, case_id: str) -> str       # 生成 {id}-copy / -copy2
def set_enabled(conn, case_id: str, enabled: bool) -> None
```

- 要点：
  - `q` 同时匹配 `name` 与 `input`（`LIKE '%q%'`），`category/level` 精确匹配
  - 排序固定 `updated_at DESC, id ASC`（分页稳定）
  - `delete_case` 先 `SELECT 1 FROM run_results WHERE case_id=? LIMIT 1`
- 验收：`pytest -q -k cases_service`

#### T1.3 列表页 + 四态

- 新增：`templates/cases_list.html`、`templates/_macros.html`
- 要点：
  - 顶部：标题 + 「共 N 条 · 启用 M 条 · P0 K 条」+ 右侧 `批量执行（n）`（`disabled` 当 n=0）+ `新建用例`
  - 筛选：`q`（输入即过滤，JS 300ms 防抖 `history.replaceState` 更新 URL）、类别、级别
  - 表格列严格按 P1 画板；操作列 4 个文字按钮
  - 四态：有数据 / 空列表（引导按钮）/ 搜索无结果（清空筛选）/ 加载骨架（`?skeleton=1` 调试用）
  - 工具轨迹用 `_macros.tool_chain(expected_tools)` 渲染 `chip → chip`；空则渲染「不调用工具」
- 验收：

```bash
curl -s 'localhost:8080/cases?q=MCP' | grep -c 'search_note'   # ≥1
curl -s 'localhost:8080/cases?q=zzz'  | grep -c '没有匹配'      # 1
```

#### T1.4 表单页 + 服务端校验

- 新增：`templates/case_form.html`；`app.py` 增加 `GET/POST /cases/new`、`GET/POST /cases/{id}/edit`
- 要点：
  - 表单提交 `POST` 用 `await request.form()`（urlencoded，**不需要 python-multipart**）；若改用 `Form()` 必须加依赖
  - 校验失败 → 返回 `422` + 重新渲染，携带 `values`（保留已填）与 `errors`（字段级）
  - 期望工具 4 个复选框 → 提交为 `tools` 多值，服务端转列表
  - 成功 → `303` 重定向 `/cases?flash=created&hl={id}`，列表高亮该行
- 验收：

```bash
curl -s -X POST localhost:8080/cases/new -d 'id=DE-01&name=x&category=核心功能&severity=P1&input=a&expected_output=b' | grep -c '已存在'
# 预期：1（行内错误，不整页报错）
```

#### T1.5 删除保护 / 复制 / 停用

- 要点：
  - `POST /cases/{id}/delete`：有引用 → `409` + flash「已有 N 次执行记录，建议停用」；无引用 → 删除 + `303`
  - `POST /cases/{id}/duplicate`：复制为新 ID，`303` 到编辑页
  - `POST /cases/{id}/toggle`：启用/停用（停用行整行降透明度，不参与批量执行）
  - 前端二次确认用 `app.js` 的 `confirmForm()`，文案按 UI 画板
- 验收：`pytest -q -k delete`

**M1 完成定义**：CRUD 全通、四态齐全、重复 ID/空字段/超长文本均有行内提示且不丢已填内容、1000 条数据下列表 < 2s、`ruff` 干净。

---

### M2 执行链路（核心难点，先打通单条）

#### T2.1 执行器协议先落地（子进程）

- 新增：`worker.py`、`executor.py`
- 子进程协议（NDJSON，一行一事件，严格按 §6）：
  - 父进程通过 `run_results` 里 `status='waiting'` 的行拿到本次用例清单（子进程只读库）
  - 子进程执行前 `agent_client.llm_client = ReplayLLM()`，并在 `run_agent` 期间把 stdout 重定向到 stderr（保护协议通道）
  - 每条用例输出 `case` 事件（running / passed|failed），结束输出 `end`
- 父进程：
  - 模块级 `queue.Queue` + 一个 daemon 线程消费（保证串行）
  - `Popen([sys.executable, "-m", "test_platform.worker", "--run-id", str(rid), "--db", db_path], cwd=ROOT, env=child_env)`
  - `child_env` = `sanitize_subprocess_env(os.environ)` 的结果 + `FLOMO_API_URL=https://mock.test` + `PYTHONUNBUFFERED=1`
  - 逐行 `json.loads`，更新 `run_results` / `test_runs`；单条超时 60s → 杀进程组并记 `error`
- 验收：

```bash
.venv/bin/python -m test_platform --port 8080 &
curl -s -X POST localhost:8080/runs -d 'case_ids=DE-01' -o /dev/null -w '%{http_code}\n'   # 303
sleep 6 && curl -s localhost:8080/api/runs/1 | head -c 400
# 预期：{"status":"passed","total":1,"done":1,...}
```

#### T2.2 判定与状态机

- 新增：`judging.py`
- 判定口径（MVP，与 PRD 一致）：

```python
def judge_case(expected_tools: list[str], trace: list[dict], answer: str | None) -> tuple[bool, str]:
    actual = [t["tool"] for t in trace]
    if not answer or answer.startswith("[NO_FINAL_ANSWER]"):
        return False, "没有产生最终回答"
    if actual != expected_tools:
        return False, f"工具轨迹不一致：期望 {expected_tools}，实际 {actual}"
    return True, ""
```

- 状态机：`queued → running → passed | failed | error`
  - `error` 只用于环境故障（子进程起不来、超时、JSON 协议错乱）
  - `failed` 表示跑完了但有用例未通过
  - `test_runs.passed/failed` 在 `end` 事件时统一写入
- P0 门禁：`failed_p0 = [r for r in results if r.severity=="P0" and not r.success]`，非空时结果页红格
- 验收：`pytest -q -k judging`

#### T2.3 建 run / 执行记录页 / 进度接口

- 新增：`templates/runs_list.html`；`app.py` 增加 `POST /runs`、`GET /runs`、`GET /runs/{id}`、`GET /api/runs/{id}`
- 要点：
  - `POST /runs` 表单收 `case_ids`（多值）；过滤 `enabled=1`；为空 → `400` + flash
  - 事务内：插入 `test_runs(status=queued,total=N)` + N 行 `run_results(status=waiting)`，`303` 到 `/runs/{id}`
  - 并发保护：`executor.is_busy()` 为真时 → `409` + flash「已有任务执行中，请稍候」（对应 UI 文案场景 ⑤）
  - `/api/runs/{id}` 返回 §5.3 结构（只读，无副作用）
- 验收：

```bash
curl -s -X POST localhost:8080/runs -d 'case_ids=DE-01' -o /dev/null -w '%{http_code}\n'
curl -s -X POST localhost:8080/runs -d 'case_ids=DE-02' -o /dev/null -w '%{http_code}\n|%{redirect_url}\n'
# 第二次预期 409（前一个仍在执行）
```

**M2 完成定义**：单条用例能从页面点「执行」跑到 `passed`；`error` 与 `failed` 可区分；并发第二个请求被 409 拦下。

---

### M3 结果可视化与闭环

#### T3.1 结果页两种形态

- 新增：`templates/run_detail.html`、`static/app.js` 的轮询逻辑
- 要点：
  - 服务端按 `test_runs.status` 选渲染分支：`queued/running` → P4-A；`passed/failed/error` → P4-B
  - P4-A：进度条 `done/total`、当前用例名、逐行状态；**无主按钮**，只有「返回列表」
  - P4-B：四格概览（通过率 / P0 失败 / 总耗时 / 模式）+ 结果表 + 首条失败自动展开
  - 前端轮询：`setInterval` 每 1000ms 请求 `/api/runs/{id}`；`status` 变为终态时 `location.reload()` 一次后停止
- 验收：手工点一次批量执行，执行中刷新页面进度不丢。

#### T3.2 差异对比与失败建议

- 要点：
  - 差异算法（纯函数，放 `report.py`，便于单测）：

```python
def diff_tools(expected: list[str], actual: list[str]) -> list[dict]:
    """返回对齐后的差异项：一致 / 缺失 / 多余 / 参数不同（本 MVP 只比工具名与关键参数）。"""
```

  - 渲染左「期望工具」右「实际工具」，三色样式复用原型 `.d-item.missing/.extra/.changed`
  - 失败建议文案表（`config.py` 常量），按失败原因分类：工具缺失 / 工具多余 / 无最终回答 / 环境异常；每条都写成「为什么 + 可能原因 + 你可以做什么」
  - 原始日志：`run_results.stdout` 默认折叠，`<details>` + 复制按钮
- 验收：`pytest -q -k diff && pytest -q -k suggestion`

#### T3.3 导出

- 要点：
  - `GET /runs/{id}/export?fmt=md|json`
  - Markdown：概览 + 逐条结果 + 失败建议（不引用 deepeval，自己拼 30 行）
  - JSON：`{"meta": {...}, "summary": {...}, "results": [...]}`，字段与 `deepeval-report/report.json` 对齐（`case_id/input/actual_output/success/latency_ms/steps/tools_called/expected_tools/metrics`）
  - 文件名：`flomo-mcp-run-{id}-{yyyymmdd-HHMM}.md`
- 验收：`curl -s 'localhost:8080/runs/1/export?fmt=json' | python -m json.tool | head -20`

#### T3.4 性能与质量收口

- 要点：
  - 列表 SQL 走索引；`LIMIT/OFFSET` 分页
  - 静态资源加 `Cache-Control: max-age=3600`；模板开启 `autoescape`
  - 响应头加 `Server-Timing: total;dur=…`（满足 UI 质量指标可测量）
- 验收：`pytest -q -k perf`（断言 1000 条时列表接口 < 300ms）

**M3 完成定义**：从列表「执行」→ 结果页 → 看失败原因 → 导出，全链路闭环；页面无 JS 报错。

---

## 4. 接口契约

### 4.1 路由表

| 方法 | 路径 | 入参 | 成功 | 失败 |
|---|---|---|---|---|
| GET | `/` | — | 302 到 `/cases` | — |
| GET | `/cases` | `q` `category` `level` `page` | 200 HTML | — |
| GET | `/cases/new` | — | 200 HTML | — |
| POST | `/cases/new` | 表单 | 303 `/cases?flash=created&hl={id}` | 422 重渲染 + 字段错误 |
| GET | `/cases/{id}/edit` | — | 200 HTML | 404 |
| POST | `/cases/{id}/edit` | 表单 | 303 `/cases?flash=updated&hl={id}` | 422 / 404 |
| POST | `/cases/{id}/delete` | — | 303 `/cases?flash=deleted` | 409 + flash（有引用） |
| POST | `/cases/{id}/duplicate` | — | 303 `/cases/{new}/edit` | 404 |
| POST | `/cases/{id}/toggle` | `enabled=0/1` | 303 `/cases` | 404 |
| GET | `/runs` | `page` | 200 HTML | — |
| POST | `/runs` | `case_ids`（多值） | 303 `/runs/{id}` | 400 空选 / 409 已有任务 |
| GET | `/runs/{id}` | — | 200 HTML（两形态） | 404 |
| GET | `/api/runs/{id}` | — | 200 JSON | 404 |
| GET | `/runs/{id}/export` | `fmt=md`\|`json` | 200 附件 | 400 未知 fmt |
| GET | `/help` | — | 200 HTML | — |
| GET | `/healthz` | — | 200 JSON | 503（DB 不可用） |

约定：所有写操作走 `POST` + `303`（PRG 模式），刷新不会重复提交；`flash` 通过查询参数传递，不引入 session 中间件。

### 4.2 `/api/runs/{id}` 响应

```json
{
  "id": 128,
  "status": "running",
  "mode": "offline",
  "total": 11,
  "done": 3,
  "passed": 3,
  "failed": 0,
  "elapsed_ms": 11200,
  "current": {"case_id": "DE-08", "name": "多步：搜索后写入"},
  "results": [
    {"case_id": "DE-01", "name": "搜索命中", "status": "passed", "latency_ms": 912, "steps": 2}
  ],
  "error": null
}
```

字段稳定性要求：`status` 取值固定为 `queued|running|passed|failed|error`；`results` 按执行顺序；`latency_ms` 为整数毫秒。

### 4.3 `flash` 与高亮约定

| `flash` | 页面提示 | 附加行为 |
|---|---|---|
| `created` | 已保存，用例已加入列表 | `hl={id}` 行高亮 2 秒 |
| `updated` | 已保存修改 | 同上 |
| `deleted` | 已删除 1 条用例 | — |
| `blocked` | 已有任务执行中，请稍候 | — |
| `empty` | 请至少选择 1 条启用的用例 | — |

---

## 5. 数据模型

### 5.1 DDL（`db.py` 内以常量持有）

```sql
CREATE TABLE IF NOT EXISTS test_cases (
  id              TEXT PRIMARY KEY,
  name            TEXT NOT NULL,
  category        TEXT NOT NULL,
  severity        TEXT NOT NULL DEFAULT 'P1',
  input           TEXT NOT NULL,
  expected_output TEXT NOT NULL,
  expected_tools  TEXT NOT NULL DEFAULT '[]',   -- JSON 数组，保序
  max_steps       INTEGER NOT NULL DEFAULT 5,
  enabled         INTEGER NOT NULL DEFAULT 1,
  created_at      TEXT NOT NULL,
  updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cases_updated ON test_cases(updated_at DESC, id);

CREATE TABLE IF NOT EXISTS test_runs (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  status      TEXT NOT NULL,                    -- queued/running/passed/failed/error
  mode        TEXT NOT NULL DEFAULT 'offline',
  total       INTEGER NOT NULL DEFAULT 0,
  passed      INTEGER NOT NULL DEFAULT 0,
  failed      INTEGER NOT NULL DEFAULT 0,
  error       TEXT,
  started_at  TEXT,
  finished_at TEXT
);

CREATE TABLE IF NOT EXISTS run_results (
  run_id     INTEGER NOT NULL,
  case_id    TEXT    NOT NULL,
  status     TEXT    NOT NULL DEFAULT 'waiting',-- waiting/running/passed/failed/error
  success    INTEGER,                           -- 0/1，未执行为 NULL
  latency_ms INTEGER,
  steps      INTEGER,
  answer     TEXT,
  tool_trace TEXT,                              -- JSON
  stdout     TEXT,
  PRIMARY KEY (run_id, case_id)
);
CREATE INDEX IF NOT EXISTS idx_results_status ON run_results(run_id, status);
```

### 5.2 与 PRD v1.0 的两处差异（需同步回 PRD）

| PRD 原定义 | 实施定义 | 原因 |
|---|---|---|
| `run_results.success INTEGER NOT NULL` | `success INTEGER`（可空）+ 新增 `status` | 未执行的用例也要有行，用于展示「等待中」 |
| `run_results.metrics TEXT` | 删除该列 | MVP 无 LLM 指标，只跑确定性判定；保留空列会误导读者以为有分数 |

### 5.3 时区与时间格式

统一 `Asia/Shanghai`，格式 `YYYY-MM-DD HH:MM`（列表）/ `HH:MM:SS`（执行详情）。**不要**存 UTC 后前端转换，单机内网场景下无收益。

---

## 6. 执行器协议

### 6.1 NDJSON 事件表

| 事件 | 字段 | 父进程动作 |
|---|---|---|
| `start` | `run_id`, `total` | `test_runs.status=running`, `started_at=now` |
| `case` (running) | `case_id` | 该行 `status=running` |
| `case` (done) | `case_id`, `status`, `latency_ms`, `steps`, `answer`, `trace`, `stdout` | 写结果行；更新内存计数 |
| `end` | `passed`, `failed` | 汇总计数，`status=passed/failed`，`finished_at` |
| `fatal` | `message` | `test_runs.status=error`，`error=message` |

约束：子进程**只读库、只写 stdout**；父进程是唯一写库者（SQLite 单写者原则）。

### 6.2 子进程骨架（`worker.py` 核心逻辑）

```python
import contextlib, json, sys
from copy import deepcopy

real_stdout = sys.stdout                     # 协议通道，必须最先保存
sys.path.insert(0, str(ROOT))

from evals.promptfoo.providers.replay_llm import ReplayLLM
from src import agent_client
from src.flomo import FlomoClient
from test_platform import judging

INITIAL_DB = deepcopy(FlomoClient._mock_database)   # 每次执行前恢复，防止用例互相污染

def emit(event: dict) -> None:
    real_stdout.write(json.dumps(event, ensure_ascii=False) + "\n")
    real_stdout.flush()

def main(run_id: int, db_path: str) -> int:
    cases = load_cases(conn, run_id)                 # 只读：join test_cases / run_results
    emit({"t": "start", "run_id": run_id, "total": len(cases)})
    agent_client.llm_client = ReplayLLM()            # 固定决策层，离线可复现
    passed = failed = 0
    for case in cases:
        emit({"t": "case", "case_id": case["id"], "status": "running"})
        FlomoClient._mock_database[:] = deepcopy(INITIAL_DB)
        trace: list[dict] = []
        buf = io.StringIO()
        try:
            # Agent 会 print 全过程日志：重定向到 stderr，避免污染 NDJSON 通道
            with contextlib.redirect_stdout(sys.stderr):
                answer = asyncio.run(agent_client.run_agent(
                    case["input"], max_steps=case["max_steps"], trace=trace))
            ok, reason = judging.judge_case(json.loads(case["expected_tools"]), trace, answer)
        except Exception as exc:                     # 单条失败不拖垮整批
            ok, reason, answer = False, f"执行异常：{exc}", None
        passed, failed = (passed + 1, failed) if ok else (passed, failed + 1)
        emit({"t": "case", "case_id": case["id"], "status": "passed" if ok else "failed",
              "latency_ms": ..., "steps": max((t.get("step", 0) for t in trace), default=0),
              "answer": answer, "trace": trace, "stdout": buf.getvalue(), "reason": reason})
    emit({"t": "end", "passed": passed, "failed": failed})
    return 0
```

关键点（评审时逐条核对）：

1. `real_stdout` 必须在任何 `redirect_stdout` 之前保存，否则协议与日志混流。
2. `INITIAL_DB` 是模块级深拷贝，`[:]` 原地恢复，保证删除类用例不污染后续。
3. `judge_case` 只看工具序列与最终回答，不做语义判定（MVP 边界，写入帮助页与结果页说明）。
4. 子进程退出码：`0` 正常、`1` 全部失败、`2` 环境不可用（父进程据此把 run 标 `error`）。

### 6.3 父进程超时与清理

```python
proc = subprocess.Popen(cmd, cwd=ROOT, env=child_env, stdout=PIPE, stderr=PIPE, text=True, start_new_session=True)
# 逐行读，单行阻塞超过 CASE_TIMEOUT(60s) 或整批超过 RUN_TIMEOUT(600s) → os.killpg(proc.pid, SIGTERM)
```

必须 `start_new_session=True` + `killpg`：否则只杀父进程，MCP 子进程会变成孤儿继续写日志。

---

## 7. UI 令牌与模板映射

### 7.1 令牌直接复用原型（`static/app.css` 顶部原样拷入）

| 变量 | 值 | 用途 |
|---|---|---|
| `--bg` | `#f4f5f7` | 页面底 |
| `--surface` | `#ffffff` | 卡片 |
| `--line` / `--line-2` | `#e4e7ec` / `#d0d5dd` | 分隔线 / 控件边框 |
| `--t1` / `--t2` / `--t3` | `#1f2329` / `#5c6470` / `#8f96a3` | 三级文字 |
| `--primary` | `#1d4e63` | 主按钮、当前 Tab、进度条 |
| `--ok` / `--err` / `--warn` / `--run` | `#17803d` / `#c92a2a` / `#a8620a` / `#1d4ed8` | 状态语义，**禁止装饰** |
| `--radius` | `6px` | 统一圆角 |
| `--mono` | SF Mono / JetBrains Mono 栈 | 编号、耗时、工具名 |

### 7.2 组件 → 宏映射（`_macros.html`）

| 宏 | 签名 | 复用于 |
|---|---|---|
| `badge(status)` | `queued/running/passed/failed/error` → 中文 + 类名 | 列表、结果表、概览 |
| `level_tag(sev)` | `P0` 实心墨色 / `P1` 浅灰 | 列表、结果表 |
| `tool_chain(tools)` | `chip → chip`，空显示「不调用工具」 | 列表、结果表、差异区 |
| `note(kind, text)` | `info/warn/error` | 帮助、结果、表单顶部 |
| `empty(title, desc, action)` | 空态统一骨架 | 四个列表/详情 |
| `pager(total, page, size, base)` | 保留查询参数 | P1/P3 |
| `skeleton_rows(n, cols)` | 加载态 | P1/P3 |

### 7.3 页面状态矩阵 → 实际触发方式（测试要能造出来）

| 状态 | 触发方式 |
|---|---|
| 空列表 | 新库不 seed（`--no-seed`） |
| 搜索无结果 | `q=zzz` |
| 加载中 | `?skeleton=1`（仅调试参数，生产不暴露） |
| 列表异常 | 把 DB 文件改只读后请求 |
| 执行中 | 批量执行 11 条，2 秒内截图/轮询 |
| 执行异常 | `FLOMO_API_URL` 置空后触发（子进程起不来 → `fatal`） |

---

## 8. 测试计划

### 8.1 用例清单（`test_platform/tests/`）

| 文件 | 用例（名即断言意图） | 数量 |
|---|---|---|
| `conftest.py` | `tmp_db`、`client`（临时库 + `create_app`）、`seed_1000` | fixture |
| `test_routes.py` | `test_healthz`、`test_root_redirect`、`test_404_page`、`test_help_page` | 4 |
| `test_models.py` | `test_case_id_pattern`、`test_tools_dedup_keep_order`、`test_input_length_limit`、`test_unknown_category_rejected` | 4 |
| `test_cases_crud.py` | `test_list_default_sort`、`test_search_matches_name_and_input`、`test_filter_by_level`、`test_create_ok`、`test_create_duplicate_id_inline_error`、`test_edit_keeps_values_on_error`、`test_delete_blocked_when_referenced`、`test_delete_ok_when_unreferenced`、`test_duplicate_generates_suffix`、`test_toggle_enabled` | 10 |
| `test_runs_api.py` | `test_create_run_redirects`、`test_create_run_empty_selection_400`、`test_run_api_shape`、`test_run_detail_renders_running`、`test_run_detail_renders_failed`、`test_export_json_matches_contract`、`test_export_md_contains_summary` | 7 |
| `test_judging.py` | `test_pass_exact_sequence`、`test_fail_missing_tool`、`test_fail_extra_tool`、`test_fail_no_answer`、`test_diff_tools_marks_three_kinds` | 5 |
| `test_executor.py` | `test_events_update_db`（喂假 NDJSON 到一个假 Popen）、`test_timeout_marks_error`、`test_busy_guard_409`、`test_mark_interrupted_on_startup` | 4 |
| `test_perf.py` | `test_list_1000_under_300ms`、`test_detail_under_500ms` | 2 |
| `test_e2e_smoke.py` | `test_real_run_one_case`（真子进程跑 DE-01，断言 passed 且 trace 非空），标记 `@pytest.mark.slow` | 1 |

### 8.2 门禁口径

```bash
.venv/bin/ruff check test_platform
.venv/bin/pytest test_platform/tests -q --cov=test_platform --cov-fail-under=80
.venv/bin/pytest test_platform/tests -q -m "not slow"        # 日常
.venv/bin/pytest test_platform/tests -q -m slow              # 提交前
```

覆盖率对 `test_platform` 设 80%（低于主工程的 90%：模板渲染与 `__main__` 属难覆盖代码，强行拉高会催生无意义断言）。`__main__.py`、`worker.py` 的 `main()` 在 `# pragma: no cover` 之外，由 `test_worker.py` 的协议单测覆盖。

### 8.3 回归必须保持不变

```bash
.venv/bin/pytest tests/ deepeval_test/tests -q --cov=src --cov-fail-under=90   # 与 CI 同款
.venv/bin/python tests/check_trace.py test_trace.jsonl
```

**任一红灯即停止后续任务**：新增目录理论上不影响旧测试，但 `sys.path` 注入方式若写错会污染导入，必须用这两条命令证明没影响。

---

## 9. CI 接入（新文件，不改旧 workflow）

新增 `.github/workflows/test-platform-ci.yml`：

```yaml
name: Test Platform CI
on:
  push: { branches: [main], paths: ["test_platform/**"] }
  pull_request: { paths: ["test_platform/**"] }

jobs:
  lint-and-test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: "3.12", cache: pip }
      - name: Install
        run: |
          python -m pip install -U pip
          pip install -r requirements.txt -r test_platform/requirements.txt
          pip install ruff pytest pytest-cov
      - name: Lint
        run: ruff check test_platform
      - name: Unit + API tests
        run: pytest test_platform/tests -q --cov=test_platform --cov-fail-under=80
      - name: Smoke E2E (offline)
        run: pytest test_platform/tests -q -m slow
```

注意：本 workflow 只安装 `requirements.txt`，**不装 deepeval**——这正是 ADR-5 要证明的事：平台不依赖 dev 依赖也能跑。

---

## 10. 已知限制（必须写进帮助页，不能只说给开发听）

| 限制 | 用户可见的影响 | 缓解 |
|---|---|---|
| 离线模式只认既有写法 | 新建用例若不符合「搜索/写入/读取/删除」+「」关键词 + 数字 ID 的写法，可能被判未通过 | 表单提示文案已内置规则说明；结果页失败建议里加一条「若指令写法与示例差异较大，先用已有用例对照」 |
| 执行串行 | 批量 11 条约 11 秒，期间不能再发起 | 进度条 + 「已有任务执行中」提示 |
| 单实例、无鉴权 | 仅本机使用 | 默认绑 `127.0.0.1`；非回环需显式 `--allow-public` |
| 判定仅看工具名序列 | 参数级差异不会单独判失败 | 差异区仍展示参数，供人工判断；参数级断言留给后续版本 |
| 不展示 LLM 语义分 | 通过率只代表链路正确性 | 概览卡标注「离线 · 确定性判定」，避免误读为模型质量 |

---

## 11. 分支、提交与回滚

- 分支：`feat/test-platform`，禁止直接推 main。
- 提交粒度：M0 / M1 / M2 / M3 各 1 次提交，提交信息格式沿用仓库风格（`feat(test-platform): ...`）。
- 回滚：整个功能是**新增目录**，回滚 = `git revert` 对应提交或删除目录，不影响主链路；数据库文件在 `.gitignore` 内，不随代码回滚。
- `test_platform/data/` 必须加入 `.gitignore`（新增文件时**不要**改根 `.gitignore`，改用 `test_platform/.gitignore`，遵守「不改原有配置」）。

---

## 12. 可用性测试执行脚本（每阶段收尾）

**准备**：清空数据库 → 启动服务 → 只给受试者一句话任务，不演示、不提示。

| 任务 | 给受试者的话术 | 观察点 | 通过标准 |
|---|---|---|---|
| A | 「新建一条用例：搜索关键词 AI 的笔记，期望结果是返回包含 AI 的笔记」 | 是否找到新建入口、是否理解「期望工具」、保存后是否知道去哪看 | 独立完成 ≤ 3 分钟、≤ 3 次点击误操作 |
| B | 「刚才那次执行里有一条没通过，告诉我为什么」 | 是否点开失败行、是否看懂差异三色、是否读到建议 | ≤ 2 次点击、能用自己的话复述原因 |
| C | 「把这条用例的期望工具改一下，再跑一次」 | 是否找到编辑、复选框语义是否清楚、执行后是否确认结果 | 独立完成、不需要口头指导 |

记录表字段：`受试者 / 任务 / 是否完成 / 用时 / 点击次数 / 卡点原话 / 观察者判断（阻断/建议/可选）`。

**判定**：三任务独立完成率 ≥ 80%，且无「卡住超过 60 秒」的阻断点。不达标只做两件事：改文案、砍步骤——不加功能。

---

## 13. 任务总表（可直接建 issue）

| ID | 任务 | 依赖 | 改动文件 | 验收命令 |
|---|---|---|---|---|
| T0.1 | 建包与依赖 | — | `__init__.py` `requirements.txt` `config.py` | `python -c "import test_platform.config"` |
| T0.2 | DB + 幂等种子 | T0.1 | `db.py` | `python -c "...seed_cases()..."` 输出 11 |
| T0.3 | FastAPI 空壳 + 健康检查 | T0.2 | `app.py` `__main__.py` `base.html` `404/500.html` | `curl /healthz` |
| T1.1 | 校验模型 | T0.1 | `models.py` | `pytest -k models` |
| T1.2 | 用例服务层 | T0.2 | `services/cases.py` | `pytest -k cases_service` |
| T1.3 | 列表页四态 | T1.2 T0.3 | `cases_list.html` `_macros.html` | `curl '/cases?q=zzz'` |
| T1.4 | 表单页 + 服务端校验 | T1.2 | `case_form.html` `app.py` | `curl -X POST /cases/new` 见行内错误 |
| T1.5 | 删除保护/复制/停用 | T1.2 | `app.py` `app.js` | `pytest -k delete` |
| T2.1 | 执行器（子进程 + NDJSON） | T0.2 | `executor.py` `worker.py` | `curl -X POST /runs` → `api/runs/1` |
| T2.2 | 判定与状态机 | T2.1 | `judging.py` | `pytest -k judging` |
| T2.3 | 建 run / 记录页 / 进度接口 | T2.1 | `runs_list.html` `services/runs.py` `app.py` | 第二次 `POST /runs` 返回 409 |
| T3.1 | 结果页两形态 + 轮询 | T2.3 | `run_detail.html` `app.js` | 手工：执行中刷新不丢进度 |
| T3.2 | 差异对比 + 失败建议 | T2.2 | `report.py` `run_detail.html` | `pytest -k diff` |
| T3.3 | 导出 MD/JSON | T3.1 | `report.py` `app.py` | `curl '/runs/1/export?fmt=json'` |
| T3.4 | 性能与质量收口 | T3.1 | `app.py` `app.css` | `pytest -k perf` |
| T4.1 | 帮助页文案（含限制） | T3.3 | `help.html` | 目测 5 条 FAQ + 3 步 |
| T4.2 | CI workflow | T3.4 | `.github/workflows/test-platform-ci.yml` | Actions 绿 |
| T4.3 | 回归自检 | 全部 | — | 见 §8.3 两条命令 |
| T4.4 | 可用性测试 | T4.1 | — | 三任务 ≥ 80% |
| T4.5 | 文档与 PRD 差异回写 | T4.4 | `PRD-test-platform.md` §7（仅追加说明） | 人工评审 |

> T4.5 是唯一允许触碰 PRD 的任务，且只允许在 §5.2 差异表里追加说明，不改范围定义。

---

## 14. 最终验收清单（DoD）

**功能**
- [ ] 3 个模块、7 个页面全部可用，导航 1 次点击互达
- [ ] 用例 CRUD + 复制 + 停用；重复 ID、空字段、超长文本均行内提示
- [ ] 单条执行与批量执行均能到终态；`failed` 与 `error` 可区分
- [ ] 结果页差异三色正确；失败建议三段式；原始日志可折叠可复制
- [ ] 导出 MD/JSON 字段与 `deepeval-report/report.json` 对齐

**质量**
- [ ] 核心操作 ≤ 3 步（对照 UI 流程页逐条数）
- [ ] 1000 条用例下列表 P95 < 2s，接口 < 300ms
- [ ] 无裸异常上屏；每条错误提示含「原因 + 下一步」
- [ ] `ruff check test_platform` 零告警；覆盖率 ≥ 80%
- [ ] 页面无 JS 控制台报错

**约束**
- [ ] `git status --porcelain` 只有未跟踪的新文件（`src/`、`tests/`、现有 workflow 均未改）
- [ ] 旧套件全绿：`pytest tests/ deepeval_test/tests --cov=src --cov-fail-under=90`
- [ ] 协议 trace 校验仍通过
- [ ] 不装 deepeval 也能启动与执行

**可用性**
- [ ] 任务 A/B/C 独立完成率 ≥ 80%，无阻断点
- [ ] 帮助页写明 5 条已知限制

---

## 15. 开工顺序（一条命令级别）

```bash
# 1) 建分支与骨架
git checkout -b feat/test-platform && mkdir -p test_platform/{templates,static,services,tests}

# 2) 按 T0.1 → T4.5 顺序推进，每个 T 结束时跑该任务的验收命令

# 3) 每完成一个里程碑做一次回归
.venv/bin/pytest tests/ deepeval_test/tests -q --cov=src --cov-fail-under=90

# 4) 全量自检后提交
git add test_platform .github/workflows/test-platform-ci.yml DEV-PLAN-test-platform.md
git status --porcelain | grep -v '^A ' || echo "✅ 仅新增"
```

建议先做 **T0.1–T0.3 + T2.1**（空壳 + 执行器）：这两个点是全案唯一的高风险面，先证明「子进程能跑通一条用例并回报 NDJSON」，再做 CRUD 这类确定性工作。顺序反过来一旦执行器方案不成立，前面写的页面都要返工。



