---
id: ci-traceability
status: done            # draft | ready | doing | done | dropped
owner: 待指派
updated: 2026-12-27
sources:
  - .github/workflows/python-ci.yml、deepeval-nightly.yml、l5-nightly.yml、redteam-nightly.yml
  - requirements.txt、requirements-dev.txt、tests/samples/、tests/redteam/
---

# 制品与版本追溯规格

## 1. 目标

每次构建（push / PR / 定时 / 手动）都额外归档一份 `traceability-{构建号}-{commit}` 制品，内含 commit、分支、构建号、依赖清单、测试与覆盖率报告、模型/Judge/样本/红队规则版本及对应指纹；并可与同分支上一次构建对比，直接指出回退属于代码、依赖、模型、Judge、样本还是规则变更，且不改变既有流水线任何行为。

## 2. 范围

**做**

- 新增 `scripts/traceability.py`：采集、指纹、对比、渲染清单；
- 新增 `tests/test_traceability.py`：8 个纯函数用例；
- 新增复合动作 `.github/actions/traceability/action.yml`：下载制品 → 归档 → 上传（90 天）；
- 四条流水线各自追加独立 `traceability` 作业（`if: always()`），既有作业零改动；
- `.gitignore` 忽略本地 `traceability/`。

**不做**

- 不改既有作业的步骤、`if`、`needs`、触发条件与产物；
- 不重跑测试、不改覆盖率生成方式（覆盖率从运行日志的 `TOTAL` 行解析）；
- 不把元数据提交回仓库（避免机器人提交污染历史），持久化依赖 Actions artifact。

## 3. 字段与来源

| 字段 | 来源 | 缺失时 |
|---|---|---|
| commit SHA（含短 SHA） | `GITHUB_SHA` | — |
| 分支 / ref | `GITHUB_HEAD_REF` 或 `GITHUB_REF_NAME` / `GITHUB_REF` | `unknown` |
| 构建号 / 运行 ID / 事件 | `GITHUB_RUN_NUMBER` / `GITHUB_RUN_ID` / `GITHUB_EVENT_NAME` | — |
| 依赖清单 | `requirements.txt`、`requirements-dev.txt`、`alumni-miniapp/requirements.txt`（复制 + sha256）；附加 `pip --dry-run --report` 解析结果 | 仅归档声明文件 |
| 测试报告 | 下载 `junit-report`、`deepeval-report`、`l5-quality-report`、`redteam-hijack-report(-nightly)` | 记录 0 个文件 |
| 覆盖率 | 运行日志 `TOTAL … NN%`，摘录写 `coverage/coverage-summary.txt` | 「未获取」 |
| 模型版本 | `vars.DEEPSEEK_MODEL`（默认 `deepseek-chat`）+ `DEEPSEEK_BASE_URL` + SDK 名 | 默认值 |
| Judge 版本 | `requirements-dev.txt` 里 `deepeval` 声明 + 判分模型 `LLM_JUDGE_MODEL` + 判分源码指纹 | 「未声明」 |
| 评测样本版本 | `tests/samples/**/*.json` 联合指纹 + 文件数 | 指纹为空 |
| 红队规则版本 | `tests/redteam/**` + `.github/actions/redteam-hijack/action.yml` 联合指纹 + 文件数 | 指纹为空 |

指纹统一用「仓库相对路径 + 文件内容」计算，避免不同 runner 的检出路径导致同一份代码指纹不同。

## 4. 检索与对比

- 检索维度：产物名含构建号与完整 commit；`metadata.json` 内可直接按 `build.run_number`、`git.commit`、`git.branch` 过滤；
- 对比：拉取同分支最近一次 `traceability-*` 制品，逐维度比较 `fingerprints`，输出 `diff.json` 与清单表（代码 / 依赖 / 模型 / Judge / 样本 / 规则）；
- 结论口径：哪个维度 `changed=true` 就是该维度发生了变更；多个维度同时变化时按「代码 → 依赖 → 模型 → Judge → 样本 → 规则」顺序全部列出，不替用户下因果结论。

## 5. 容错

- 脚本恒 `exit 0`；API 401/404、制品缺失、pip 解析失败只输出 `::warning::`；
- 复合动作内所有采集/下载步骤 `continue-on-error: true`，上传步骤 `if: always()`；
- 作业仅申请 `actions: read` 与 `contents: read`，无写权限。

## 6. 任务

| T | 任务 | 改动文件 | 验收 |
|---|---|---|---|
| T1 | 采集/对比脚本与单测 | `scripts/traceability.py`、`tests/test_traceability.py` | A1–A4 |
| T2 | 复合动作 + 四条流水线作业 | `.github/actions/traceability/action.yml`、四个 workflow、`.gitignore` | A5–A7 |

## 7. 验收

| # | 验收项 | 判定方式 |
|---|---|---|
| A1 | 单测通过 | `pytest tests/test_traceability.py -q` → 8 passed |
| A2 | 指纹可判别 | 同内容同指纹；改一个字节即变化；绝对路径不参与指纹 |
| A3 | 六维归类 | `categorize` 对代码/依赖/模型/Judge/样本/规则逐一给出变化标记 |
| A4 | 字段齐全且可降级 | 本地运行产出 `metadata.json` 含全部字段；无 Token 时覆盖率标「未获取」且退出码 0 |
| A5 | 四场景覆盖 | push/PR（python-ci）、三个定时流水线均含 `traceability` 作业，`if: always()` |
| A6 | 零侵入 | 既有作业 `git diff` 无删除行；无新增权限以外的配置改动 |
| A7 | 回归 | `ruff` 零告警；`pytest tests/ deepeval_test/tests` 145 passed + 1 skipped，覆盖率达标 |

## 8. 证据

| 日期 | T | 命令 | 结果摘要 | 结论 |
|---|---|---|---|---|
| 2026-12-27 | T1 | `pytest tests/test_traceability.py -q`；本地 `python scripts/traceability.py` | 8 passed；本地采集：构建号 42、分支 main、commit、依赖声明 2 个、报告 1 个、模型 deepseek-flash、Judge `deepeval ==4.3.7 / deepseek-chat`、样本 6 个、红队规则 26 个；无 Token 时覆盖率「未获取」，退出码 0 | 通过 |
| 2026-12-27 | T2 | `yaml.safe_load` 四个 workflow 与 action；`git diff` 检查；`ruff` + 全量 pytest | 作业列表：python-ci 增加 `traceability`，三个 nightly 各增加一个；既有作业无删除行；145 passed + 1 skipped、ruff 零告警 | 通过（真实四场景待 CI 首跑观察） |
| 2026-12-27 | T2 修复 | CI 首跑报 `Unrecognized named-value: 'vars'`（action.yml L68/L69）；改为入参后重跑 `yaml.safe_load`（5 文件）+ 复合动作 `vars` 扫描 + `pytest tests/test_traceability.py -q` | 报错原因：composite action 的 step `env` 不支持 `vars` 上下文；action.yml 新增 `deepseek_model`/`llm_judge_model` 入参（默认 `deepseek-chat`），四个 workflow 调用处传 `${{ vars.* || 'deepseek-chat' }}`；YAML 全部可解析、复合动作内已无 `vars` 表达式、8 passed | 通过 |

## 9. 偏差与决策

| 日期 | 原规格 | 实际做法 | 原因 |
|---|---|---|---|
| 2026-12-27 | 「永久存储」 | artifact 保留 90 天（GitHub 上限），元数据同时写 Job Summary | Actions artifact 有上限，无法真永久；90 天覆盖质量回退的排查窗口，长期留存需接 Releases 或对象存储 |
| 2026-12-27 | 每条流水线各写一套采集步骤 | 复合动作 + 每条流水线一个 8 行作业 | 四处复制会漂移；复合动作只在调用处出现一次 |
| 2026-12-27 | 每次构建重新生成覆盖率报告 | 解析运行日志的 `TOTAL` 行 | 既有 pytest 步骤不允许改动，无法追加 `--cov-report`；日志解析为零侵入方案 |
| 2026-12-27 | 指纹用绝对路径 | 改为仓库相对路径 | 不同 runner 检出路径不同，绝对路径会让同一份代码指纹不稳定，跨构建对比失效 |
| 2026-12-27 | 复合动作内直接用 `vars.DEEPSEEK_MODEL` / `vars.LLM_JUDGE_MODEL` | 改为声明 `deepseek_model`/`llm_judge_model` 入参，由调用方 workflow 传入 `vars`，动作内兜底 `deepseek-chat` | composite action 元数据只允许 `github`/`env`/`inputs`/`steps` 等上下文，使用 `vars` 会让整个 workflow 模板校验失败（作业根本无法启动） |
