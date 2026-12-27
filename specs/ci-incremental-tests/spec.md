---
id: ci-incremental-tests
status: done            # draft | ready | doing | done | dropped
owner: 待指派
updated: 2026-12-27
sources:
  - .github/workflows/python-ci.yml（build-and-test / redteam-hijack）
  - specs/ci-cache/spec.md、specs/ci-junit-trends/spec.md（同一条流水线的既有约束）
---

# 智能增量测试规格

## 1. 目标

流水线触发时先按 `git diff` 归类变更文件，再决定「核心回归 / 评测门禁 / 校友模块测试 / 红队扫描」是否执行；仅文档变更时跳过全部业务测试，拿不到 diff、标签发布或依赖清单变更时自动兜底全量，且可通过 `workflow_dispatch` 的 `force_full` 强制全量。

## 2. 范围

**做**

- 新增 `scripts/change_scope.py`：路径归类（纯函数）+ 执行决策（纯函数）+ 输出 `$GITHUB_OUTPUT` 与 Job Summary；
- 新增 `tests/test_change_scope.py`：14 个用例覆盖各变更场景；
- `python-ci.yml`：新增 `Detect change scope` 步骤与 job 级 outputs；给测试类步骤加 `if` 条件；新增校友模块条件步骤；`redteam-hijack` 增加 `if`；
- 触发场景补齐：`push`（main + `v*` 标签）、`pull_request`、`workflow_dispatch.force_full`。

**不做**

- 不改任何测试命令、门禁阈值、覆盖率阈值与测试内容本身；
- 不删除既有步骤，不改变步骤顺序与 `needs` 依赖；
- 不为其余产品（test_platform、ios/android、langfuse 等）新增 CI 覆盖，只在日志中标注「无覆盖」；
- 不在增量判断里使用人工维护的映射表文件（规则集中在脚本常量里，避免两处事实源）。

## 3. 变更分类与执行映射

| 变更路径 | 分类 | 触发 |
|---|---|---|
| `*.md`、`docs/`、`specs/`、`notes/`、图片、LICENSE | docs | 全部跳过（仅记录日志） |
| `src/`、`tests/`、`.github/`、`scripts/`、根配置 | core | 核心回归 + 评测门禁 |
| `deepeval_test/`、`evals/`、`tests/samples/` | deepeval | 评测资产校验 + 用例有效性 + 核心套件 |
| `src/security.py`、`tests/redteam/`、`.github/actions/redteam-hijack/` | security | 上述 + 红队扫描/渗透 |
| `alumni-miniapp/alumni_miniapp/`、`miniprogram/`、其 requirements | alumni | 仅校友模块测试 |
| `requirements*.txt`、`pyproject.toml`、`pytest.ini`、`ruff.toml` | core | **全量兜底** |
| 无法获取 diff / 标签发布 / `force_full` | — | **全量兜底** |

## 4. 任务

| T | 任务 | 改动文件 | 验收命令 |
|---|---|---|---|
| T1 | 变更归类与决策脚本 + 单测 | `scripts/change_scope.py`、`tests/test_change_scope.py` | A1–A4 |
| T2 | 流水线按范围执行 | `.github/workflows/python-ci.yml` | A5–A8 |

## 5. 验收

| # | 验收项 | 判定方式 |
|---|---|---|
| A1 | 单测覆盖各场景 | `pytest tests/test_change_scope.py -q` 全绿（≥14 用例） |
| A2 | 仅文档不跑测试 | 模拟 `--files README.md specs/a.md` → `docs_only=true`，四个 run_* / security 全 false |
| A3 | src 触发核心回归 | `--files src/agent_client.py` → `run_core=true`、`run_deepeval=true` |
| A4 | 安全路径触发红队 | `--files src/security.py` → `security=true` |
| A5 | 校友模块独立执行 | `--files alumni-miniapp/alumni_miniapp/feed.py` → `run_alumni=true`、其余 false |
| A6 | 全量入口可用 | `--force-full true` 与标签/diff 未知均 `full=true`，四个开关全 true |
| A7 | 依赖变更兜底 | `--files requirements-dev.txt` → `full=true` |
| A8 | 流水线兼容 | YAML 可解析；既有步骤仅新增 `if`，命令未改；`redteam-hijack` 仅在 `security=true` 执行 |

## 6. 证据

| 日期 | T | 命令 | 结果摘要 | 结论 |
|---|---|---|---|---|
| 2026-12-27 | T1 | `pytest tests/test_change_scope.py -q`；`ruff check ... scripts`；`python scripts/change_scope.py --files ...` 九种场景 | 14 passed；场景实测：仅文档 → `docs_only=true` 且四开关全 false；`src/` → core+evalue；`deepeval_test/` → 评测门禁；`src/security.py` → `security=true`；校友模块 → 仅 `run_alumni=true`；`requirements-dev.txt` → `full=true`；`--force-full true`、标签、diff 未知 → 全量；无覆盖路径 → 四个开关全 false | 通过 |
| 2026-12-27 | T2 | `yaml.safe_load`；`git diff` 检查删除行；`ruff check src tests deepeval_test scripts`；`pytest tests/ deepeval_test/tests --cov-fail-under=90` | YAML 可解析，`redteam-hijack.if = needs.build-and-test.outputs.security == 'true'`；删除行仅 4 处 `if: always()`（改为 `always() && run_core`）与 1 行注释，测试命令零改动；127 passed + 1 skipped、覆盖率达标、ruff 零告警 | 通过（真实触发场景待 CI 首跑观察） |

## 7. 偏差与决策

| 日期 | 原规格 | 实际做法 | 原因 |
|---|---|---|---|
| 2026-12-27 | 用独立 detect job 产出版本 | 在 `build-and-test` 首个步骤内判定，经 job outputs 传给 redteam | 不新增 job、不改 `needs` 图，依赖关系与执行顺序保持原样 |
| 2026-12-27 | 标签发布沿用现有触发 | 新增 `push.tags: v*` 并按全量执行 | 原流水线不含标签触发；发布场景必须跑全量，且不能在增量逻辑里被误判为跳过 |
| 2026-12-27 | 评测变更只跑资产校验 | 同时跑核心套件与评测门禁 | `deepeval_test/tests` 属于 pytest 矩阵的一部分，拆开会改变既有覆盖口径 |
