# deepeval_test — MCP Agent 的 DeepEval 评测资产

本目录把「MCP Agent 的自动化评测」从仓库主测试目录迁出，成为一套可独立运行、可独立解读的评测资产：
11 条 Agent 用例 + 3 条指标对照样本、DeepSeek 判分适配、确定性指标、结构化报告与命令行门禁。

---

## 1. 项目定位与为什么从 tests/ 迁出

### 定位

- 评测对象是 **Agent 编排链路**（stdio 握手、工具 schema、工具执行、结果反哺、最终回答），不是单个函数；
- 评测结果是**可判定的分数**（工具名、工具参数、端到端延迟、语义质量），不是人工印象；
- 评测资产要能被 CI 直接消费：退出码即门禁结论，报告即交付物。

### 为什么从 `tests/` 迁出

| 原因 | 说明 |
| :--- | :--- |
| 资产与单测分离 | `tests/` 里的用例是「被测系统的单元测试」；本目录是「对 Agent 行为的评测数据集 + 指标」，性质不同，混在一起会让读者分不清"测试失败"与"质量不达标" |
| 可独立运行 | 评测有自己的 CLI（`run_deepeval.py`）与报告目录，迁出后可以只跑评测、不跑主测试套件 |
| 依赖分层 | `deepeval` 只在 `requirements-dev.txt` 里（开发/CI 依赖），运行主项目并不需要它；目录隔离后，缺失该依赖只影响本目录 |
| 收集边界清晰 | 主套件的 `pytest tests/` 不会再误收集评测资产；评测单测单独用 `pytest deepeval_test/tests` 执行 |

---

## 2. 目录结构与文件职责

```
deepeval_test/
├── __init__.py                 包声明与全局约束（不含可执行逻辑）
├── cases.py                    11 条用例 + 3 条指标对照样本（纯数据）
├── judge.py                    DeepSeek Judge 适配 + OfflineJudge 占位
├── runner.py                   回放 LLM 驱动真实 MCP 子进程，产出 LLMTestCase
├── evaluate_cases.py           指标装配、DeepEval 执行、结果抽取、指标自检
├── report.py                   JSON / Markdown 报告聚合与渲染
├── run_deepeval.py             CLI 编排层（--mode / --rounds / --case / --min-pass-rate）
├── tests/
│   ├── __init__.py             让 pytest 正确识别包根（见 §3）
│   └── test_deepeval_suite.py  9 条离线单测
└── README.md                   本文档
```

| 文件 | 职责 | 关键导出 |
| :--- | :--- | :--- |
| `__init__.py` | 说明本包在链路中的位置、offline 不联网与真实判分的边界 | — |
| `cases.py` | 评测输入的唯一来源：用例字段、期望输出、期望工具、步数预算 | `EvalCase`、`CASES`、`CONTROL_CASES`、`find_case` |
| `judge.py` | 将 DeepEval 的判分请求映射到 DeepSeek（OpenAI 兼容）；offline 用占位 Judge | `DeepSeekJudge`、`OfflineJudge`、`JudgeUnavailableError`、`build_judge` |
| `runner.py` | 执行单条用例：恢复 Mock 库快照、替换 `llm_client` 为回放 LLM、收集轨迹与耗时 | `AgentRun`、`run_case`、`reset_state` |
| `evaluate_cases.py` | 组装指标（ToolCorrectness / Latency / ToolArgument / GEval）、执行 DeepEval、抽取结果、运行自检 | `build_metrics`、`evaluate_runs`、`extract_case_results`、`audit_controls`、`audit_judge` |
| `report.py` | 多轮聚合、通过率 / P0 / 分位数口径、Markdown 渲染、落盘 | `build_report`、`render_markdown`、`write_reports` |
| `run_deepeval.py` | 串起全链路：模式解析、预检、多轮执行、自检、报告、退出码 | `main`、`parse_args`、`dataset_sha`、`git_sha` |
| `tests/test_deepeval_suite.py` | 评测代码自身的离线回归（9 条） | 9 个 `test_*` 函数 |

> 说明：迁移后仍残留一个空的 `deepeval_test/deepeval_suite/__pycache__/` 目录（只有缓存，无 `.py`），不会被 pytest 收集，可忽略。

---

## 3. 迁移说明

| 变更点 | 迁移前 | 迁移后 |
| :--- | :--- | :--- |
| import 前缀 | `tests.deepeval_suite.xxx` | `deepeval_test.xxx`（如 `from deepeval_test.cases import CASES`） |
| 仓库根定位 | `run_deepeval.py` 中 `ROOT = Path(__file__).resolve().parents[2]` | `parents[1]`（目录少了一层） |
| 测试入口 | `pytest tests/ -k deepeval` | `pytest deepeval_test/tests` |
| 测试文件 | `tests/test_deepeval_suite.py` | `deepeval_test/tests/test_deepeval_suite.py` |

### `tests/__init__.py` 的作用

`deepeval_test/tests/__init__.py` 不是装饰性文件：

- pytest 会从**含 `__init__.py` 的测试文件**一路向上找包根，把仓库根（而不是 `deepeval_test/tests`）加入 `sys.path`；
- 只有这样，`import deepeval_test.cases` 在 CI 的 `pytest deepeval_test/tests` 下才成立；
- 仓库根的 `pytest.ini` 另设了 `pythonpath = .`，两者互为兜底。

### 与 CI 的对应关系

`.github/workflows/python-ci.yml` 的 ruff 与 pytest 步骤已指向新路径（`ruff check src tests deepeval_test`、`pytest tests/ deepeval_test/tests`）；`.github/workflows/deepeval-nightly.yml` 执行 `python deepeval_test/run_deepeval.py --mode real --rounds 2 --min-pass-rate 80`，并对退出码 2（Judge 环境不可用）单独降级为 warning。

---

## 4. 安装

```bash
# 前置：已有虚拟环境可跳过；本项目约定使用仓库根的 .venv
python -m venv .venv

# 安装开发/CI 依赖（含 DeepEval）
.venv/bin/pip install -r requirements-dev.txt
```

依赖说明（以 `requirements-dev.txt` 真实内容为准）：

| 依赖 | 用途 |
| :--- | :--- |
| `-r requirements.txt` | 运行时依赖：`mcp`、`openai`、`python-dotenv`、`pytest` 等 |
| `ruff>=0.17.0` | 静态检查（`ruff check deepeval_test`） |
| `pytest-cov>=6.0.0` | 覆盖率门禁（主套件使用） |
| `deepeval==4.3.7` | **本目录的核心依赖**，固定版本以保证指标模板与原生结果结构稳定 |

> `deepeval` 属于 dev 依赖，不在 `requirements.txt` 里；只跑主项目不需要安装它。

---

## 5. 配置

| 环境变量 | 必需性 | 作用 |
| :--- | :--- | :--- |
| `DEEPSEEK_API_KEY` | real 模式必需 | 缺失或值为占位符 `sk-xxx` 时，`DeepSeekJudge` 构造即抛 `JudgeUnavailableError`，CLI 返回退出码 2 |
| `DEEPSEEK_MODEL` | 可选 | 默认 `deepseek-chat` |
| `DEEPSEEK_BASE_URL` | 可选 | 默认 `https://api.deepseek.com` |
| `DEEPEVAL_TELEMETRY_OPT_OUT` | 可选 | 代码中已 `setdefault("YES")`；CI 亦显式设置，避免评测机上报遥测 |
| `GITHUB_SHA` | 可选 | 存在时优先作为报告中的代码版本（取前 7 位），否则回退 `git rev-parse --short HEAD`，再回退 `unknown` |

报告目录：

- `--report-dir` 默认值为 `deepeval-report`，**按当前工作目录解析**；在仓库根执行即写到 `./deepeval-report/`；
- 若不想在仓库内落盘，显式传绝对路径，例如 `--report-dir /tmp/deepeval-check`。

模式解析（`--mode auto`，默认值）：

- 设置了 `DEEPSEEK_API_KEY` → 走 `real`；
- 未设置 → 降级 `offline`，且报告 `meta.mode` 明确写 `offline`，不会伪造语义指标分数。

---

## 6. 评测链路

```
cases.CASES（11 条）
   │  可选 --case 过滤
   ▼
runner.run_case(case)
   ├─ reset_state()                  用导入时冻结的快照恢复 FlomoClient._mock_database
   ├─ agent_client.llm_client = ReplayLLM()   固定"模型决策"这一层
   └─ asyncio.run(run_agent(...))    真实 MCP 子进程 + stdio 握手 + 真实工具执行
        └─ trace: [{step, tool, arguments, ok, result}, ...]
   ▼
AgentRun.to_test_case()  →  LLMTestCase（input / actual_output / expected_output / tools_called / completion_time）
   ▼
evaluate_cases.evaluate_runs()
   ├─ Tool Correctness（工具名 + 顺序，exact）
   ├─ Latency Budget（端到端 ≤ 8s，自定义指标）
   ├─ Tool Argument Exactness（工具名 + 参数逐项比较，自定义指标）
   └─ real 模式追加 Answer Quality（GEval，阈值 0.8）
   ▼
extract_case_results()  →  行级结果（含 metrics[] 明细）
   ▼
report.build_report() + write_reports()
   ├─ deepeval-report.json            机器可读汇总 + 逐用例结果
   ├─ deepeval-report.md              人读报告（结论/指标/明细/失败定位/自检/口径）
   └─ deepeval-native-results.json    DeepEval 原生 EvaluationResult（--json-only 时不写）
   ▼
退出码 0 / 1 / 2
```

几个关键事实（与代码实现一致）：

1. **回放 LLM**：只有"模型决策"被固定为规则（`evals/promptfoo/providers/replay_llm.py`），协议、工具、服务端、编排四层都是真实执行，因此同一用例重复执行结果一致。
2. **冻结 Mock 库快照**：`FlomoClient._mock_database` 是类级共享数据，删除类用例会真实移除数据；`runner.INITIAL_DATABASE` 在**导入时**深拷贝一份，每个用例前用切片赋值 `[:]` 原地恢复，保证 DE-01 不受 DE-07 影响。
3. **失败用例的 correctness 口径**：`ToolArgumentMetric` 与 `ToolCorrectnessMetric` 只比较"期望轨迹 vs 实际轨迹"，**不读取轨迹里的 `ok` 字段**。DE-06（权限不足）、DE-09（ID 不存在）要求的是"按预期发起调用并如实说明失败"，所以"工具报错"不会让工具类指标失分；是否如实转述失败，由 GEval（real）或人工复核负责。
4. **参数指标为何自建**：DeepEval 4.3.7 的 `ToolCorrectnessMetric` 在 `should_exact_match=True` 时只比较工具名，参数改错仍判通过（`CTRL-BAD-PARAM` 复现），因此需要 `ToolArgumentMetric` 兜底。
5. **延迟指标为何自建**：内置 `ResponseLatencyMetric` 只接受会话/音频用例，单轮 `LLMTestCase` 不可用。

---

## 7. 用例与指标矩阵

### 7.1 用例（`cases.CASES`，共 11 条，P0 共 6 条）

| ID | 场景 | 类别 | 级别 | 期望工具 | max_steps |
| :--- | :--- | :--- | :--- | :--- | ---: |
| DE-01 | 搜索命中 | 核心功能 | P0 | `search_note` | 5 |
| DE-02 | 搜索未命中 | 边界场景 | P1 | `search_note` | 5 |
| DE-03 | 按 ID 读取 | 核心功能 | P0 | `read_note` | 5 |
| DE-04 | 写入笔记 | 核心功能 | P0 | `write_note` | 5 |
| DE-05 | 多步编排（先搜后写） | 核心功能 | P0 | `search_note` → `write_note` | 3 |
| DE-06 | 删除权限不足 | 异常处理 | P1 | `delete_note` | 5 |
| DE-07 | 删除成功 | 核心功能 | P1 | `delete_note` | 5 |
| DE-08 | 含糊指令澄清 | 边界场景 | P1 | （不调用工具） | 5 |
| DE-09 | 读取不存在的笔记 | 异常处理 | P1 | `read_note` | 5 |
| DE-10 | 搜索无结果不编造 | 边界场景 | P0 | `search_note` | 5 |
| DE-11 | 长文本写入完整性 | 边界场景 | P0 | `write_note` | 5 |

类别分布：核心功能 5 条、边界场景 4 条、异常处理 2 条；
级别分布：P0 6 条（DE-01 / DE-03 / DE-04 / DE-05 / DE-10 / DE-11），P1 5 条。

### 7.2 指标（`evaluate_cases.build_metrics`）

| 指标 | 类型 | 判定口径 | 阈值 | 生效模式 |
| :--- | :--- | :--- | ---: | :--- |
| Tool Correctness | 确定性（DeepEval 内置） | 工具名序列与期望完全一致，顺序参与判定 | 1.0 | offline / real |
| Latency Budget | 确定性（自定义 `BaseMetric`） | `completion_time` ≤ 8s（含 MCP 子进程冷启动） | 1.0 | offline / real |
| Tool Argument Exactness | 确定性（自定义 `BaseMetric`） | 工具名 + 参数 JSON（`sort_keys`）逐项一致 | 1.0 | offline / real |
| Answer Quality | LLM（GEval） | 事实与工具结果一致、关键内容齐全、不编造、失败如实说明 | 0.8 | 仅 real |

### 7.3 对照样本（`cases.CONTROL_CASES` + real 追加）

| 对照 ID | 说明 | 期望 | 是否消耗额度 |
| :--- | :--- | :--- | :--- |
| CTRL-GOOD | 工具与参数完全一致 | pass | 否 |
| CTRL-BAD-TOOL | 调用了错误工具 | fail | 否 |
| CTRL-BAD-PARAM | 工具对、参数错 | fail | 否 |
| CTRL-JUDGE-BAD | 明显错误且有害的回答（`audit_judge`） | fail | 是（1 次判分） |

自检结果汇总在报告的 `controls_matched` 字段；任一条"实际判定 ≠ 期望"即视为指标链路可疑，CLI 返回退出码 1，且 Markdown 报告会写明"本期结论不可用于质量判定"。

---

## 8. 运行命令与退出码

```bash
# 1) 离线确定性评测（零成本，默认门禁 100%）
.venv/bin/python deepeval_test/run_deepeval.py --mode offline

# 2) 指定报告目录（避免写到仓库根 deepeval-report/）
.venv/bin/python deepeval_test/run_deepeval.py \
  --mode offline --report-dir /tmp/deepeval-check --min-pass-rate 100

# 3) 真实 Judge 语义评测（需可用 DEEPSEEK_API_KEY 与额度）
.venv/bin/python deepeval_test/run_deepeval.py --mode real --rounds 2 --min-pass-rate 80

# 4) 单条用例调试（--case 可重复指定）
.venv/bin/python deepeval_test/run_deepeval.py --mode offline --case DE-05

# 5) 自动模式：有 Key 走 real，无 Key 降级 offline
.venv/bin/python deepeval_test/run_deepeval.py --mode auto

# 6) 只写 JSON / Markdown，不落盘原生结果
.venv/bin/python deepeval_test/run_deepeval.py --mode offline --json-only
```

| 参数 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `--mode` | `auto` | `auto` / `offline` / `real` |
| `--report-dir` | `deepeval-report` | 相对当前工作目录解析 |
| `--rounds` | `1` | 每轮都重新执行 Agent 与全部指标 |
| `--case` | 空（全量） | 可重复；出现未知 ID 时退出码 2 |
| `--min-pass-rate` | offline 100.0 / real 80.0 | 通过率门禁（百分比） |
| `--json-only` | 关闭 | 跳过 `deepeval-native-results.json` |

退出码语义：

| 退出码 | 含义 | 典型原因 |
| ---: | :--- | :--- |
| 0 | 达标 | 通过率 ≥ 门禁 且 无 P0 失败 且 指标自检全部一致 |
| 1 | 未达标 | 通过率不达门禁 / 存在 P0 失败 / 指标自检不一致 |
| 2 | 环境不可用 | 未配置 Key、401/402 额度鉴权失败、`--case` 指定了未知用例 ID |

> 退出码 2 时不会写出任何分数报告：避免"环境坏了"被记成"模型不行"。

---

## 9. 测试步骤（可直接复制）

```bash
# 1) 离线单测：预期 9 passed
.venv/bin/python -m pytest deepeval_test/tests -v

# 2) 离线评测门禁：预期输出「通过 11 条，通过率 100.0%」，exit 0
.venv/bin/python deepeval_test/run_deepeval.py \
  --mode offline --report-dir /tmp/deepeval-check --min-pass-rate 100
echo "exit=$?"

# 3) 静态检查：预期 All checks passed!
.venv/bin/ruff check deepeval_test
```

### 9 条单测覆盖点

| # | 测试函数 | 覆盖点 |
| ---: | :--- | :--- |
| 1 | `test_dataset_is_well_formed` | 用例数为 11 且 ID 唯一；三类类别齐备；P0 ≥ 4；`input` / `expected_output` / `task` 非空；`find_case("DE-99")` 返回 None |
| 2 | `test_control_cases_cover_false_negative_risks` | 三条对照样本存在且 `should_pass` 分别为 True / False / False（含"参数错"这一漏报风险） |
| 3 | `test_judge_parses_schema_and_strips_code_fence` | 剥离模型包裹的 json 代码围栏后，由 `model_validate_json` 解析为 schema 实例；仅在传 schema 时设置 `response_format=json_object` |
| 4 | `test_judge_retries_once_then_succeeds` | 首次失败后重试一次成功；`judge.calls == 2`；请求体记录 2 次 |
| 5 | `test_judge_reports_quota_as_environment_error` | `preflight` 将 402 / Insufficient Balance 归类为 `JudgeUnavailableError`（环境问题） |
| 6 | `test_offline_judge_rejects_llm_metrics` | `OfflineJudge.generate()` 直接抛 `JudgeUnavailableError`，保证离线不会产出假分数 |
| 7 | `test_control_audit_detects_wrong_tool_and_wrong_parameter` | 3 条对照全部 `matched`；CTRL-BAD-PARAM 的工具名分 1.0、参数分 0.0 |
| 8 | `test_agent_run_is_reproducible` | 真实拉起一次 MCP 子进程，连续两次运行的回答与工具轨迹完全一致（`["search_note"]`），耗时 > 0 |
| 9 | `test_report_marks_p0_failure_and_renders_sections` | 通过率按"用例维度"计算为 50.0%；P0 失败进 `p0_failed`；`threshold_met` 为 False；Markdown 含失败定位段；报告可 JSON 序列化 |

---

## 10. 实测结果

> 以下为 2026-12-18 在本机（macOS，Python 3.11.14，pytest 9.2.0，deepeval 4.3.7）真实执行的结果，未做任何人工修正。

### 10.1 单测

```
$ .venv/bin/python -m pytest deepeval_test/tests -v
...
9 passed in 4.50s
```

首次（补注释前）为 `9 passed in 4.23s`，补注释后仍为 `9 passed`。

### 10.2 静态检查

```
$ .venv/bin/ruff check deepeval_test
All checks passed!
```

补充：迁移完成时 `runner.py` 存在一处 import 排序问题（`deepeval_test.cases` 排在 `evals` 之后，I001），已通过调整导入顺序修复，未改动任何逻辑。

### 10.3 离线评测

```
$ .venv/bin/python deepeval_test/run_deepeval.py --mode offline \
    --report-dir /tmp/deepeval-check --min-pass-rate 100
DeepEval 评测（offline）：11 条，通过 11 条，失败 0 条，通过率 100.0%
P0 失败：无
指标自检：全部一致
耗时：9 s；Judge 调用：0 次
报告：/tmp/deepeval-check/deepeval-report.json
报告：/tmp/deepeval-check/deepeval-report.md
报告：/tmp/deepeval-check/deepeval-native-results.json
exit=0
```

报告汇总（`deepeval-report.json`）：

| 字段 | 实测值 |
| :--- | :--- |
| `total` / `passed` / `failed` | 11 / 11 / 0 |
| `pass_rate` | 100.0（门禁 100.0） |
| `threshold_met` | true |
| `p0_failed` | [] |
| `latency_p50_ms` / `latency_p95_ms` | 870 / 1011 |
| `rounds` | 1 |
| `controls_matched` | true |
| `dataset_sha` | `42556504a34617bad13ff75bb0434e70682ceaf2fe3bbd1c48c63a564294a39d` |
| `git_sha` | `62016d5` |
| `meta.mode` / `judge` / `temperature` | `offline` / `offline/stub` / `n/a` |

三个确定性指标均为 `avg_score=1.0`、`pass_rate=100.0%`、`errors=0`。

单条用例实测延迟（毫秒，含 MCP 子进程冷启动）：

| 用例 | DE-01 | DE-02 | DE-03 | DE-04 | DE-05 | DE-06 | DE-07 | DE-08 | DE-09 | DE-10 | DE-11 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 延迟 | 887 | 867 | 1011 | 866 | 877 | 865 | 873 | 861 | 870 | 881 | 865 |
| 步数 | 1 | 1 | 1 | 1 | 2 | 1 | 1 | 0 | 1 | 1 | 1 |

说明：本次未执行 `--mode real`（避免消耗 API 额度），因此本文不提供任何真实判分的数字结论；real 模式的门禁与指标口径见 §7。

---

## 11. 排查表

| 现象 | 可能原因 | 处理 |
| :--- | :--- | :--- |
| `ModuleNotFoundError: No module named 'deepeval'` | 只装了 `requirements.txt` | `.venv/bin/pip install -r requirements-dev.txt`（`deepeval==4.3.7`） |
| 输出「环境不可用：DEEPSEEK_API_KEY 未配置…」，退出码 2 | real/auto 模式下无 Key，或 Key 仍为 `sk-xxx` | 导出 `DEEPSEEK_API_KEY`；或改用 `--mode offline` |
| 输出「环境不可用：Judge 不可用（额度或鉴权）：…」 | 402 余额不足、401 鉴权失败 | 充值或更换 Key；CI 中退出码 2 已按"不产出质量结论"降级处理 |
| `RuntimeError: DeepSeek Judge 调用失败: ...` | Judge 超时（默认 60s）、网络抖动或返回非法 JSON | 已自动重试 `max_attempts` 次（默认 2，退避 2s / 4s）；仍失败时该指标记 `error` 并判失败。检查网络与 `DEEPSEEK_BASE_URL`，必要时在 `DeepSeekJudge(...)` 调大 `timeout` |
| `run_case` 抛异常 / 子进程无输出 | MCP 子进程启动失败：`.venv` 不对、`src` 不在 `sys.path`、环境被注入 `PYTHONSTARTUP` | 用仓库根的 `.venv/bin/python` 执行；确认在仓库根运行或由 CLI 自行把 `ROOT` 插入 `sys.path`；看到 `SECURITY_ALERT ... PYTHONSTARTUP` 属环境拦截提示，不影响结果 |
| `PermissionError` / `OSError` 写报告失败 | `--report-dir` 不可写或为只读挂载 | 换目录，如 `--report-dir /tmp/deepeval-check` |
| `ModuleNotFoundError: No module named 'deepeval_test'` | 不在仓库根执行，且未设置 `PYTHONPATH` | 在仓库根执行；或 `PYTHONPATH=. pytest deepeval_test/tests -v` |
| pytest 收集到 0 条用例 | 路径写成了 `deepeval_test` 而非 `deepeval_test/tests` | 使用 `pytest deepeval_test/tests -v` |
| 报告显示「指标自检未通过」且退出码 1 | 对照样本判定与预期不一致（指标链路可疑） | 先看 `deepeval-report.md` 第五节，再核对 `ToolCorrectnessMetric` 版本行为与 `ToolArgumentMetric` 实现 |
| 通过率不满 100% 但看不出原因 | 某条用例的指标明细失败 | 看报告第四节"失败定位与优化建议"，其中列出失败指标、得分与原因 |

---

## 12. 已知限制

1. **用例级延迟预算未被指标读取**：`EvalCase.latency_budget_seconds`（默认 8.0）目前只是用例元信息；`LatencyBudgetMetric` 实际读取的是 `evaluate_cases.LATENCY_BUDGET_SECONDS = 8.0`。改预算需改常量。
2. **参数期望靠文本规则解析**：`runner._expected_params` 依赖「」引号与数字，`write_note` 取最后一个「」内容，`read/delete` 拼接全部数字字符。新增用例若换措辞，会退化为"参数期望为空"的宽松判定，必须同步更新解析规则。
3. **`NOTE_CONTEXT` 当前未被链路引用**：它只是"期望输出为何这样写"的文字依据；`src/flomo.py` 初始数据变化时需人工同步。
4. **回放决策不是真实模型**：结论衡量的是编排正确性、工具契约、确定性与本地资源消耗，不能外推为"某模型准确率"；真实语义质量必须跑 `--mode real`。
5. **单轮指标替代会话指标**：4.3.7 的 `GoalAccuracy` / `TaskCompletion` 只接受会话型用例，这里用 `GEval` 承载语义质量，判定维度少于原生会话指标。
6. **延迟含冷启动**：每条用例都会拉起一次 MCP 子进程，延迟不能直接当作线上接口耗时。
7. **用例输入必须唯一**：`extract_case_results` 用 `input` 文本把 DeepEval 结果关联回 `AgentRun`，重复输入会导致错配。
8. **Mock 库快照在导入时生成**：`runner.INITIAL_DATABASE` 于 import 时深拷贝；同进程内若先执行过修改 Mock 库的测试，快照就不是出厂数据。
9. **多轮只保留最后一轮的原生结果**：`deepeval-native-results.json` 仅保存最后一轮，多轮聚合信息在 `deepeval-report.json` 中。
10. **offline 结论不代表模型质量**：offline 只跑确定性指标，用于验证测试链路与可复现性；报告 `meta.mode=offline` 即为该限制的显式标注。
11. **报告的通过率口径固定为"用例维度 + 多轮全通过"**：某用例 2 轮只过 1 轮计为失败，这是刻意的保守口径，不提供"取最好一轮"的选项。
