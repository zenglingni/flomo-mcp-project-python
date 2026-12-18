# LangSmith 可观测性与实验测试平台 —— 观测报告

- 报告时间：2026-12-18
- 被测对象：`langchain-implementation/`（server / flomo / client）
- 实验数据来源：本机真实运行（`reports/experiment-local-20261218-145117.json`、`reports/experiment-cloud-20261218-150139.json`、`traces/traces-20261218.jsonl`）
- 云端状态：**已执行** — Dataset `flomo-langchain-core-cases`（11 条），实验 A/B 两组，trace 项目 `flomo-langchain-observability`；详见第 7 节
- 云端控制台：<https://smith.langchain.com/o/a8735f28-e140-4e59-99ff-b84bcae932d5/projects>

## 1. 结论摘要

| 项目 | 结论 |
| :--- | :--- |
| 接入层可用性 | 已交付 `bootstrap.py`，`configure_tracing()` + `run_config()` 两处即可让新模块接入统一观测（标签 `flomo/<module>/<name>`） |
| A/B 功能一致性 | **A（直接调用）与 B（LangChain 链）通过率均 100%**（11/11），错误语义 100% 匹配，无功能回归 |
| A/B 性能差异 | B 平均耗时 **0.893ms**，A 为 **0.018ms**，链式编排引入约 **+0.875ms** 固定开销（绝对值仍 <1ms）；B 的 p95 受冷启动影响达 **4.498ms** |
| 异常点 | 首条写用例出现 **204.02ms** 冷启动尖峰（Pydantic/LangChain 首次构建），非业务逻辑问题 |
| 观测数据完整性 | 66 条本地 trace 全量落盘，字段含输入/输出/耗时/错误/标签；云端 trace 项目已可查询 54 条 run（含子步骤与 error 状态） |
| 云端实验 | A=`flomo-A_direct-6b6326ae`、B=`flomo-B_langchain_chain-00abd892`，各 11 行；correctness 与 error_semantics 均为 1.0，B 的 latency_budget=0.9091（1 条冷启动超 50ms） |
| 云端阻断处理 | 首次执行时出网受限导致降级本地；网络恢复后补跑成功，结果见 7.2 |

## 2. 接入配置

### 2.1 环境变量（`langsmith-observability/.env`，已被 `.gitignore` 覆盖）

| 变量 | 值 | 说明 |
| :--- | :--- | :--- |
| `LANGCHAIN_TRACING_V2` | `true` | 打开 LangChain 自动追踪 |
| `LANGCHAIN_ENDPOINT` | `https://api.smith.langchain.com` | 云端地址 |
| `LANGCHAIN_API_KEY` | `lsv2_pt_****97` | 密钥只存在本地 `.env`，日志统一脱敏（`masked_key`） |
| `LANGCHAIN_PROJECT` | `flomo-langchain-observability` | 项目名 |
| `LANGCHAIN_TIMEOUT_S` | `10` | 云端请求超时 |

### 2.2 接入方式（新模块零重复配置）

```python
from bootstrap import configure_tracing, run_config

configure_tracing()                                   # 进程启动时一次
config = run_config("my-module", "my_chain", experiment="v1")
await chain.ainvoke(payload, config=config)           # 自动带上统一 tags/metadata
```

标签规范：`flomo` → `<module>` → `<run_name>`（可选 `experiment:<name>`），LangSmith 侧可直接按段过滤。

## 3. 观测维度覆盖（对应需求 2）

| 维度 | 采集方式 | 状态 |
| :--- | :--- | :--- |
| 输入 / 输出内容 | LangChain trace 自动采集；本地 trace 存 `inputs`/`outputs` | 已覆盖 |
| 执行耗时 | trace 自带 + 本地 `latency_ms` 双记录 | 已覆盖 |
| 中间步骤状态 | `astream_events(v2)` 的 `on_chain_start/end`（validate/submit/finalize…） | 已覆盖 |
| 错误堆栈/类型 | 异常类型 + message（本地 500 字符截断）；云端保留完整栈 | 已覆盖（本地截断） |
| token 消耗 | 链路当前无 LLM 调用 → 评估器返回 `score=None` + "不适用" | 不适用（有 LLM 后可直接启用） |
| 资源消耗 | 本地实验记录耗时分布；内存/句柄未纳入本轮 | 部分覆盖（缺口见第 9 节） |

## 4. 数据集与用例（对应需求 3）

数据集：`flomo-langchain-core-cases`，11 条，覆盖 4 正常 / 4 边界 / 3 异常（另有 1 条删除正常流）。

| case_id | tool | 输入 | 期望 | 优先级 |
| :--- | :--- | :--- | :--- | :--- |
| write_ok | write_note | `"观测体系写入 #AI"` | 成功 | P0 |
| write_tags | write_note | `"多标签写入 #AI #测试"` | 成功 | P0 |
| write_blank | write_note | `"   "` | `invalid_request` | P1 |
| search_hit | search_note | `AI` | total=1, first_id=1 | P0 |
| search_tag | search_note | `技术` | total=1 | P1 |
| search_miss | search_note | `不存在的关键词` | total=0 | P1 |
| search_blank | search_note | `""` | `invalid_request` | P1 |
| read_ok | read_note | `id=1` | 正文含 `#AI` | P0 |
| read_missing | read_note | `id=999` | `note_not_found` | P0 |
| delete_forbidden | delete_note | `id=3` | `permission_denied` | P0 |
| delete_ok | delete_note | `id=2` | 成功 | P0 |

数据集同时导出为 `datasets/flomo-langchain-core-cases.json`，云端创建脚本幂等（已存在的 case_id 不重复灌入）。

## 5. 评估指标（对应需求 4）

| 指标 | 口径 | 结果 |
| :--- | :--- | :--- |
| correctness | 期望成功时字段级匹配（total / first_id / content_contains） | A=100%，B=100% |
| error_semantics | 期望失败时错误码精确匹配 | A=100%，B=100% |
| latency_budget | 单次 ≤50ms 记 1 | A=100%，B=100% |
| token_efficiency | 无 LLM 调用 → `None`（不适用，不参与均值） | 标记不适用 |

## 6. A/B 实验结果与瓶颈分析

### 6.1 汇总（真实数据）

| 变体 | 通过率 | 正确率 | 错误语义 | 平均耗时 | p95 | max |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| A_direct | 100% | 100% | 100% | 0.018ms | 0.06ms | 0.06ms |
| B_langchain_chain | 100% | 100% | 100% | 0.893ms | 4.498ms | 4.498ms |

### 6.2 瓶颈定位

1. **链式开销是主要成本**：B 比 A 平均多 0.875ms，全部来自 `RunnableSequence` + 事件系统的固定成本，而非业务逻辑；对 SSE 场景可接受，对高频内部调用需要评估。
2. **冷启动尖峰**：首条写用例 204.02ms，随后同用例回落到 2–6ms，原因是首次触发 Pydantic Schema 与 LangChain 链/事件器初始化。**建议进程启动时预热**（执行一次内存 mock 调用），避免线上首个真实请求承担 200ms 级延迟。
3. **单次构建链的额外成本**：实验变体每次调用都 `build_chain`，测量值包含构建开销；生产 server 已在导入期构建并复用，实际线上开销应更接近热态 0.9ms 而非 4.5ms。
4. **本地 trace 写盘**：JSONL 追加写未观测到 >1ms 的额外抖动，当前量级可接受；高 QPS 下建议改批量缓冲。

## 7. 云端执行状态（已执行）

### 7.1 执行记录

首次执行时本机出网受限（LangSmith/GitHub/PyPI 全部 `http=000`），实验降级本地；网络恢复后补跑成功：

| 能力 | 代码位置 | 状态 | 云端产物 |
| :--- | :--- | :--- | :--- |
| Dataset + 11 条用例 | `datasets.create_or_get_dataset` | 已执行（幂等，二次运行复用） | `flomo-langchain-core-cases`（dataset id `a4234df0-92ea-4bab-beb8-33772237adab`） |
| 云端 A/B Experiment | `run_experiments.run_cloud`（`aevaluate`） | 已执行 | A=`flomo-A_direct-6b6326ae`，B=`flomo-B_langchain_chain-00abd892` |
| 云端自定义评估器 | `run_cloud` 内 3 个适配器 | 已执行 | correctness / error_semantics / latency_budget 均已产出评分 |
| Trace 自动上传 | `bootstrap.configure_tracing` | 已执行 | 项目 `flomo-langchain-observability` 可查到链与子步骤 run |

### 7.2 云端实验结果（真实数据）

| 实验 | 行数 | correctness | error_semantics | latency_budget |
| :--- | ---: | ---: | ---: | ---: |
| flomo-A_direct-6b6326ae | 11 | 1.0 | 1.0 | 1.0 |
| flomo-B_langchain_chain-00abd892 | 11 | 1.0 | 1.0 | 0.9091 |

对比结论：两变体在云端与本地结论一致——**功能与错误语义 100% 对齐**；唯一差异是 B 有 1 条用例超过 50ms 延迟预算（写链冷启动，与第 6.2 节 204ms 尖峰同源）。

### 7.3 云端 trace 抽样核验

| 观测项 | 实测结果 |
| :--- | :--- |
| 可查询 run 数 | 54 条（SDK 单页上限 100，非全量） |
| 步骤可见性 | `validate` / `submit` / `submit_write` / `finalize` / `search` / `write_note` 等子步骤均独立成 run |
| 错误捕获 | 12 条 run 状态为 `error`，对应 `delete_note`(403) / `read_note`(404) / `write_note`(config) / `validate` 等预期失败用例，非线上故障 |
| 标签规范 | 抽样 run tags：`['experiment:ab-local', 'delete_note', 'flomo', 'langchain-implementation']`，与约定一致 |
| 耗时分布 | 平均 4.95ms，最大 113.72ms（冷启动），与本地结论吻合 |

复跑命令：

```bash
.venv/bin/python langsmith-observability/run_experiments.py --mode cloud
# 控制台：project=flomo-langchain-observability
# 数据集对比页：https://smith.langchain.com/o/a8735f28-e140-4e59-99ff-b84bcae932d5/datasets/a4234df0-92ea-4bab-beb8-33772237adab/compare
```

## 8. 优化建议（含验证方式）

| 优先级 | 动作 | 怎么做 | 如何验证 |
| :--- | :--- | :--- | :--- |
| P0 | 链路预热 | 服务启动时用 mock 数据执行一次 write/search | 首条请求延迟从 ~204ms 降到 <10ms（复跑实验看 max） |
| P1 | 链缓存复用 | 按 tool 缓存 chain（server 已这么做，实验脚本也应改） | B 变体 p95 从 4.498ms 降到 ~1ms |
| P2 | 补 token 指标 | 引入 LLM 节点后，评估器已支持 tokens 字段 | `token_efficiency` 由 `None` 变为数值 |
| P2 | trace 批量落盘 | 本地 recorder 改 100 条/批或 1s 定时 flush | 压测 1000 QPS 下写盘耗时占比 <5% |
| P2 | CI 纳管 | 增加 job：`pytest langsmith-observability/tests` | 流水线出现该 job 且绿灯 |

## 9. 盲区与风险

- **云端结论为单轮**：A/B 各 11 行、单次重复，延迟评分受冷启动影响；容量与稳定性结论需要多轮重复（`num_repetitions`）后再下。
- **样例量小**：11 条用例，性能结论有冷启动污染，不构成容量结论。
- **无 LLM 调用**：token 与"响应质量"类语义评估无法体现，当前"质量"以字段级断言代替。
- **资源维度缺口**：未采集内存/句柄/CPU；如需，建议在实验器里加 psutil 采样。
- **密钥管理**：密钥仅在本地 `.env`（已 gitignore），日志脱敏；若用于 CI，应改为仓库 Secret，禁止入库。
- **单机环境**：所有延迟数字来自本机回环 + mock 上游，不代表真实 flomo 网络耗时。
- **trace 抽样非全量**：云端 run 统计受 SDK 单页 100 条限制，54 条为抽样视角，不能等同于项目总 run 数。
