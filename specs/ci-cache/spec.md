---
id: ci-cache
status: done            # draft | ready | doing | done | dropped
owner: 待指派
updated: 2026-12-27
sources:
  - .github/workflows/python-ci.yml（build-and-test / redteam-hijack 两个作业）
  - requirements.txt、requirements-dev.txt（缓存键的哈希输入）
---

# CI 测试资源缓存规格

## 1. 目标

两个作业都在安装依赖前用官方 `actions/cache` 恢复/回填 pip 下载缓存；键由「OS + Python 版本 + 依赖清单哈希」组成，未命中时自动走正常联网安装，且缓存内容严格排除运行期状态，不改变任何测试结果。

## 2. 范围

**做**

- `build-and-test` 与 `redteam-hijack` 各新增 3 个步骤：`Cache pip downloads`（actions/cache@v4）、`Log pip cache status`（命中/未命中分支日志）、保留原 `Install dependencies` 不变；
- 移除 `setup-python` 的 `cache: 'pip'` 内置缓存，改为显式 `actions/cache`，避免同一路径（`~/.cache/pip`）产生两份缓存条目；
- 新增 `id: setup-python` 以便键里引用真实解释器版本。

**不做**

- 不缓存任何运行期产物：`.env`、`*.db`、`reports/`、`deepeval-report/`、`test_trace.jsonl`、`.pytest_cache/`、`.deepeval/`、`evalscope-report/work/`；
- 不缓存 `tests/samples/`、`evals/` 等**版本库内**的样本与数据集（缓存只会引入陈旧数据风险，且本来无需下载）；
- 不改测试步骤、门禁阈值、触发条件、`needs` 依赖与既有制品上传。

## 3. 键与排除规则

| 维度 | 取值 | 作用 |
|---|---|---|
| 平台 | `runner.os` | 不同系统 wheel 不通用 |
| 解释器 | `steps.setup-python.outputs.python-version` | 避免跨 Python 版本复用 |
| 依赖版本 | `hashFiles('requirements.txt','requirements-dev.txt')` | 依赖变更即换键 |
| 前缀回退 | `restore-keys: pip-{os}-py{ver}-` | 依赖小改时部分命中 |

```text
key = pip-{runner.os}-py{python-version}-{hash(requirements.txt + requirements-dev.txt)}
path = ~/.cache/pip          # 仅 pip 的 HTTP 下载缓存
```

| 明确排除 | 原因 |
|---|---|
| `.env` / 任何密钥文件 | 敏感凭证不得进入缓存 |
| `*.db` / `test_trace.jsonl` | 未重置的测试库与中间产物会污染后续任务 |
| `reports/`、`deepeval-report/`、`l5-report.json` | 每次运行都应重新生成，缓存会导致结论失真 |
| `.pytest_cache/`、`.deepeval/`、`evalscope-report/work/` | 临时状态与结果缓存，命中会造成测试结果不一致 |

## 4. 任务

| T | 任务 | 改动文件 | 验收命令 |
|---|---|---|---|
| T1 | 两个作业接入 actions/cache 与命中日志 | `.github/workflows/python-ci.yml` | A1–A6 |
| T2 | 回归与文档留痕 | 本文件 | A7 |

## 5. 验收

| # | 验收项 | 判定方式 |
|---|---|---|
| A1 | 缓存步骤存在且仅两处 | `grep -c "uses: actions/cache@v4" .github/workflows/python-ci.yml` = 2 |
| A2 | 缓存路径唯一且安全 | `grep -A3 "uses: actions/cache@v4"` 中 `path:` 只有 `~/.cache/pip` |
| A3 | 键含三维 | 键字符串同时包含 `runner.os`、`python-version`、`hashFiles('requirements.txt', 'requirements-dev.txt')` |
| A4 | YAML 合法 | `yaml.safe_load` 通过 |
| A5 | 未命中可回退 | `Install dependencies` 仍是独立的 `pip install -r requirements-dev.txt`，缓存缺失不影响安装 |
| A6 | 日志可查 | `Log pip cache status` 打印 `cache-hit` 并分「命中/未命中」两种 `::notice::` |
| A7 | 回归不受影响 | `ruff check src tests deepeval_test` + 全量 pytest 仍全绿 |

## 6. 证据

| 日期 | T | 命令 | 结果摘要 | 结论 |
|---|---|---|---|---|
| 2026-12-27 | T1 | `yaml.safe_load` + `grep -c "uses: actions/cache@v4"` + `grep -A4 ... path:` + `grep -n "key: pip-"` | 两个作业各 2 个缓存相关步骤；`actions/cache@v4` 恰好 2 处，`path` 均为 `~/.cache/pip`；键含 `runner.os`、`python-version`、`hashFiles('requirements.txt','requirements-dev.txt')`；YAML 可解析；`cache: 'pip'` 已移除；`pip install -r requirements-dev.txt` 仍独立存在 | 通过 |
| 2026-12-27 | T2 | `ruff check src tests deepeval_test`；`pytest tests/ deepeval_test/tests -q --cov-fail-under=90` | ruff 零告警；113 passed + 1 skipped，`src` 覆盖率达标 | 通过（CI 侧二次运行命中验证待真实流水线） |

## 7. 偏差与决策

| 日期 | 原规格 | 实际做法 | 原因 |
|---|---|---|---|
| 2026-12-27 | 保留 setup-python 内置 `cache: pip` | 移除内置缓存，改显式 actions/cache | 两者缓存同一路径会生成两份条目，浪费配额且命中日志分散；显式步骤可打印 `cache-hit` 并统一键规则 |
| 2026-12-27 | 缓存「预加载模型样本 / 测试数据集」 | 不缓存 | 本仓库样本与数据集均在版本库内（`tests/samples/`、`evals/`），CI 不下载，缓存反而引入陈旧数据与污染风险 |
| 2026-12-27 | 命中时跳过 Install | 保留 Install 无条件执行 | pip 命中时是本地解包安装（秒级），保留可保证缓存半损坏时自动修复，符合「不中断」要求 |
