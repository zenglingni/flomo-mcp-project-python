# langsmith-observability —— LangSmith 接入层 / 数据集 / 评估器 / A/B 实验

> 本模块是 `flomo-mcp-project-python` 的**可观测性与离线评估子工程**：
> 不改动任何既有模块，只在旁边补上「统一追踪接入 + 结构化数据集 + 自定义指标 + A/B 执行器」。
> 所有数字均来自本目录 `reports/` 下的真实运行产物，未做任何估算。

## 1. 定位

| 能力 | 落点 | 说明 |
| :--- | :--- | :--- |
| 观测接入层 | `bootstrap.py` | `.env`/环境变量装载、`LANGCHAIN_*` 装配、统一标签规范、云端 Client、本地 JSONL 兜底、云端可达性探测 |
| 数据集 | `datasets.py` | 11 条结构化用例（唯一事实来源），导出 JSON + 幂等创建云端 Dataset |
| 自定义评估器 | `evaluators.py` | `correctness` / `error_semantics` / `latency_budget` / `token_efficiency` 四个纯函数指标 |
| A/B 实验执行器 | `run_experiments.py` | A（直调 Service）vs B（LangChain 链），`local` / `cloud` / `auto` 三模式，产出报告 JSON |

设计原则一句话：**同一份用例、同一套评估器、同一个口径**，本地跑与云端 Experiment 跑出的分数可以逐条对比。

## 2. 目录结构与文件职责

```
langsmith-observability/
├── README.md                 # 本文档
├── bootstrap.py              # 接入层：配置、标签、Client、本地 trace、可达性探测
├── datasets.py               # 11 条用例定义 + Dataset 导出/幂等创建
├── evaluators.py             # 四项纯函数指标 + 错误码归一化
├── run_experiments.py        # A/B 执行器（local / cloud / auto）
├── requirements.txt          # 子工程依赖（langsmith / langchain-core / pytest）
├── .gitignore                # 忽略 traces/、.env、__pycache__
├── .env                      # 本地密钥（不入库，需自行创建）
├── datasets/
│   └── flomo-langchain-core-cases.json   # 由 dump_dataset_json() 生成的数据集快照
├── reports/
│   ├── experiment-local-*.json           # 本地 A/B 报告
│   ├── experiment-cloud-*.json           # 云端 A/B 报告
│   └── observability-report.md           # 观测报告（瓶颈、异常点、优化建议）
├── tests/
│   └── test_observability.py             # 8 条完全离线自检
└── traces/                               # 本地兜底 trace（JSONL，按天分文件，不入库）
```

| 文件 | 关键符号 | 职责 |
| :--- | :--- | :--- |
| `bootstrap.py` | `load_settings`、`configure_tracing`、`run_config`、`LocalTraceRecorder`、`cloud_available` | 把"配置→追踪→标签→兜底"收在一处，新模块零重复配置 |
| `datasets.py` | `ExperimentCase`、`CASES`、`dump_dataset_json`、`create_or_get_dataset` | 用例是代码里的常量，JSON 与云端 Dataset 都是它的派生产物 |
| `evaluators.py` | `normalize_error`、`evaluate_all` 及四个单项评估器 | 纯函数、0/1 二值、`score=None` 表示"不适用" |
| `run_experiments.py` | `invoke_direct`、`invoke_chain`、`run_case`、`summarize`、`run_local`、`run_cloud`、`main` | 变体执行、指标聚合、报告落盘、降级处理 |
| `tests/test_observability.py` | 8 个 `test_*` | 覆盖配置/脱敏、标签、trace 落盘、指标口径、异常归一、数据集结构、本地 A/B、云端探测 |

## 3. 安装

依赖装进仓库根的虚拟环境 `.venv`（不新建环境，避免与主工程重复解析依赖）：

```bash
# 1) 主工程依赖（httpx / pydantic / langchain 等由主工程提供）
.venv/bin/pip install -r requirements.txt

# 2) 子工程依赖（langsmith / langchain-core / pytest）
.venv/bin/pip install -r langsmith-observability/requirements.txt
```

`requirements.txt` 内容与用途：

| 依赖 | 用途 |
| :--- | :--- |
| `langsmith>=0.18` | `Client`、`aevaluate`、Dataset/Experiment |
| `langchain-core>=0.3,<0.4` | 链与 `RunnableConfig`（被 `langchain-implementation/` 直接引用） |
| `pytest>=8.0` | 离线自检 |

## 4. 配置

### 4.1 `.env` 四项必填

在 `langsmith-observability/.env` 填写（该文件已被 `.gitignore` 覆盖）：

```dotenv
LANGCHAIN_TRACING_V2=true
LANGCHAIN_ENDPOINT=https://api.smith.langchain.com
LANGCHAIN_API_KEY=lsv2_pt_xxxxxxxxxxxxxxxxxxxx
LANGCHAIN_PROJECT=flomo-langchain-observability
# 可选：云端请求超时（秒），默认 10
LANGCHAIN_TIMEOUT_S=10
```

| 变量 | 作用 | 缺失后果 |
| :--- | :--- | :--- |
| `LANGCHAIN_TRACING_V2` | 追踪总开关（`1/true/yes` 视为开） | 默认 `true`，但没有 key 时会被强制压成 `false` |
| `LANGCHAIN_ENDPOINT` | 云端 API 地址 | 默认官方 SaaS；私有化需改 |
| `LANGCHAIN_API_KEY` | 鉴权密钥 | `get_client()` 抛 `RuntimeError`；`--mode cloud` 不可用 |
| `LANGCHAIN_PROJECT` | 项目名，所有 run/trace 归属 | 默认 `flomo-langchain-observability` |

加载优先级（以实现为准）：**已 export 的环境变量 > 仓库根 `.env` > 模块 `.env` > 代码默认值**。
两个文件都会读，但遍历顺序是"仓库根 → 模块"且不覆盖已存在的键，所以同名键以仓库根为准。
实现是自写的极简解析（不引入 `python-dotenv`），只支持 `KEY=VALUE` 单行写法。

### 4.2 密钥安全

- 密钥**只允许**出现在本地 `.env` 或 CI Secret，**禁止入库**（`.gitignore` 已覆盖 `.env`）；
- 代码内任何日志/报告只输出 `LangSmithSettings.masked_key`（前 8 位 + `...` + 后 4 位）；
- 本 README、测试断言、报告 JSON 中都不出现完整密钥。

### 4.3 新模块接入：两行

```python
from bootstrap import configure_tracing, run_config

configure_tracing()  # ① 进程启动时一次（必须早于 import langchain_core）
config = run_config("my-module", "my_chain", experiment="v1")  # ② 每次调用
await chain.ainvoke(payload, config=config)
```

`run_config` 产出：

```python
{
    "run_name": "my_chain",
    "tags": ["flomo", "my-module", "my_chain", "experiment:v1"],
    "metadata": {"module": "my-module"},
}
```

标签规范固定为 `flomo` → `<module>` → `<name>`，可选追加 `experiment:<name>`；
LangSmith 控制台可按这三段任意组合过滤，历史 run 不会因为模块改名而失联。

## 5. 数据集与用例矩阵

数据集名 `flomo-langchain-core-cases`，共 **11 条**；分布为 **写 3 / 搜 4 / 读 2 / 删 2**。
内存 mock 种子库：`id=1` 为含 `#AI` 的笔记、`id=2` 可删、`id=3` 只读；
每条写/删用例执行后都会 `reset_mock_database()`，保证用例间互不影响。

| # | case_id | tool | 输入 | 期望 | 类型 | 优先级 |
| ---: | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | `write_ok` | write_note | `观测体系写入 #AI` | 成功 | 正常 | P0 |
| 2 | `write_tags` | write_note | `多标签写入 #AI #测试` | 成功 | 正常（多标签） | P0 |
| 3 | `write_blank` | write_note | `"   "` | `invalid_request` | 异常（校验） | P1 |
| 4 | `search_hit` | search_note | `AI` | `total=1` 且 `first_id=1` | 正常 | P0 |
| 5 | `search_tag` | search_note | `技术` | `total=1` | 边界（标签检索） | P1 |
| 6 | `search_miss` | search_note | `不存在的关键词` | `total=0` 且不报错 | 边界（空结果仍算成功） | P1 |
| 7 | `search_blank` | search_note | `""` | `invalid_request` | 异常（校验） | P1 |
| 8 | `read_ok` | read_note | `id=1` | 正文含 `#AI` | 正常 | P0 |
| 9 | `read_missing` | read_note | `id=999` | `note_not_found` | 异常（404） | P0 |
| 10 | `delete_forbidden` | delete_note | `id=3` | `permission_denied` | 异常（403 / 权限边界） | P0 |
| 11 | `delete_ok` | delete_note | `id=2` | 成功 | 正常 | P0 |

分布小结：

- 按业务：写 3、搜 4、读 2、删 2；
- 按结果：期望成功 7 条、期望失败 4 条；
- 按性质：正常流 5 条、边界 2 条（标签检索、空结果）、异常 4 条（2 条校验、1 条 404、1 条 403）；
- 按优先级：P0 共 7 条（核心链路 + 关键错误码），P1 共 4 条（边界与校验）。

用例的两种消费方式（**同一份定义**）：

- 本地：`run_experiments.run_local()` 直接遍历 `datasets.CASES`；
- 云端：`dump_dataset_json()` 导出 `datasets/flomo-langchain-core-cases.json`，
  由 `create_or_get_dataset()` 幂等灌入 LangSmith（已存在的 `case_id` 不重复写入）。

## 6. 指标定义

四个指标都是纯函数，输出 LangSmith 标准结构 `{"key", "score", "comment"}`。

| 指标 | 口径 | 取值 | 何时为 `None` |
| :--- | :--- | :--- | :--- |
| `correctness` | 期望成功时对 `output` 做字段级断言（`total` / `first_id` / `content_contains` / `message_contains`）；期望失败时**不表态**，固定记 1 | 1 / 0 | 不会为 None |
| `error_semantics` | 期望失败时错误码必须**精确匹配**；期望成功时不得报错（错误码由 `normalize_error` 归一） | 1 / 0 | 不会为 None |
| `latency_budget` | 单次调用耗时 `≤ 50ms`（`DEFAULT_LATENCY_BUDGET_MS`）记 1，超预算记 0；`comment` 带实测值 | 1 / 0 | 不会为 None |
| `token_efficiency` | 读取 `actual.tokens`；无数据时标"不适用"；有数据时按 `input+output` 总量给出 1 | 1 / None | **当前链路无 LLM 调用 → 恒为 None** |

口径细节与理由：

1. **失败用例 correctness 记 1**：错误码是否正确已由 `error_semantics` 单独衡量，
   若两处都扣分，同一缺陷会被重复计入，通过率会被双重惩罚、失去可比性。
2. **错误码精确匹配**：错误码是 API 契约（前端/上游按码分支处理），
   "确实失败了但报错码不对"属于契约破坏，同样记 0。
3. **token 指标为何可能是 `None`**：本项目链路（写/搜/读/删）全程无 LLM 调用，
   `tokens` 恒为 `None`。记 0 分会被误读为"token 浪费"、记 1 分是假数据，
   因此返回 `None` 并在聚合时跳过（详见 `evaluators.py` 模块 docstring）。
4. **`evaluate_all` 顺序是契约**：固定为 `[correctness, error_semantics,
   latency_budget, token_efficiency]`，`run_experiments` 按下标取用，调整顺序必须同步改调用方与测试。
5. **延迟预算 50ms 的来历**：本机 A 变体均值约 0.02ms、B 变体约 0.9ms，
   50ms 只会拦下冷启动级尖峰，不会因抖动误杀正常用例；换真实网络环境需重设。

## 7. 运行方式

```bash
# 本地（不触网，推荐默认使用）
.venv/bin/python langsmith-observability/run_experiments.py --mode local

# 云端（会写 Dataset/Experiment/trace，需要出网 + 有效密钥）
.venv/bin/python langsmith-observability/run_experiments.py --mode cloud

# 自动：先探测云端可达性，可达走 cloud，否则降级 local
.venv/bin/python langsmith-observability/run_experiments.py --mode auto
```

| 模式 | 网络 | 产物 | 适用场景 |
| :--- | :--- | :--- | :--- |
| `local` | 不触网（`api_url=https://mock.test` 走内存 mock），并强制 `LANGCHAIN_TRACING_V2=false` | `reports/experiment-local-<时间戳>.json` + `traces/*.jsonl` | 日常开发、CI、评审复现 |
| `cloud` | 需出网与有效密钥；会创建/复用 Dataset、上传 trace、生成两组 Experiment | `reports/experiment-cloud-<时间戳>.json` | 需要平台留痕、对比页展示时 |
| `auto` | 先用 `cloud_available` 做 DNS + TCP:443 探测 | 取决于探测结果 | 不确定网络环境时 |

注意事项：

1. `cloud` 模式有成本与数据副作用（云端留痕），**评审/回归只用 `local` 或离线测试**；
2. `auto` 的探测只验证网络可达，**不验证密钥**；密钥无效时会在实际调用处失败并降级；
3. 任何模式下 A/B 的写入地址都是内存 mock，不会打到真实 flomo；
4. 云端异常统一降级本地，报告会带 `degraded_from` 字段记录原本期望的模式；
5. 报告文件名用**实际执行模式**，所以"cloud 失败降级"产出的是 `experiment-local-*.json` + `degraded_from: "cloud"`。

## 8. 测试步骤

### 8.1 可复制命令

```bash
# 离线自检（强制 LANGCHAIN_TRACING_V2=false，不发云端请求）
.venv/bin/python -m pytest langsmith-observability/tests -v
# 预期：8 passed

# 静态检查（仓库根 ruff.toml：E4/E7/E9/F/I）
.venv/bin/ruff check langsmith-observability
# 预期：All checks passed!
```

### 8.2 离线自检覆盖点（8 条）

| # | 测试 | 覆盖点 |
| ---: | :--- | :--- |
| 1 | `test_settings_loaded_and_masked` | 配置能从 `.env` 读出；`masked_key` 不含完整密钥 |
| 2 | `test_run_config_tag_convention` | 标签顺序 `flomo → module → name`，`experiment:<name>` 追加在末尾 |
| 3 | `test_local_recorder_writes_trace` | 成功/失败都落盘，含 `error.type`、`latency_ms`、统一标签前缀 |
| 4 | `test_evaluators_scoring` | 四项指标口径：失败用例 correctness=1、超预算 latency=0、token=None |
| 5 | `test_error_normalization` | `ValidationError → invalid_request`、自定义 `code` 直取、未知异常 → `internal_error` |
| 6 | `test_dataset_export_structure` | 导出 11 条；`inputs={tool,payload}`；`outputs` 必含 `expected` |
| 7 | `test_local_ab_experiment_runs` | 本地 A/B 可执行、两变体 pass_rate=100%、平均延迟 > 0 |
| 8 | `test_cloud_probe_returns_bool` | 探测恒返回 `bool`（离线也不抛异常），保证 `auto` 不崩 |

说明：第 1 条依赖真实 `.env`（断言 `lsv2_pt_` 前缀）；在无密钥的 CI 上需注入 Secret 或改为只断言"脱敏不泄露"。

### 8.3 本地 A/B（不触网）

```bash
.venv/bin/python langsmith-observability/run_experiments.py --mode local
```

实测（`reports/experiment-local-20261218-145117.json`）：

| 变体 | 通过率 | correctness | error_semantics | avg | p95 | max |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `A_direct` | 100% | 100% | 100% | 0.018ms | 0.06ms | 0.06ms |
| `B_langchain_chain` | 100% | 100% | 100% | 0.893ms | 4.498ms | 4.498ms |

## 9. 已产出的云端实验结果

来源：`reports/experiment-cloud-20261218-150139.json`（与根 `README.md` 第
「LangSmith 可观测性与 A/B 实验」节记录一致）：

| 实验 | 行数 | correctness | error_semantics | latency_budget |
| :--- | ---: | ---: | ---: | ---: |
| `flomo-A_direct-6b6326ae` | 11 | 1.0 | 1.0 | 1.0 |
| `flomo-B_langchain_chain-00abd892` | 11 | 1.0 | 1.0 | 0.9091 |

读法：

- **功能与错误语义完全对齐**：两变体 11/11 通过，correctness 与 error_semantics 均为 1.0；
- **B 唯一失分在延迟**：0.9091 ≈ 10/11，对应用户首条写用例的冷启动尖峰
  （`reports/observability-report.md` 记录同源本地尖峰 204.02ms），非业务逻辑问题；
- **结论边界**：这是**单轮、每变体 11 行**的运行，只足以支撑"功能对齐"与"链开销约 +0.9ms"
  这类方向性判断；**不构成容量、稳定性或 SLA 结论**，需要多轮重复
  （`num_repetitions`）与更大样本后才能下容量结论。

配套观测文档见 `reports/observability-report.md`（含 66 条本地 trace、54 条云端 run
抽样、瓶颈与优化建议）。

## 10. 常见问题排查

| 现象 | 原因 | 处理 |
| :--- | :--- | :--- |
| 报 `RuntimeError: 缺少 LANGCHAIN_API_KEY` | `.env` 未创建或 key 为空 | 在 `langsmith-observability/.env` 填 `LANGCHAIN_API_KEY`；仅需本地实验时改用 `--mode local` |
| `test_settings_loaded_and_masked` 失败 | 同上，测试断言 key 非空且以 `lsv2_pt_` 开头 | 补 `.env`，或在 CI 注入 Secret 后改造该断言 |
| 云端不可达 / 请求超时 | 网络受限、代理、DNS 失败 | 用 `--mode auto`（自动降级）或显式 `--mode local`；用 `cloud_available(timeout_s=2)` 先手工探活 |
| 云端报错后自动变本地 | `main()` 捕获异常并降级，属预期设计 | 看报告里的 `degraded_from` 字段确认原始模式；本地 trace 与报告仍完整 |
| LangSmith 控制台看不到 run | ① `configure_tracing()` 调用晚于 `import langchain_core`；② 直接调 `service.*` 而没有走链；③ 调链时没传 `config=` | 把 `configure_tracing()` 放到进程启动最前面；用 `invoke_chain` 或自行 `chain.ainvoke(payload, config=run_config(...))` |
| 标签缺失 / 过滤不到 | 绕过了 `run_config`，或用了自定义 tags 覆盖 | 统一用 `run_config(module, name, experiment)`；标签前三段顺序不要改 |
| 评估器返回 `None` | `token_efficiency` 在无 LLM 调用时返回 `None`（设计如此） | 属正常；聚合已跳过 `None`。接入 LLM 后确认 `actual.tokens` 有值即可出现数值 |
| `latency_budget` 偶发 0 分 | 首次调用冷启动（Pydantic/链/事件器初始化） | 属预期；进程启动时预热一次，或看 `avg`/`max` 而非单条判定 |
| `KeyError` / `未知工具` | 用例里的 `tool` 不在四个工具内 | 检查 `datasets.CASES` 与 `build_chain` 的键是否一致 |
| Windows/非 UTF-8 环境中文乱码 | 读写统一用 UTF-8（`ensure_ascii=False`） | 用支持 UTF-8 的终端查看报告 |

## 11. 已知限制

1. **单轮小样本**：11 条用例、单次执行，延迟结论受冷启动污染，不具备统计意义与容量含义。
2. **链开销测量偏保守**：B 变体每次调用都重新 `build_chain`，测量值含构建开销；
   生产 server 在导入期构建并复用，热态开销应低于报告中的 p95。
3. **无 LLM 调用**：`token_efficiency` 恒为 `None`；"质量"目前以字段级断言代替语义评估。
   且该指标在有 token 数据时**没有阈值**，只要存在数据即记 1，接入 LLM 后需补预算逻辑。
4. **可达性探测较粗**：`cloud_available` 硬编码 TCP 443、只验证网络不验证密钥；
   私有化 endpoint 在非 443 端口时会被误判为不可达。
5. **本地 trace 是同步追加写**：无缓冲、无轮转、无并发保护；高 QPS 下需改批量落盘。
   单条错误信息截断 500 字符，本地不保留完整堆栈（云端保留）。
6. **`.env` 解析是简化版**：不支持 `export` 前缀、多行值、变量插值；
   且同名键以**仓库根 `.env` 为准**（遍历顺序先行写入），与最初"模块优先"的注释不一致。
7. **P95 在样本 <20 时退化为最大值**：11 条用例下 `p95 == max`，看报告时需注意这一点。
8. **测试依赖本地 `.env`**：`test_settings_loaded_and_masked` 需要真实密钥；
   无密钥环境需改造该断言或注入 CI Secret。
9. **云端数据为抽样视角**：run 统计受 SDK 单页 100 条限制，非项目全量。
10. **只覆盖单机回环 + mock 上游**：所有延迟数字不代表真实 flomo 网络耗时，
    也未采集内存/句柄/CPU 等资源维度。
