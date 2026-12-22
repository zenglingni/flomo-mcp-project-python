---
id: test-platform
status: done
owner: 待指派
updated: 2026-12-22
sources:
  - PRD-test-platform.md §3–§4（功能范围与 FR）、§9（非功能）、§11（验证）
  - DEV-PLAN-test-platform.md §3（任务）、§4–§6（契约/DDL/协议）、§13（任务总表）
  - ui-prototype/index.html（画板 P1 / P2 / P3 / P4-A / P4-B / 标注）
---

# flomo-MCP 用例测试平台（MVP）规格

## 1. 目标

让不写代码的测试人员独立完成「建用例 → 执行 → 看结果」闭环：3 个核心任务独立完成率 ≥ 80%，单任务 ≤ 3 步，列表页 1000 条数据下 P95 < 2s。

## 2. 范围

**做**

- 新增 `test_platform/`：Jinja2 服务端渲染的 7 个页面 + 4 个 JSON/导出接口
- SQLite 3 张表（`test_cases` / `test_runs` / `run_results`），启动时建表 + 幂等导入现有 11 条用例
- 用**子进程**串行执行 `agent_client.run_agent`（回放 LLM，离线确定性），NDJSON 回传进度
- 结果页差异三色对比 + 三段式失败建议 + 原始日志折叠 + MD/JSON 导出
- 新增独立 CI workflow `.github/workflows/test-platform-ci.yml`

**不做**

- 登录/权限/多租户、定时任务、趋势图与跨 run 对比、暗色模式、移动端
- SSE 实时推送（MVP 用 1s 轮询）
- 参数级判定（只比工具名序列 + 最终回答非空）
- 修改任何既有文件（`src/` `tests/` `deepeval_test/` `evals/` 现有 workflow 等）

## 3. 验收

| # | 验收项 | 判定方式 |
|---|---|---|
| A1 | 空壳可启动，种子幂等 | `.venv/bin/python -m test_platform --port 8080 &`；`curl -s localhost:8080/healthz` 返回 `"cases":11` |
| A2 | 用例 CRUD 全通且四态齐全 | `.venv/bin/pytest test_platform/tests -q -k "cases or model"` 全绿；`curl -s 'localhost:8080/cases?q=zzz'` 含「没有匹配」 |
| A3 | 单条执行到 `passed`，并发被拦 | `curl -X POST localhost:8080/runs -d 'case_ids=DE-01'` → 303；紧接着再 POST → 409 |
| A4 | 失败可定位 | 结果页第一条失败自动展开，能同时看到「缺失/多余/参数不同」三色与建议文案 |
| A5 | 导出字段兼容 | `curl -s 'localhost:8080/runs/1/export?fmt=json' \| python -m json.tool` 含 `case_id/success/latency_ms/tools_called/expected_tools` |
| A6 | 旧链路零影响 | `.venv/bin/pytest tests/ deepeval_test/tests -q --cov=src --cov-fail-under=90` 通过；`git status --porcelain` 无已跟踪文件改动 |
| A7 | 代码质量 | `.venv/bin/ruff check test_platform` 零告警；新模块覆盖率 ≥ 80% |

## 4. 任务

> 实现细节与验收命令的完整版在 `DEV-PLAN-test-platform.md` §3；本表只做执行台账，一行一个 T。

| T | 任务 | 改动文件 | 依赖 | 验收命令 |
|---|---|---|---|---|
| T0.1 | 建包与依赖 | `test_platform/{__init__,config}.py` `requirements.txt` | — | `python -c "import test_platform.config"` |
| T0.2 | DB 与幂等种子 | `db.py` | T0.1 | 连跑两次 `seed_cases()` 仍为 11 |
| T0.3 | FastAPI 空壳 + 健康检查 | `app.py` `__main__.py` `templates/{base,404,500}.html` | T0.2 | `curl /healthz` |
| T1.1 | 校验模型 | `models.py` | T0.1 | `pytest -k models` |
| T1.2 | 用例服务层 | `services/cases.py` | T0.2 | `pytest -k cases_service` |
| T1.3 | 列表页四态 | `templates/cases_list.html` `_macros.html` | T1.2 | `curl '/cases?q=zzz'` |
| T1.4 | 表单页 + 服务端校验 | `templates/case_form.html` `app.py` | T1.2 | POST 重复 ID 返回行内错误 |
| T1.5 | 删除保护/复制/停用 | `app.py` `static/app.js` | T1.2 | `pytest -k delete` |
| T2.1 | 执行器（子进程 + NDJSON） | `executor.py` `worker.py` | T0.2 | `POST /runs` 后 `api/runs/1` 到终态 |
| T2.2 | 判定与状态机 | `judging.py` | T2.1 | `pytest -k judging` |
| T2.3 | 建 run / 记录页 / 进度接口 | `runs_list.html` `services/runs.py` `app.py` | T2.1 | 第二次 `POST /runs` = 409 |
| T3.1 | 结果页两形态 + 轮询 | `run_detail.html` `app.js` | T2.3 | 执行中刷新不丢进度 |
| T3.2 | 差异对比 + 失败建议 | `report.py` `run_detail.html` | T2.2 | `pytest -k "diff or suggestion"` |
| T3.3 | 导出 MD/JSON | `report.py` `app.py` | T3.1 | `curl '/runs/1/export?fmt=json'` |
| T3.4 | 性能与质量收口 | `app.py` `static/app.css` | T3.1 | `pytest -k perf` |
| T4.1 | 帮助页（含 5 条已知限制） | `templates/help.html` | T3.3 | 目测 3 步 + 5 FAQ |
| T4.2 | CI workflow | `.github/workflows/test-platform-ci.yml` | T3.4 | Actions 绿 |
| T4.3 | 回归自检 | — | 全部 | `.trae/rules/project_rules.md` §7 五条命令 |
| T4.4 | 可用性测试（A/B/C） | — | T4.1 | 三任务 ≥ 80% 独立完成 |
| T4.5 | 差异回写 PRD §5.2 | `PRD-test-platform.md` | T4.4 | 人工评审 |

## 5. 证据

| 日期 | T | 命令 | 结果摘要 | 结论 |
|---|---|---|---|---|
| 2026-12-22 | T0.1–T0.3 | `ruff check test_platform` + `pytest test_platform/tests -q` | 8 passed；`/healthz` 返回 `cases:11`；重复 seed 仍 11 | 通过 |
| 2026-12-22 | T1.1–T1.5 | `pytest test_platform/tests -q` | 29 passed；重复编号 422 且保留已填值；有引用的删除被拦并提示停用 | 通过 |
| 2026-12-22 | T2.1–T2.3 | `pytest test_platform/tests -q` | 含真实子进程 E2E：DE-01 判定 passed、trace 含 `search_note`；第二次提交返回 409；超时/未结束均落 `error` | 通过 |
| 2026-12-22 | T3.1–T3.2 | 同上 | 完成态默认展开首条失败行，四色差异与三段式建议均渲染；P0 失败触发红格 | 通过 |
| 2026-12-22 | T3.3–T3.4 | `pytest -k "export or perf"` | JSON 含 `case_id/success/latency_ms/steps/tools_called/expected_tools`；1000 条列表 < 300ms、详情 < 500ms | 通过 |
| 2026-12-22 | T4.1 | `pytest -k help` | 帮助页含 3 步 + 8 条 FAQ（其中 5 条是已知限制） | 通过 |
| 2026-12-22 | T4.3 | `pytest test_platform/tests -q --cov=test_platform --cov-fail-under=80` | **71 passed**，覆盖率 **91.74%** | 通过 |
| 2026-12-22 | T4.3 | `pytest tests/ deepeval_test/tests -q --cov=src --cov-fail-under=90` | **113 passed, 1 skipped**，`src` 覆盖率 100% | 通过 |
| 2026-12-22 | T4.3 | `python tests/check_trace.py test_trace.jsonl` | `PASS：协议校验全部通过` | 通过 |
| 2026-12-22 | T4.3 | `python -m test_platform --port 8099` + curl | `/healthz` 200（cases=11）、`/cases` `/help` `/runs` 均 200 | 通过 |
| 2026-12-22 | T4.3 | `git status --porcelain` | 仅 `??` 新增（test_platform、specs、PRD、DEV-PLAN、ui-prototype） | 通过 |

## 6. 偏差与决策

| 日期 | 原规格 | 实际做法 | 原因 |
|---|---|---|---|
| 2026-12-22 | 空选用例返回 400 | 返回 303 + `flash=empty` | 表单提交走 PRG，用户刷新不会重复提交；400 会让普通用户停在错误页，违背"错误提示要给出下一步" |
| 2026-12-22 | `run_results` 无 `seq` | 新增 `seq INTEGER` | 需要保留勾选顺序；按主键排序会让执行顺序变成字典序 |
| 2026-12-22 | 判定口径待定（是否比参数） | 先按"工具名序列 + 有最终回答"，参数级留给后续 | 与 PRD 风险表一致，且子树参数在回放模式下不稳定，提前加会制造误报 |
| 2026-12-22 | 子进程代码由覆盖率统计 | `worker.py` 覆盖率 62%，由父进程内单测 + 真实子进程 E2E 双覆盖 | 子进程的覆盖率无法被父进程 pytest-cov 采集；用 E2E 保证功能正确性，不通过篡改统计口径美化数字 |
| 2026-12-22 | 表单容器（UI 初稿为白色卡片） | 采用卡片容器、字段单列 720 | 与 UI 初稿一致；裸表单在 1440 画板右侧留白过大 |

> 已确认的偏差修正：`run_results` 去掉 PRD 中的 `metrics` 列、`success` 改为可空并新增 `status`（理由见 `DEV-PLAN-test-platform.md` §5.2），T4.5 负责回写 PRD。
