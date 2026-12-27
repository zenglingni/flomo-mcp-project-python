---
id: ci-junit-trends
status: done            # draft | ready | doing | done | dropped
owner: 待指派
updated: 2026-12-27
sources:
  - .github/workflows/python-ci.yml（既有 build-and-test 作业）
  - specs/ci-missing-key/spec.md（CI 配置变更的同类处理方式）
---

# CI 测试报告与趋势集成规格

## 1. 目标

在 `python-ci.yml` 的测试作业**末尾追加**步骤，产出标准 JUnit XML、在 Job Summary 展示本次结果与近若干次运行的「成功率 / 执行时长 / 用例通过率」趋势，并按保留策略上传制品；既有步骤、触发条件、作业依赖与产物一律不改。

## 2. 范围

**做**

- 追加步骤：生成 JUnit（重跑一次测试套件并写 `reports/junit.xml`）、趋势汇总（`.github/scripts/test_report.py`）、上传 `junit-report`（14 天）与 `junit-history`（30 天）；
- 新增脚本 `.github/scripts/test_report.py`：解析 JUnit、读取历史制品、调用 GitHub REST 拉取最近运行、渲染 Job Summary；
- 追加步骤全部 `if: always()` + `continue-on-error: true`，不改变作业结论。

**不做**

- 不修改、删除、重排既有任何 step（含 lint / pytest / trace / deepeval / L5 / 上传）；
- 不改 `on:` 触发条件、`jobs` 结构、`needs` 依赖、既有 artifact 名称与保留策略；
- 不引入第三方 Action 或新的 Python 依赖（脚本只用标准库）；
- 不把测试历史提交进仓库（只走 artifact）。

## 3. 验收

| # | 验收项 | 判定方式 |
|---|---|---|
| A1 | JUnit 可生成 | 本地 `pytest tests/ deepeval_test/tests -q --junitxml=reports/junit.xml` 生成合法 XML，`xml.etree` 可解析出用例数 |
| A2 | 无 Token 可降级 | `env -u GITHUB_TOKEN python .github/scripts/test_report.py` 退出码 0，summary 含「本次运行」且提示趋势跳过 |
| A3 | API 不可达可降级 | `GITHUB_TOKEN=x GITHUB_API_URL=http://127.0.0.1:1 python ...` 退出码 0，只打印告警 |
| A4 | 既有流水线零改动 | `git diff` 中 `python-ci.yml` 只有新增行（`-` 行数为 0），既有步骤文本逐字未变 |
| A5 | YAML 合法 | `yaml.safe_load` 解析通过 |
| A6 | 回归 | `ruff check src tests deepeval_test` + 全量 pytest 全绿 |

## 4. 任务

| T | 任务 | 改动文件 | 验收命令 |
|---|---|---|---|
| T1 | 报告脚本 | `.github/scripts/test_report.py`（新增） | A2、A3 |
| T2 | 追加流水线步骤 | `.github/workflows/python-ci.yml`（仅末尾追加） | A1、A4、A5、A6 |

## 5. 证据

| 日期 | T | 命令 | 结果摘要 | 结论 |
|---|---|---|---|---|
| 2026-12-27 | T1 | `pytest tests/ deepeval_test/tests -q --junitxml=reports/junit.xml`；`env -u GITHUB_TOKEN python .github/scripts/test_report.py`；`GITHUB_TOKEN=x GITHUB_API_URL=http://127.0.0.1:1 python ...`；`ruff check .github/scripts` | JUnit 生成成功（114 用例，root=testsuites）；无 Token 时退出码 0、summary 含本次统计与历史跳过提示；API 不可达时退出码 0、仅两条 warning；ruff 零告警；`reports/history.json` 正确写入 1 条 | 通过 |
| 2026-12-27 | T2 | `git diff -U0 -- .github/workflows/python-ci.yml`（过滤删除行）；`yaml.safe_load`；`ruff check src tests deepeval_test`；`pytest ... --cov-fail-under=90` | 删除行数 0（既有步骤逐字未变，仅末尾追加 4 个步骤）；YAML 可解析；ruff 零告警；113 passed + 1 skipped、`src` 覆盖率达标 | 通过（真实 CI 首跑待观察） |

## 6. 偏差与决策

| 日期 | 原规格 | 实际做法 | 原因 |
|---|---|---|---|
| 2026-12-27 | 复用既有 pytest 执行结果 | 追加步骤内重跑一次测试套件（不带覆盖率） | 「不得修改既有步骤」优先；`--junitxml` 只能在执行时产生，重跑是无侵入前提下唯一的获取方式，代价是测试耗时约翻倍 |
