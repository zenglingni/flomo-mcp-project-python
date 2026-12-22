---
id: api-json
status: done
owner: 待指派
updated: 2026-12-22
sources:
  - PRD-test-platform.md §3.2（客户端支撑接口）
  - PRD-test-platform.md §15（接口契约，唯一事实源）
  - PRD-test-platform.md §10 阶段四（交付与验收）
  - PRD-ios-client.md §7（客户端使用约定）
---

# 移动端 JSON 接口规格

## 1. 目标

让 iOS 伴生客户端能用 JSON 拿到**用例列表 / 用例详情 / 创建执行 / 执行进度 / 执行结果**，
且既有 HTML 路由与旧测试零回归。

## 2. 范围

**做**

- 新增 `GET /api/cases`、`GET /api/cases/{id}`、`POST /api/runs`、`GET /api/runs/{id}/results`
- 既有 `GET /api/runs/{id}` 追加 `finished` / `pass_rate` / `p0_failed` / `current_case`
- 统一错误体 `{"error": "<中文三段式>", "code": "<机器码>"}`，覆盖 API 路径的 404/409/422/500
- 接口测试：5 个接口正常路径 + 7 个错误码

**不做**

- 不改任何既有 HTML 路由的返回行为与状态码
- 不加 token / 鉴权（仍依赖绑定回环或局域网）
- 不做 API 版本前缀（`/v1`）、不做 OpenAPI 文档
- 不做批量删除、用例写入类接口（客户端只读 + 触发）

## 3. 验收

| # | 验收项 | 判定方式 |
|---|---|---|
| A1 | 5 个接口字段与 PRD §15.3 完全一致 | `test_api_json.py` 逐字段断言 |
| A2 | 列表不返回完整 `input`，只给 `input_preview`（≤80 字） | 断言 `input` 不在响应中、preview 长度 |
| A3 | `POST /api/runs` 返回 201 与 `run_id`，并真的建出 run | 断言库中 run 存在且 `mode` 正确 |
| A4 | 6 个契约错误码 + `invalid_body` 均返回统一错误体 | 每码一条用例 |
| A5 | 进行中 `pass_rate` 为 `null`，结束后为数字 | 手动建 run 后分别断言 |
| A6 | 既有 HTML 路由零回归 | 平台套件 + 旧套件全绿 |
| A7 | `ruff check test_platform` 零告警 | 命令退出码 0 |

## 4. 任务

| T | 内容 | 改动文件 | 依赖 | 该任务验收 |
|---|---|---|---|---|
| T1 | 新增接口模块：5 个路由 + `ApiError` + 字段映射 | `test_platform/api.py`（新增） | — | 导入无循环、ruff 通过 |
| T2 | 进度接口补字段 | `test_platform/services/runs.py` | T1 | 单测断言 `finished/pass_rate/p0_failed/current_case` |
| T3 | 注册路由与统一错误体（含 API 路径 404/500 带 `code`） | `test_platform/app.py` | T1 | `curl` 或 TestClient 得到统一 JSON |
| T4 | 接口测试（正常 + 7 个错误码 + 字段契约） | `test_platform/tests/test_api_json.py`（新增） | T1–T3 | `pytest test_platform/tests -q` 全绿 |
| T5 | PRD 补 `invalid_body` 错误码；跑全量回归 | `PRD-test-platform.md` | T4 | 平台套件 + 旧套件 + ruff 全绿 |

## 5. 证据

| 日期 | 任务 | 命令 | 结果摘要 |
|---|---|---|---|
| 2026-12-22 | T1 | `.venv/bin/ruff check test_platform` | All checks passed |
| 2026-12-22 | T2/T4 | `.venv/bin/pytest test_platform/tests -q` | 113 passed（新增 20 条接口用例） |
| 2026-12-22 | T4 | `pytest ... --cov=test_platform --cov-fail-under=80` | 覆盖率 90.44%，门禁通过 |
| 2026-12-22 | T5 | `.venv/bin/pytest tests -q` | 104 passed, 1 skipped（既有套件零回归） |
| 2026-12-22 | T5 | 临时库起 8093 实例 + curl | 5 接口全部返回契约字段；`POST /api/runs` 201 → 执行器真实跑完 → 进度 `passed/pass_rate=100`；6 个错误码均返回 `{error,code}`；`/cases` 仍为 `text/html` |

## 6. 偏差

| 项 | 规格 | 实际 | 原因 |
|---|---|---|---|
| `kinds` 语义 | PRD 示例写 `["kinds": ["ok"]]` | 全部一致时返回空数组，逐项看 `diffs[].kind` | `kinds` 是问题类型集合（沿用 Web 端既有语义）；已修正 PRD §15.3 示例与说明，**未改代码语义**，避免两端不一致 |
| `invalid_body` | PRD 错误码表未列 | 新增 400 `invalid_body` | 非法 JSON / 缺 `case_ids` 需要可区分的码，否则客户端只能显示"参数错误"；已补进 PRD §15.3 |
| API 兜底 404 文案 | 契约要求中文三段式 | Starlette 默认返回英文 `Not Found` | 在异常处理器内本地化为「接口不存在：…」，并补测试断言 |
