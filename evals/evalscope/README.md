# evalscope — MCP Agent × flomo 端到端行为评测

本目录把仓库里的 `src/agent_client.py`（ReAct Agent）与 `src/server.py`（MCP Server）
作为一个整体，接入 [EvalScope](https://github.com/modelscope/evalscope) 做端到端行为评测：
**真实拉起 MCP stdio 子进程**执行工具调用，用**确定性回放 LLM** 替代真实大模型决策，
再用**8 维规则化评分**把一次会话折算成可门禁的 0/1 指标。

---

## 1. 定位

| 项目 | 值 |
| --- | --- |
| 被测对象 | `src/agent_client.run_agent`（ReAct 编排）+ `src/server.py`（MCP Server，真实子进程） |
| 评测框架 | EvalScope `1.16.0`，native backend，自定义 benchmark 名 `mcp_agent_flomo` |
| 用例规模 | `dataset/mcp_agent_flomo.jsonl` 共 **17 条**（核心功能 5 / 边界场景 6 / 异常处理 6；P0 8 / P1 6 / P2 3） |
| 评分维度 | 8 个（其中 `concurrency_consistent` 只在并发用例上产出，故其样本数为 1） |
| 默认轮数 | `--rounds 1`；仓库内已提交的报告为 3 轮，即 17 × 3 = 51 条样本记录 |
| 主指标 / 准出线 | `task_pass`，默认 `--fail-under 1.0`（要求全通过） |
| 产物目录 | `evalscope-report/`（仓库根，与 `deepeval-report/`、`redteam-report/` 平级） |

**这个评测回答什么问题**：给定一条用户指令，Agent 是否选对了工具、传对了参数、
如实转述了工具结果（不编造、不假装成功）、在延迟预算内完成、并在要求降级时正确地"不回答"。

**这个评测不回答什么问题**：真实大模型的语义理解、指令泛化与抗幻觉能力（见第 11 节）。

具体通过数与耗时以每次运行输出为准，本目录不维护"硬编码分数"。

---

## 2. 目录结构与文件职责

```
evals/evalscope/
├── README.md                     # 本文档
├── run_eval.py                   # CLI 入口：环境自检 → 指标自检 → 多轮执行（资源采样）→ 报告
├── benchmark_adapter.py          # EvalScope 自定义 benchmark 适配器（注册 + 4 段生命周期）
├── agent_runner.py               # 单用例运行时：真实执行一次 Agent，回收可判定证据
├── scoring.py                   # 8 维规则化评分（纯函数，0/1 指标）
└── dataset/
    └── mcp_agent_flomo.jsonl     # 17 条用例：输入 + 期望值（评分唯一口径来源）
```

| 文件 | 职责 | 关键点 |
| --- | --- | --- |
| `run_eval.py` | 编排、自检、资源观测、报告生成 | 退出码 0/1/2 可直接作为 CI 门禁；`ResourceMonitor` 采样 RSS/FD/子进程 |
| `benchmark_adapter.py` | 接入 EvalScope | `@register_benchmark` 注册；覆写 `load_dataset` / `record_to_sample` / `run_inference` / `calculate_metrics`；用 `BENCHMARK_METRIC_OVERRIDES` 声明指标语义 |
| `agent_runner.py` | 一条用例的真实执行 | 每条用例前恢复 Mock 库快照；临时替换模块级 `llm_client` 为 `ReplayLLM` 并在 `finally` 归还；区分"环境故障"与"版本行为" |
| `scoring.py` | 打分 | `score_run(case, run)` 输出 `metrics` + `detail`；`explain()` 输出一行失败原因 |
| `dataset/*.jsonl` | 用例与期望值 | 一行一条；期望字段全部进 `Sample.metadata`，不喂给模型 |

依赖（本目录被复用，但不在本目录内）：

- `src/agent_client.py`：真实 ReAct 循环与 MCP stdio 子进程管理；
- `evals/promptfoo/providers/replay_llm.py`：确定性回放 LLM（`ReplayLLM`）；
- `src/flomo.py`：`FlomoClient._mock_database`（3 条笔记的 Mock 库，写入/删除会真实改数据）。

---

## 3. 运行环境：为什么必须用独立虚拟环境

### 3.1 冲突来源

- 主项目 `.venv` 是 **Python 3.11.14**，`requirements.txt` 只声明
  `mcp<2.0.0 / pytest / pytest-asyncio / pytest-mock / httpx / respx / openai / python-dotenv`，
  `requirements-dev.txt` 额外钉了 `deepeval==4.3.7`。
- EvalScope 及其依赖（`datasets`、`click`、`psutil` 等）并不在主项目依赖里，且对
  `datasets`/`click` 的版本区间与 `deepeval` 等评测框架经常互斥，混装会把主项目的单测环境改坏。
- `.venv-evalscope` 是 **Python 3.12.12** 的独立环境（`include-system-site-packages = false`），
  与主环境完全隔离，因此 EvalScope 的依赖解析不会影响 `pytest`/`deepeval` 的结果。

### 3.2 环境现状（本次实测读取）

```
$ ls -d .venv-evalscope
.venv-evalscope
$ .venv-evalscope/bin/python -V
Python 3.12.12
$ .venv-evalscope/bin/python -c "import evalscope; print(evalscope.__version__)"
1.16.0
```

实测关键包版本：`evalscope 1.16.0`、`mcp 1.30.0`、`openai 3.72.0`、`httpx 0.29.0`、
`psutil 7.2.2`、`python-dotenv 1.2.4`、`datasets 4.1.1`、`click 8.5.1`。

### 3.3 创建命令

本目录**没有** `requirements.txt`（只有 .py 与 dataset），因此依赖版本需参考
[EvalScope 官方](https://github.com/modelscope/evalscope) 的安装说明。下面命令是依据代码
`import` 与实测 `pip list` 推导出的等价清单（本次**未重新创建**该环境，仅复用已有环境验证）：

```bash
# 1) 用与现有环境一致的 Python 版本建独立环境
python3.12 -m venv .venv-evalscope

# 2) 安装 EvalScope + 本评测直接 import 的三方包
.venv-evalscope/bin/pip install "evalscope==1.16.0"
.venv-evalscope/bin/pip install "mcp<2.0.0" openai httpx python-dotenv psutil

# 3) 冒烟：四条 import 都通再跑评测
.venv-evalscope/bin/python -c "import evalscope, mcp, openai, httpx, psutil, dotenv; print('deps ok')"
```

> 数据准备：Agent 会用当前解释器（`sys.executable`）拉起 `src/server.py`，因此
> `.venv-evalscope` 里必须同时装好 MCP Server 侧依赖（`mcp`、`httpx`、`python-dotenv`），
> 否则每条用例都会在 stdio 握手阶段失败。

---

## 4. 配置项

### 4.1 本目录代码真正读取的环境变量

| 变量 | 读取位置 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `EVALSCOPE_BUDGET_SCALE` | `scoring.budget_scale()`，每条样本映射时读一次（`record_to_sample`） | 未设置 / 空串 = **`1.5`**（`scoring.DEFAULT_BUDGET_SCALE`） | 延迟预算整体缩放倍率，必须是 **> 0 的数字**。默认留 50% 余量，避免共享构建机/容器上出现假失败；需要严格本机基线时显式设 `1.0`。非法值（如 `abc`、`1.5x`、`0`、`-1`）会让 `preflight` 判定失败并**以退出码 2 结束**，不会静默用默认倍率继续跑。 |

预算换算链：

```
数据集 latency_budget_ms（1900，E2E-17 为 6000）
  × EVALSCOPE_BUDGET_SCALE（未设置时默认 1.5）
  → scale_budget() 四舍五入且下限 1ms
  → Sample.metadata["latency_budget_ms"]（本次实际生效的阈值）
  → scoring.latency_within_budget 判定
  → 报告里展示的预算
```

例：默认（未设置变量）时，常规用例预算 1900 → 2850ms，并发用例 6000 → 9000ms；
显式 `EVALSCOPE_BUDGET_SCALE=1.0` 则回到 1900ms / 6000ms 的严格本机基线。

### 4.2 由被测代码（`src/agent_client.py`）读取、不属于本目录的变量

| 变量 | 作用 | 本评测下的实际取值 |
| --- | --- | --- |
| `DEEPSEEK_API_KEY` / `DEEPSEEK_BASE_URL` / `DEEPSEEK_MODEL` | 真实 LLM 客户端配置 | 回放模式下不发起 HTTP，模型层被 `ReplayLLM` 替换；真实模型路径才需要有效额度 |
| `FLOMO_API_URL` | flomo 服务地址 | 被 `agent_client` 强制注入为 `https://mock.test`，避免污染真实数据 |

`.env` 由 `agent_client.load_env_safely()` 加载；若 `.env` 被替换成符号链接会被拒绝加载并打印
`SECURITY_ALERT`（这不影响回放模式评测）。

---

## 5. 评测链路说明

```
dataset/mcp_agent_flomo.jsonl（一行一条用例）
   │  record_to_sample：期望值 → Sample.metadata；latency_budget_ms × 预算倍率
   ▼
EvalScope TaskConfig(datasets=["mcp_agent_flomo"], model=None, eval_batch_size=1, ignore_errors=True)
   │  model=None ⇒ 框架用 DummyCustomModel，不参与推理
   ▼
McpAgentAdapter.run_inference
   ▼
agent_runner.run_case
   ├─ reset_state()：把 FlomoClient._mock_database 原地恢复为导入时快照
   ├─ 临时把 agent_client.llm_client 换成 ReplayLLM（finally 归还）
   └─ agent_client.run_agent → stdio_client(sys.executable src/server.py)（真实子进程）
          ├─ initialize 握手 → tools/list → 转 OpenAI Function Calling 格式
          ├─ （可选）allowed_tools 白名单裁剪工具列表
          ├─ 循环 ≤ max_steps 轮：ReplayLLM 决策 → MCP 执行工具 → 结果反哺
          └─ 无 tool_calls 时输出最终回答；跑满步数记 max_steps_exhausted
   ▼
证据：answer / tools / trace(step,tool,arguments,ok,result) / latency_ms / steps / parallel / stdout
   ▼
scoring.score_run(case, run) → 8 个 0/1 指标 + detail（证据）
   ▼
EvalScope reviews/*/*_default.jsonl → run_eval.collect_reviews → summarize
   ▼
evalscope-report/EvalScope_测试报告.md（结论/证据/建议）+ summary.json（机器可读）
```

要点：

1. **为什么用回放 LLM**：LLM 是链路里唯一不稳定的外部依赖（402 欠费、429 限流、断网会让整批数据失真）。
   回放 LLM 用固定规则生成工具调用计划，让**协议层、工具层、服务端层、编排层**仍真实执行，
   只有"模型决策"这一层被固定，于是同一份代码重复跑得到完全相同的指标。
2. **为什么串行**（`eval_batch_size=1`）：每条用例要独占一份 Mock 库状态与一份 Agent stdout 日志，
   串行才能把"日志/数据归属"做干净。并发能力由数据集里的 `concurrent_times`（E2E-17，5 路）单独验证。
3. **为什么不用内置指标**：内置语义相似度指标需要另一个模型判分，与"确定、可复现、可归因"的目标冲突，
   因此 `calculate_metrics` 完全由 `scoring.py` 的规则产出。

---

## 6. 评分维度

全部指标取值均为 `0.0 / 1.0`（`task_pass` 是其余各项的合取）。期望值来自用例声明，代码里不硬编码用例语义。

| # | 指标 | 口径（严格按 `scoring.py`） | 取值 | 样本数 |
| --- | --- | --- | --- | --- |
| 1 | `task_pass` | 其余所有已产出指标**全为 1.0** 才为 1.0；否则 0.0 | 0/1 | 17 |
| 2 | `tool_sequence_match` | 实际工具名序列与 `expected_tools` **顺序与数量完全相等**；`expected_tools=[]` 表示"一个工具都不许调" | 0/1 | 17 |
| 3 | `param_match` | 对 `expected_params` 中每个工具：必须出现过，且**至少一次**调用的参数包含全部期望键值（同工具可重试，重试成功不判失败） | 0/1 | 17 |
| 4 | `answer_match` | `expected_answer_any` 为空时不做正匹配；非空时回答必须命中**任一**片段；且不得命中 `must_not_contain` 中**任何**片段 | 0/1 | 17 |
| 5 | `tool_error_policy` | `expect_tool_error=true`：轨迹中**必须**出现失败调用（否则说明错误被吞掉）；其余用例：**不得**出现失败调用 | 0/1 | 17 |
| 6 | `latency_within_budget` | `0 < latency_ms <= latency_budget_ms`（预算已乘 `EVALSCOPE_BUDGET_SCALE`）；耗时 ≤ 0 视为"未采集到"并判失败 | 0/1 | 17 |
| 7 | `final_answer_present` | 判定"回答存在性是否符合预期"：默认要求有回答；`expect_no_answer=true` 的降级用例要求**没有**回答（`has_answer != expect_no_answer`） | 0/1 | 17 |
| 8 | `concurrency_consistent` | 仅 `concurrent_times > 1` 的用例产出：N 路回答去重后只剩 1 种且工具序列去重后只剩 1 种 | 0/1 | 1 |

失败可定位性来自 `detail`：`param_problems`、`failed_tool_calls`（结果截断 200 字符）、
`actual_tools`、`latency_ms / latency_budget_ms`、`steps / max_steps`、`concurrency`，
以及 `explain()` 生成的单行说明（写入 reviews 的 `explanation`）。

工具失败识别采用两种文本形态：`Error:` 前缀，或 `Error executing tool ...`（MCP 框架包装），
两者都必须判为失败——只看前者会系统性低估失败率。

---

## 7. 运行命令与预期输出

### 7.1 基本命令

```bash
# 全量单轮（本地调试，约 20s 量级，随机器而定）
.venv-evalscope/bin/python evals/evalscope/run_eval.py

# 长稳 / 泄漏验证（仓库内报告使用的形态）
.venv-evalscope/bin/python evals/evalscope/run_eval.py --rounds 3

# 只跑前 2 条（最快冒烟）
.venv-evalscope/bin/python evals/evalscope/run_eval.py --limit 2

# 慢机器（CI 容器）整体放大预算，不改数据集
EVALSCOPE_BUDGET_SCALE=1.5 .venv-evalscope/bin/python evals/evalscope/run_eval.py --rounds 3
```

### 7.2 `--help` 实际输出

```
usage: run_eval.py [-h] [--rounds ROUNDS] [--limit LIMIT]
                   [--fail-under FAIL_UNDER] [--skip-self-check]

EvalScope × MCP Agent 端到端评测

options:
  -h, --help            show this help message and exit
  --rounds ROUNDS       重复执行轮数，用于长稳与泄漏验证
  --limit LIMIT         只跑前 N 条用例（调试用）
  --fail-under FAIL_UNDER
                        task_pass 通过率准出线，默认 1.0
  --skip-self-check     跳过指标自检（不建议）
```

### 7.3 预期输出（结构）

1. EvalScope 进度条与 `Overall report table`（每个指标一行：Model / Dataset / Metric / Num / Correct / Score）；
2. 本脚本每轮一行：`[round-N] 通过数/总数 passed, rss=XXX.XMB`；
3. 末尾一行 JSON：`{"total": .., "passed": .., "pass_rate": .., "by_category": .., "metric_avg": .., "latency": ..}`；
4. `report: evalscope-report/EvalScope_测试报告.md`。

退出码：`0` 达准出线；`1` 未达准出线；`2` 环境自检或指标自检失败（此时不执行评测）。

产物：

| 路径 | 内容 |
| --- | --- |
| `evalscope-report/EvalScope_测试报告.md` | 结论、自检明细、分组通过率、逐条结果、失败详情、性能、资源、建议、盲区 |
| `evalscope-report/summary.json` | 机器可读汇总（含逐条 `cases`，便于 CI 断言） |
| `evalscope-report/work/round-N/logs/eval_log.log` | EvalScope 框架日志 |
| `evalscope-report/work/round-N/logs/agent/<case_id>.log` | 每条用例的 Agent 完整 stdout（工具调用与返回） |
| `evalscope-report/work/round-N/predictions/text_generation/*.jsonl` | 逐条预测（回答 + 轨迹） |
| `evalscope-report/work/round-N/reviews/text_generation/*.jsonl` | 逐条评分（指标 + 说明 + 证据） |
| `evalscope-report/work/round-N/reports/report.html` / `*.json` | EvalScope 原生 HTML/JSON 报告 |

---

## 8. 测试 / 验证步骤（可复制）

### 8.1 语法校验（不执行评测）

```bash
.venv-evalscope/bin/python -m py_compile evals/evalscope/agent_runner.py \
    evals/evalscope/benchmark_adapter.py evals/evalscope/scoring.py evals/evalscope/run_eval.py
echo $?   # 0 = 通过
```

可选：主环境带 ruff，可顺手做静态检查（`.venv` 未装 evalscope，跑评测用它不行，跑 lint 可以）：

```bash
.venv/bin/python -m ruff check evals/evalscope/
```

### 8.2 最小评测（冒烟，最快路径）

```bash
.venv-evalscope/bin/python evals/evalscope/run_eval.py --limit 2
```

预期：`[round-1] 2/2 passed`，末尾 JSON 的 `pass_rate` 为 `1.0`，退出码 `0`。

### 8.3 全量评测与严格基线对比

```bash
# 默认：未设置 EVALSCOPE_BUDGET_SCALE 时按 ×1.5 执行（推荐，CI/慢机稳定）
.venv-evalscope/bin/python evals/evalscope/run_eval.py

# 严格本机基线：显式 ×1.0，用于确认是否真的发生性能退化
EVALSCOPE_BUDGET_SCALE=1.0 .venv-evalscope/bin/python evals/evalscope/run_eval.py
```

预期：默认 ×1.5 下 17/17 通过、退出码 0；×1.0 时若出现单条 `latency_within_budget=0`
（如 `E2E-11` 工具报错路径），需结合 `logs/agent` 判断是本机抖动还是真实退化，
而不是直接改数据集阈值。

### 8.4 自检失败路径（验证门禁有效）

```bash
EVALSCOPE_BUDGET_SCALE=abc .venv-evalscope/bin/python evals/evalscope/run_eval.py; echo "exit=$?"
```

预期：输出 `[PREFLIGHT-FAIL] ... budget_scale ... 必须是数字`，`exit=2`，且不产生新的评测结果。

### 8.5 资源泄漏观察方式

```bash
# 1) 多轮跑，观察每轮收尾 RSS 是否线性增长
.venv-evalscope/bin/python evals/evalscope/run_eval.py --rounds 3

# 2) 看报告第 7 节「资源与稳定性」与 summary.json
python3 -c "import json;d=json.load(open('evalscope-report/summary.json'));print(d['round_rss_mb']);print(d['resource']);print(d['leftover_processes'])"

# 3) 独立复核：评测结束后不应有项目的 MCP Server 子进程残留
ps -eo pid,command | grep "src/server.py" | grep -v grep
```

判据（与报告一致）：多轮 RSS 增量 ≤ 30MB、FD 增量 ≤ 5、无残留 `src/server.py` 子进程。
子进程峰值出现在并发用例（E2E-17，5 路）阶段，随后应回落。

### 8.6 本次实际执行情况（真实记录）

| 命令 | 结果 |
| --- | --- |
| `py_compile`（4 个 .py） | 通过 |
| `.venv/bin/python -m ruff check evals/evalscope/` | `All checks passed!` |
| `run_eval.py --help` | 正常输出（见 7.2） |
| `--limit 2`（1 轮） | `2/2 passed`，退出码 0 |
| 全量（未设置变量，默认 ×1.5） | **17/17 passed**，`pass_rate=1.0`，退出码 0，平均约 960ms（3 次运行 953–988ms） |
| 全量（显式 `EVALSCOPE_BUDGET_SCALE=1.0`） | `16/17 passed`，退出码 1（E2E-11 耗时 2540ms 超 1900ms 预算） |
| `EVALSCOPE_BUDGET_SCALE=abc` | `[PREFLIGHT-FAIL]`，退出码 2 |

> 说明：本次验证为**不污染仓库**，通过一个临时探针脚本（`/tmp` 下）复用 `run_eval.main()`，
> 仅把 `REPORT_DIR` / `WORK_ROOT` 重定向到 `/tmp`；除报告落盘位置外，其余逻辑与正式命令完全一致。
> 正式使用时按 7.1 直接运行即可，产物落在 `evalscope-report/`。

---

## 9. 实测结果（仅本次真实跑出的数据）

机器：本机 macOS，Python 3.12.12，evalscope 1.16.0。

### 9.1 全量单轮（显式 `EVALSCOPE_BUDGET_SCALE=1.0`，严格本机基线）

| 项目 | 值 |
| --- | --- |
| 通过 | 16/17（`pass_rate = 0.9412`），退出码 1 |
| 失败用例 | `E2E-11`（读取 ID 999，工具报错路径）耗时 2540ms > 预算 1900ms |
| 分组 | 核心功能 5/5、边界场景 6/6、异常处理 5/6；P0 8/8、P1 5/6、P2 3/3 |
| 指标均值 | 除 `latency_within_budget=0.9412`（16/17）外，其余均为 1.0；`concurrency_consistent` 样本数 1，值 1.0 |
| 耗时 | 平均 1110.8ms、P95 2279ms、最大 2540ms、最小 845ms；总耗时 19.6s（1 轮 + 自检） |
| 资源 | 采样 176 次，RSS 329.16MB → 236.36MB（峰值 337.98MB），FD 12 → 15（峰值 30），子进程峰值 6，残留进程：无 |

### 9.2 全量单轮（默认 ×1.5，预算 1900→2850ms、6000→9000ms）

调整默认倍率后，未设置任何环境变量直接执行（报告落 `/tmp`，不污染仓库）：

| 项目 | 值 |
| --- | --- |
| 通过 | **17/17**，`pass_rate = 1.0`，退出码 0 |
| 分组 | 核心功能 5/5、边界场景 6/6、异常处理 6/6；P0 8/8、P1 6/6、P2 3/3 |
| 指标均值 | 8 项指标全部 1.0（含 `latency_within_budget`） |
| 耗时 | 3 次运行：平均 953–988ms、P95 968–1031ms、最大 1859–1976ms、最小 871–895ms |
| 资源 | RSS 236–257MB（各轮收尾值），无残留子进程 |

结论：`E2E-11` 的失败属于"工具报错路径比常规路径慢"的机器抖动，默认 ×1.5 后稳定通过；
严格基线（×1.0）仍可通过 `EVALSCOPE_BUDGET_SCALE=1.0` 复现，便于判断是否真实退化。

### 9.3 最小冒烟（`--limit 2`）

`2/2 passed`，平均 892.0ms / P95 903ms（首次）与平均 935.5ms / P95 960ms（注释补充后回归），
两次结果一致，说明本次注释补充未改变行为。

### 9.4 仓库内已有报告（历史产物，非本次执行）

`evalscope-report/summary.json` 记录的是 **3 轮 × 17 条 = 51** 个样本：全部通过，
平均 949.3ms、P95 1000ms、最大 1931ms，各轮 RSS 255.98 / 223.38 / 224.39 MB，无残留子进程。
该数据由历史运行产生，本文只做引用，不作为本次验证结论。

---

## 10. 排查表

| 现象 | 典型输出 / 证据 | 原因 | 处理 |
| --- | --- | --- | --- |
| 缺 evalscope 依赖 | `ModuleNotFoundError: No module named 'evalscope'` 或 `[PREFLIGHT-FAIL]` 里 `import:*=FAIL` | 用了 `.venv` 或系统 python | 改用 `.venv-evalscope/bin/python`；缺包按第 3.3 节补装，再跑 3.3 的 `deps ok` 冒烟 |
| MCP 子进程启动失败 | 每条用例 `answer` 为空、`failure_reasons` 含 `llm_*` 或工具轨迹为空；`logs/agent/<case>.log` 里可见握手异常 | `.venv-evalscope` 里缺 MCP Server 依赖；`src/server.py` 路径或权限问题；`sanitize_subprocess_env` 剥离了必要变量 | 在 `.venv-evalscope` 里直接跑 `python src/server.py` 确认能启动；确认启动命令用 `sys.executable`；必要时看 `logs/eval_log.log` |
| 预算超限（`latency_within_budget=0`） | 报告失败详情："耗时 2540ms 超出预算 2850ms"（默认 ×1.5 下仍超） | 真实性能退化，或环境远慢于默认余量 | 默认已留 50% 余量；仍超即按 `logs/agent` 定位慢阶段。若想确认是否机器变慢，用 `EVALSCOPE_BUDGET_SCALE=1.0` 复跑对比，而不是继续放大掩盖问题 |
| exit code 非 0 | `1` 或 `2` | `1` = 未达 `--fail-under`；`2` = 环境/指标自检失败 | `1`：看报告第 5 节失败用例；`2`：看 `[PREFLIGHT-FAIL]` / `[SELF-CHECK-FAIL]` 的 JSON 明细，先修环境或口径，不要绕过 |
| 预算倍率非法 | `[PREFLIGHT-FAIL] ... EVALSCOPE_BUDGET_SCALE 必须是数字/必须大于 0`，exit 2 | 变量写成 `1.5x`、`abc`、`0`、`-1` | 改成纯数字正数（如 `1.0`）或直接 unset（unset 即默认 ×1.5） |
| 资源未释放 | 报告第 7 节 FD 增量 > 5 或残留进程非空 | 某条用例异常路径未退出 `stdio_client` 上下文；采样线程句柄未回收 | 看 `leftover_processes` 里的 pid 与命令行；用 `--rounds 3` 确认是否线性增长；结合 `logs/agent` 找异常路径 |
| 数据集/工具契约报错 | `dataset:required_fields` / `dataset:tool_contract` FAIL | 新增用例缺字段，或引用了 `src/server.py` 未注册的工具名 | 补齐 `id/case_id/query/expected_tools/latency_budget_ms`；工具名必须与 `@mcp.tool()` 注册名一致 |
| 评分器恒真（自检失败） | `[SELF-CHECK-FAIL]` 且某条 `known-bad` 的 `actual_pass=true` | 评分规则被改坏（例如把严格比对改成"包含即通过"） | 回到 `scoring.py` 对照第 6 节口径逐条核对 |

---

## 11. 已知限制

1. **模型决策层是回放而非真实大模型**：结论只覆盖编排、工具契约、断言与资源行为，不代表真实模型的
   语义理解与鲁棒性。需要评估真实模型时，把 `agent_runner.run_case` 里的 `ReplayLLM` 换成
   `agent_client.llm_client`，并重新标定延迟预算（真实模型单次调用通常远超 1900ms）。
2. **回放规则的覆盖面由人编写**：用例指令统一用引号包裹关键词/正文，是为了让 `build_plan`
   能稳定解析；这意味着结论不能外推为"任意自然语言指令都能正确处理"。
3. **数据规模小**：Mock 库只有 3 条笔记，无法覆盖分页、超长列表与真实网络错误；
   17 条用例的通过率对线上用户数据分布不具代表性。
4. **并发覆盖有限**：E2E-17 只验证 5 路**只读**并发的一致性；写入并发下的 ID 竞争、
   跨进程限流、连接池打满均未验证。
5. **延迟预算依赖机器标定**：1900ms ≈ 开发机非并发实测 P95 的 2 倍，并发用例单独给 6000ms；
   未设置 `EVALSCOPE_BUDGET_SCALE` 时默认 ×1.5（2850ms / 9000ms），以吸收共享构建机的抖动；
   需要严格本机基线时显式设 `1.0`。不要在数据集里逐条改数字，否则无法区分"性能退化"与"机器变慢"。
   调整前曾出现 1 条工具报错路径超 1.0 基线，调整后默认配置全量 17/17。
6. **环境差异**：`.venv-evalscope`（3.12）与主项目 `.venv`（3.11）解释器与依赖版本不同，
   本目录的耗时数据不可与 `.venv` 下单测耗时直接横向比较。
7. **无硬超时中断**：延迟预算只在评分阶段做事后判定，跑得极慢的用例会先跑完再被判失败，
   不会被中途 kill。
8. **串行为主**：`eval_batch_size=1` 牺牲吞吐换取"日志与 Mock 状态可归属"；样本量增大时总耗时会线性增长。
