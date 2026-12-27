---
id: ci-missing-key
status: done            # draft | ready | doing | done | dropped
owner: 待指派
updated: 2026-12-27
sources:
  - .github/workflows/deepeval-nightly.yml（夜间语义评估）
  - .github/workflows/python-ci.yml（L5 门禁的既有「缺 Key 跳过」写法）
  - src/agent_client.py §1 常量与全局客户端
---

# CI 缺密钥导致流水线失败修复规格

## 1. 目标

在 `DEEPSEEK_API_KEY` 未配置（GitHub Actions 注入为空字符串）的环境下，`import src.agent_client` 不再抛 `OpenAIError`，零成本的离线门禁与单测可正常执行，夜间语义评估显式跳过而不是刷红。

## 2. 范围

**做**

- `src/agent_client.py`：把「变量缺失」与「变量为空」统一退化为占位 Key（`or` 兜底），`base_url` 同口径；
- `.github/workflows/deepeval-nightly.yml`：与 `python-ci.yml` / `l5-nightly.yml` 对齐，缺 Key 时打 warning 并 `exit 0`；
- 本地复现 + 回归证据写入本文件 §5。

**不做**

- 不改模型、提示词、ReAct 主链路、`run_agent` 的降级逻辑；
- 不改 `python-ci.yml` 的 L5 步骤（已有跳过守卫）；
- 不把真实 Key 写入仓库、不在 CI 里硬编码 Key；
- 不调整 `openai` 版本约束（根因是空 Key 处理，不是版本问题）。

## 3. 验收

| # | 验收项 | 判定方式 |
|---|---|---|
| A1 | 空 Key 下可导入 | `DEEPSEEK_API_KEY= .venv/bin/python -c "import src.agent_client"` 退出码 0 |
| A2 | 离线门禁可跑 | `DEEPSEEK_API_KEY= .venv/bin/python deepeval_test/run_deepeval.py --mode offline --min-pass-rate 100` 通过 |
| A3 | 有 Key 行为不变 | `.venv/bin/pytest tests/ deepeval_test/tests -q --cov=src --cov-fail-under=90` 全绿 |
| A4 | 静态检查 | `.venv/bin/ruff check src tests deepeval_test` 零告警 |
| A5 | nightly 缺 Key 不红 | workflow 中 `if [ -z "$DEEPSEEK_API_KEY" ]; then ... exit 0; fi` 位于 `set +e` 之前 |

## 4. 任务

| T | 任务 | 改动文件 | 验收命令 |
|---|---|---|---|
| T1 | 空 Key 兜底 | `src/agent_client.py` | A1、A2、A3、A4 |
| T2 | nightly 缺 Key 跳过 | `.github/workflows/deepeval-nightly.yml` | A5（人工核对 + YAML 可解析） |

## 5. 证据

| 日期 | T | 命令 | 结果摘要 | 结论 |
|---|---|---|---|---|
| 2026-12-27 | 复现 | `DEEPSEEK_API_KEY= .venv/bin/python -c "import src.agent_client"` | 抛出 `openai.OpenAIError: Missing credentials`，与 CI 日志一致；`os.getenv(k,'sk-xxx')` 因变量存在且为空而返回 `''` | 已定位 |
| 2026-12-27 | T1 | `DEEPSEEK_API_KEY= .venv/bin/python -c "import src.agent_client"`；`DEEPSEEK_API_KEY= .venv/bin/python deepeval_test/run_deepeval.py --mode offline --min-pass-rate 100`；`ruff check src tests deepeval_test`；`pytest tests/ deepeval_test/tests -q --cov=src --cov-fail-under=90` | 空 Key 下 import 成功（占位 Key `sk-xxx`）；离线门禁 11 条全过、Judge 调用 0 次；ruff 零告警；113 passed + 1 skipped、`src` 覆盖率达标 | 通过 |
| 2026-12-27 | T2 | `python -c "yaml.safe_load(...)"`；人工核对跳过守卫在 `set +e` 之前 | 三个 workflow YAML 均可解析；`deepeval-nightly.yml` 的 `if [ -z "$DEEPSEEK_API_KEY" ] ... exit 0` 位于 `set +e` 之前 | 通过 |

## 6. 偏差与决策

| 日期 | 原规格 | 实际做法 | 原因 |
|---|---|---|---|
| 2026-12-27 | 仅修 agent_client | nightly workflow 同时补跳过守卫 | 即使 import 不再崩，未配 Key 的夜间任务仍会因 401 以退出码 1 失败，需要显式跳过；与另外两条 workflow 的既有写法保持一致 |
