---
id: ci-concurrency
status: done            # draft | ready | doing | done | dropped
owner: 待指派
updated: 2026-12-27
sources:
  - .github/workflows/python-ci.yml（push main / tags v* / PR / dispatch）
  - .github/workflows/{deepeval,l5,redteam}-nightly.yml（schedule + dispatch）
---

# 并发控制规格

## 1. 目标

同一工作流、同一分支的新运行启动时取消旧运行，消除快速连推导致的任务堆积；标签发布、手动触发、定时任务既不取消别人，也不会被取消；被取消的运行不留下半成品污染后续构建。

## 2. 配置

```yaml
concurrency:
  group: "${{ github.workflow }}-${{ github.ref }}-${{ (github.event_name == 'push' && !startsWith(github.ref, 'refs/tags/') || github.event_name == 'pull_request') && 'branch' || format('{0}-{1}', github.event_name, github.run_id) }}"
  cancel-in-progress: "${{ (github.event_name == 'push' && !startsWith(github.ref, 'refs/tags/') || github.event_name == 'pull_request') }}"
```

比标准写法多两层守卫：

1. `group` 分支场景固定后缀 `branch`（同分支/同 PR 共享一组）；其它事件追加 `run_id`，组名唯一；
2. `cancel-in-progress` 只在分支推送与 PR 为 `true`，标签/手动/定时恒 `false`。

## 3. 场景矩阵

| 触发 | group 后缀 | cancel-in-progress | 结果 |
|---|:---:|:---:|---|
| push `main` | `branch` | true | 新推送取消同分支旧运行 |
| pull_request | `branch` | true | 同一 PR 的新提交取消旧运行 |
| push tag `v1.0.0` | `push-<run_id>` | false | 不取消、也不会被分支运行取消 |
| workflow_dispatch | `workflow_dispatch-<run_id>` | false | 每次独立执行，可并发 |
| schedule | `schedule-<run_id>` | false | 定时任务互不干扰，也不被推送取消 |

## 4. 被取消任务的清理方案

本仓库流水线在取消时可能留下的状态只有四类，逐类处理：

| 状态 | 取消时会发生什么 | 处置 |
|---|---|---|
| 运行内文件（`reports/`、`deepeval-report/`、`traceability/`、`notification/`） | 可能留下 0 字节或 `.tmp` 半成品 | `Cleanup after cancellation`（`if: always() && cancelled()`）调用 `scripts/cancel_cleanup.py`，只删 0 字节与 `.tmp/.partial`，非空报告不动 |
| Actions artifact | 上传未开始则无制品；已上传由服务端保证原子性 | 上传步骤均为 `if: always()` + `if-no-files-found: warn/ignore`，缺产物只告警 |
| pip 缓存（actions/cache） | 取消时 post 步骤不保存，缓存不更新 | 缓存键含依赖哈希，旧条目仍完整可用，不会写入半份缓存 |
| 外部副作用 | 仅 webhook 通知、GitHub API 只读调用 | 通知只在 `failure()` 触发（取消不算失败），API 全为 GET |
| 测试数据库 / 持久化文件 | 无：校友模块测试用 `tmp_path`，CI 不写仓库 | 无需额外处理；runner 销毁即回收 |
| HIL / 台架设备 | 当前仓库没有 HIL 作业 | 若后续接入：HIL 必须独立 workflow，且 `cancel-in-progress: false`，并在 `if: always() && cancelled()` 步骤里做设备复位（断电、CAN 关闭、台架归位），避免取消后设备停在注入态 |

## 5. 验证步骤

1. **同分支连推**：在分支上连续两次 push（间隔小于一次运行时长）→ 第一次运行显示 `Cancelled`，第二次正常执行；Actions 页面取消原因显示 `concurrency`。
2. **无残留**：被取消的运行里出现 `Cleanup after cancellation` 步骤日志；`Upload` 类步骤未产出 0 字节制品。
3. **标签发布不受影响**：`git tag v0.0.1 && git push origin v0.0.1` → 组名带 `push-<run_id>`，同一分支正在运行的任务**不会**被取消。
4. **手动触发不受影响**：`gh workflow run python-ci.yml --ref main` 两次并发 → 两次都执行，互不取消。
5. **定时任务不受影响**：夜间任务运行期间向 main 推送 → 夜间运行继续，不被取消。
6. **原有结果一致**：正常 push 的测试结论、制品、Summary 与改动前一致（增量测试与追溯归档均在原作业之外）。

## 6. 任务

| T | 任务 | 改动文件 | 验收 |
|---|---|---|---|
| T1 | 四条流水线加并发控制 | 四个 workflow | A1–A3 |
| T2 | 取消收尾脚本与接入 | `scripts/cancel_cleanup.py`、`python-ci.yml`、`traceability/action.yml` | A4–A5 |
| T3 | 静态校验与单测 | `tests/test_concurrency.py` | A6–A7 |

## 7. 验收

| # | 验收项 | 判定方式 |
|---|---|---|
| A1 | 配置齐全 | 四条流水线均含 concurrency 且带 tag/run_id 守卫 |
| A2 | 触发条件未变 | `branches: [ "main" ]`、`tags: [ "v*" ]`、`pull_request`、`workflow_dispatch`、`schedule/cron` 全部保留 |
| A3 | 分支语义 | push(main)/PR 组名后缀 `branch`，其余带 run_id |
| A4 | 收尾只删半成品 | 0 字节与 `.tmp/.partial` 被删，非空 `junit.xml` 保留 |
| A5 | 收尾幂等 | 连续两次执行不报错，第二次零删除 |
| A6 | 单测 | `pytest tests/test_concurrency.py -q` → 5 passed |
| A7 | 回归 | `ruff` 零告警；全量 150 passed + 1 skipped，覆盖率达标 |

## 8. 证据

| 日期 | T | 命令 | 结果摘要 | 结论 |
|---|---|---|---|---|
| 2026-12-27 | T1 | `yaml.safe_load` 四条 workflow | `cancel-in-progress` 表达式一致，均为分支/PR 才为 true；触发条件原文保留 | 通过 |
| 2026-12-27 | T2 | 本地执行 `python scripts/cancel_cleanup.py` | 无产物目录时输出「无半成品文件需要清理」，退出码 0 | 通过 |
| 2026-12-27 | T3 | `ruff check scripts tests/test_concurrency.py`；`pytest tests/test_concurrency.py`；全量 | 5 passed；150 passed + 1 skipped；ruff 零告警 | 通过（真实取消行为待 CI 观察） |

## 9. 偏差与决策

| 日期 | 原规格 | 实际做法 | 原因 |
|---|---|---|---|
| 2026-12-27 | 标准 `group: workflow-ref` + `cancel-in-progress: true` | group 增加事件后缀，`cancel-in-progress` 改为条件表达式 | 标准写法会让「定时任务与分支推送」落入同一组：推送会取消正在跑的夜间任务，违反「不影响定时任务」 |
| 2026-12-27 | 仅要求并发配置 | 额外增加取消收尾步骤与脚本 | 要求 4 明确提到被取消任务的资源清理；仅靠配置无法清理半成品文件 |
| 2026-12-27 | — | 三条夜间流水线也加同款配置（分组带 run_id，实际为「不取消」） | 统一策略，避免以后给夜间流水线加 push 触发时再次忘记守卫 |
