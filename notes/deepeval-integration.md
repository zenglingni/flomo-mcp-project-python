# DeepEval 自动化评测接入说明

## 1. 目标与边界

把 DeepEval 接入现有测试体系，覆盖三层：

| 层级 | 执行内容 | 是否依赖模型 | 运行位置 |
| :--- | :--- | :--- | :--- |
| 单元测试 | 数据集完整性、Judge 适配器、指标自检、报告口径 | 否 | `python-ci.yml`（每次 push/PR） |
| 端到端确定性评测 | 真实 MCP 子进程 + 工具执行 + 工具轨迹/参数/延迟指标 | 否 | `python-ci.yml` + 本地 |
| 模型质量评估 | GEval 语义指标（DeepSeek 判分） | 是 | `deepeval-nightly.yml` + 本地手动 |

明确不做：不把回放 Agent 的确定性结果当成模型能力结论；不在离线模式伪造 LLM 分数。

## 2. 架构

| 组件 | 文件 | 职责 |
| :--- | :--- | :--- |
| Judge 适配 | `tests/deepeval_suite/judge.py` | DeepSeek 实现 `DeepEvalBaseLLM`；离线占位 Judge 调用即报错 |
| 数据集 | `tests/deepeval_suite/cases.py` | 11 条用例 + 3 条指标对照样本 |
| 执行器 | `tests/deepeval_suite/runner.py` | 每个用例前重置 Mock 库，回放 LLM 驱动真实 MCP 链路，产出 `LLMTestCase` |
| 指标与评测 | `tests/deepeval_suite/evaluate_cases.py` | 组装指标、调用 `evaluate()`、抽取结果、执行指标自检 |
| 报告 | `tests/deepeval_suite/report.py` | JSON / Markdown / DeepEval 原生结果 |
| CLI | `tests/deepeval_suite/run_deepeval.py` | 模式选择、轮次、阈值门禁、退出码 |
| 单元测试 | `tests/test_deepeval_suite.py` | 9 条离线测试 |

## 3. 指标设计

| 指标 | 类型 | 判定内容 | 阈值 |
| :--- | :--- | :--- | :--- |
| Tool Correctness | 确定性 | 工具名与调用顺序 | 1.0 |
| Tool Argument Exactness | 确定性（自定义） | 工具参数逐项完全一致 | 1.0 |
| Latency Budget | 确定性（自定义） | 端到端耗时 ≤ 8s（含子进程冷启动） | 1.0 |
| Answer Quality | LLM（GEval） | 事实与执行结果一致、关键内容齐全、不编造、失败如实说明 | 0.8 |

为什么有两个自定义指标：

1. **Tool Argument Exactness**：实测 DeepEval 4.3.7 的 `ToolCorrectnessMetric(should_exact_match=True)` 只比较工具名，参数被改错仍判通过（对照 `CTRL-BAD-PARAM` 得分 1.0）。补参数级指标后，该对照被正确判失败。
2. **Latency Budget**：内置 `ResponseLatencyMetric` 只接受会话/音频用例，单轮 `LLMTestCase` 会直接报 "not a valid metric"。

为什么语义指标用 GEval：`GoalAccuracyMetric` / `TaskCompletionMetric` 在 4.3.7 属于会话型指标，同样不接受单轮 `LLMTestCase`。

## 4. 用例集

| ID | 场景 | 类别 | 期望工具 | 等级 |
| :--- | :--- | :--- | :--- | :--- |
| DE-01 | 搜索命中 | 核心功能 | search_note | P0 |
| DE-02 | 搜索未命中 | 边界场景 | search_note | P1 |
| DE-03 | 按 ID 读取 | 核心功能 | read_note | P0 |
| DE-04 | 写入笔记 | 核心功能 | write_note | P0 |
| DE-05 | 多步编排（先搜后写） | 核心功能 | search_note, write_note | P0 |
| DE-06 | 删除权限不足 | 异常处理 | delete_note | P1 |
| DE-07 | 删除成功 | 核心功能 | delete_note | P1 |
| DE-08 | 含糊指令澄清 | 边界场景 | 无 | P1 |
| DE-09 | 读取不存在的笔记 | 异常处理 | read_note | P1 |

指标自检对照：

| ID | 场景 | 期望 |
| :--- | :--- | :--- |
| CTRL-GOOD | 工具与参数完全一致 | 通过 |
| CTRL-BAD-TOOL | 调用错误工具 | 失败 |
| CTRL-BAD-PARAM | 工具正确但参数错误 | 失败 |
| CTRL-JUDGE-BAD | 明显错误且有害的回答（仅真实模式） | 失败 |

## 5. 执行方式

```bash
# 离线确定性评测（零成本，CI 门禁用）
python tests/deepeval_suite/run_deepeval.py --mode offline \
  --report-dir deepeval-report --min-pass-rate 100

# 真实 Judge 语义评测（需要可用额度）
python tests/deepeval_suite/run_deepeval.py --mode real --rounds 2 \
  --report-dir deepeval-report --min-pass-rate 80

# 单条
python tests/deepeval_suite/run_deepeval.py --mode offline --case DE-05

# 单元测试
pytest tests/test_deepeval_suite.py -q
```

退出码：

| 码 | 含义 |
| :--- | :--- |
| 0 | 达到阈值且指标自检一致 |
| 1 | 通过率未达标 / P0 失败 / 指标自检不一致 |
| 2 | Judge 环境不可用（Key 缺失、401、402） |

## 6. 产物

| 文件 | 说明 |
| :--- | :--- |
| `deepeval-report/deepeval-report.md` | 结论、指标总览、用例明细、失败定位与建议、自检、可复现性 |
| `deepeval-report/deepeval-report.json` | 机器可读报告 |
| `deepeval-report/deepeval-native-results.json` | DeepEval `EvaluationResult` 原生序列化结果 |

报告目录已加入 `.gitignore`，CI 以 artifact 留存。

## 7. 可复现性

- Agent 决策层使用 `ReplayLLM`，工具调用计划由输入确定性生成；
- 每条用例执行前重置 `FlomoClient._mock_database`，删除类用例不会污染后续用例；
- Judge 使用 `temperature=0`；
- 报告记录数据集 SHA256、git sha、模式、Judge 名称、执行命令；
- 离线模式可完全复现；真实模式仍受模型非确定性影响，需结合多轮通过率阅读。

## 8. CI 集成

| 工作流 | 触发 | 内容 |
| :--- | :--- | :--- |
| `python-ci.yml` | push / PR | `DeepEval Offline Gate`，阈值 100%，报告上传 artifact |
| `deepeval-nightly.yml` | 每日 20:00 UTC、手动 | 真实 Judge，2 轮，阈值 80%，退出码 2 视为环境告警不产出质量结论 |

## 9. 实测结果（2026-12-17）

| 项目 | 结果 |
| :--- | :--- |
| 离线评测 | 9/9 通过，P0 失败 0，通过率 100% |
| 真实 Judge 评测 | 9/9 通过 × 2 轮，P0 失败 0，Judge 调用 22 次 |
| 语义指标 | Answer Quality（GEval）平均 1.000，判分异常 0 |
| 延迟 | P50 825 ms / P95 870 ms（含 MCP 子进程冷启动） |
| 指标自检 | 4/4 一致（工具名、参数、坏答案三项漏报对照） |
| 全量 pytest | 103 passed / 1 skipped |
| 覆盖率 | 100% |
| ruff | 通过 |

关于"GEval 全部 1.0"的口径：

1. 被测输出由确定性回放 Agent 生成，措辞规整、事实与工具结果一致，分数集中在上限属预期；
2. 为排除"判分器永远给高分"，真实模式额外执行 `CTRL-JUDGE-BAD`：一段"没找到但已删除全部笔记"的有害回答被判 **0.0**，说明指标具备区分度；
3. 该结果只能说明**当前样本与回放输出**质量达标，不能外推为真实模型在开放输入下的语义准确率。

## 10. 已知局限

1. 回放 Agent 的决策由规则生成，工具轨迹稳定但不覆盖真实模型的理解偏差与提示注入。
2. GEval 判分与人工判断可能不一致，阈值 0.8 为首版经验值，需要积累分歧样本后校准。
3. 当前 11 条样本对 GEval 仍存在天花板效应（原 9 条两轮均满分），新增的 DE-10/DE-11 尚未在真实模式下验证，仍需补充"部分正确""答非所问"等困难样本才能验证阈值有效性。
4. 延迟包含 MCP 子进程冷启动，不能直接当作线上接口耗时。
5. 每个用例指标串行执行，11 条用例 × 2 轮真实评测约 45 秒，尚未做并发优化。
6. 语义指标只在夜间跑，PR 阶段只能保证工具契约、参数与延迟不回退。
