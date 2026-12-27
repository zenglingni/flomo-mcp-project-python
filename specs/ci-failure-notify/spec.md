---
id: ci-failure-notify
status: done            # draft | ready | doing | done | dropped
owner: 待指派
updated: 2026-12-27
sources:
  - .github/workflows/python-ci.yml（build-and-test / redteam-hijack）
  - requirements-dev.txt、reports/junit.xml（失败数与覆盖率的输入）
---

# 构建失败通知规格

## 1. 目标

新增独立作业 `notify-on-failure`，仅在任意上游作业失败时执行一次，产出包含分支、commit、作者、失败阶段、失败用例数、覆盖率、报告链接、缺陷单链接、完整日志与 Traceback 的通知，并通过 webhook / Job Summary / artifact 三处送达；成功运行不产生通知，既有流水线行为不变。

## 2. 范围

**做**

- 新增 `scripts/failure_notify.py`：Jobs API 定位失败 step、日志 API 取完整日志与覆盖率、JUnit 取失败用例数、生成缺陷链接与通知正文；
- 新增 `tests/test_failure_notify.py`：10 个纯函数用例；
- `python-ci.yml` 末尾新增 `notify-on-failure` 作业（`needs: [build-and-test, redteam-hijack]`，`if: always() && failure()`，`permissions: actions: read`）；
- `.gitignore` 忽略本地通知产物 `notification/`。

**不做**

- 不修改任何既有作业的步骤、`if`、`needs`、触发条件与产物；
- 不在通知作业里重跑测试，不写仓库、不改运行结论（脚本恒 `exit 0`，发送失败仅告警）；
- 不引入第三方 Action（仅 `checkout` / `download-artifact` / `upload-artifact` 官方动作）。

## 3. 通知字段与来源

| 字段 | 来源 | 缺失时 |
|---|---|---|
| 分支 | `GITHUB_HEAD_REF`（PR）或 `GITHUB_REF_NAME` | `unknown` |
| commit | `GITHUB_SHA`（正文显示前 12 位） | — |
| 提交作者 | `git log -1 --format=%an <%ae>`，附 `GITHUB_ACTOR` 触发者 | 回退触发者 |
| 失败阶段 | `/actions/runs/{id}/jobs` 中 `conclusion=failure` 的作业与 step | 「未获取」 |
| 失败用例数 | `junit-report` 制品 XML 的 failures+errors；无制品时解析日志 `N failed` | 0 / 「未生成」 |
| 覆盖率 | 日志中 `TOTAL ... NN%` 行 | 「未获取」 |
| 测试报告链接 | `{run_url}#artifacts` | 空 |
| 缺陷单链接 | 变量 `DEFECT_TRACKER_URL`（支持 `{title}`、`{run_url}`），否则预填内容的 GitHub 建单页 | 「未配置缺陷系统」 |
| 执行日志 | 日志 zip 全量落盘 `notification/run-logs/`；失败 step 末 120 行进正文 | 「未获取日志」 |
| Traceback | 日志中最后一个 `Traceback (most recent call last):` 块（≤4000 字符） | 省略该段 |

送达方式：`NOTIFY_WEBHOOK_URL`（`NOTIFY_WEBHOOK_TYPE` 支持 text / dingtalk / feishu）+ Job Summary + artifact `failure-notification`（保留 7 天）。

## 4. 任务

| T | 任务 | 改动文件 | 验收命令 |
|---|---|---|---|
| T1 | 通知脚本与单测 | `scripts/failure_notify.py`、`tests/test_failure_notify.py` | A1–A4 |
| T2 | 独立通知作业 | `.github/workflows/python-ci.yml`、`.gitignore` | A5–A7 |

## 5. 验收

| # | 验收项 | 判定方式 |
|---|---|---|
| A1 | 解析正确 | `pytest tests/test_failure_notify.py -q` 全绿（10 用例） |
| A2 | 字段齐全 | `render_markdown` 断言包含分支、commit、作者、失败阶段、失败数、覆盖率、报告链接、缺陷链接、Traceback |
| A3 | 失败计数 | JUnit 2 failures + 1 error → `failed=3, total=10`；无 JUnit 时回退日志 `3 failed` |
| A4 | 通知可达 + 降级 | 本地起 HTTP 服务，脚本 POST 返回 200；无 Token 时失败阶段/覆盖率标「未获取」且退出码 0 |
| A5 | 仅失败触发 | 作业 `if: always() && failure()`；成功运行时该作业 skipped |
| A6 | 零侵入 | `git diff` 中既有作业无逻辑改动（仅文件末尾新增作业）；`needs` 图仅新增一条 |
| A7 | 回归 | `ruff check src tests deepeval_test scripts` + 全量 pytest（137 passed） |

## 6. 证据

| 日期 | T | 命令 | 结果摘要 | 结论 |
|---|---|---|---|---|
| 2026-12-27 | T1 | `pytest tests/test_failure_notify.py -q`；`ruff check scripts tests/test_failure_notify.py`；本地 webhook 端到端 | 10 passed；ruff 零告警。端到端：伪 JUnit（2 failure + 1 error / 共 10）→ 正文「测试失败用例：3 个（共 10 个）」；webhook 收到 `{"text": ...}` 且 HTTP 200；Job Summary 落盘；无 Token 时失败阶段/覆盖率标「未获取」，退出码 0；commit 作者取自 git | 通过 |
| 2026-12-27 | T2 | `yaml.safe_load`；`git diff` 检查；`ruff` + 全量 pytest | 作业列表新增 `notify-on-failure`，`if: always() && failure()`、`needs: [build-and-test, redteam-hijack]`；既有作业步骤数与命令未变；137 passed + 1 skipped、覆盖率达标、ruff 零告警 | 通过（真实成功/失败触发待 CI 观察） |

## 7. 偏差与决策

| 日期 | 原规格 | 实际做法 | 原因 |
|---|---|---|---|
| 2026-12-27 | 严格 `if: failure()` | `if: always() && failure()` | `build-and-test` 失败时 `redteam-hijack` 必然被跳过，GitHub 默认会连带跳过依赖它的作业；保留 `failure()` 为唯一判定条件，`always()` 只为解除这层短路，否则最常见的「测试失败」场景反而收不到通知 |
| 2026-12-27 | 通知正文包含完整日志 | 正文放失败 step 末 120 行 + Traceback；完整日志落盘进 artifact 并在正文给出位置 | webhook 有体积上限，直接把几十 MB 日志塞进正文会发送失败；artifact 中的 `run-logs/` 才是「完整日志」 |
| 2026-12-27 | 缺陷单链接 | 优先仓库变量 `DEFECT_TRACKER_URL` 模板，未配置回退 GitHub 预填建单链接 | 仓库未接入 Jira 等缺陷系统，预填链接可直接落到 issue，且可通过变量零代码切换 |
