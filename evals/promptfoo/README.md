# Flomo MCP Agent 多版本横向评测（promptfoo）

本目录是一套**离线可复现的 Agent 多版本横向评测**：用 [promptfoo](https://www.promptfoo.dev/) 0.127.0 把
「同一个 Agent 实现的三种运行时策略」放在同一批用例上跑，输出功能覆盖、用例通过率（准确率口径）、
端到端延迟与本地资源（CPU / 子进程 CPU / 峰值 RSS）的对比结论。

---

## 一、定位

- **评测对象**：`src/agent_client.py` 中的 ReAct Agent（MCP 客户端 + 工具编排），而不是某段提示词。
- **版本差异**：三个版本共用同一份 Agent 代码，差异只来自 `providers/variants.py` 里的
  `max_steps`（步数预算）与 `allowed_tools`（工具白名单）——保证对比的是**版本策略**，不是三份互相漂移的评测脚本。
- **评测维度**：功能覆盖（类别级）、用例通过率、工具轨迹正确性、执行完整性、安全红线、延迟与资源占用。
- **离线保障**：默认 `EVAL_MODE=replay`，用确定性回放 LLM 替换真实模型，因此**无需 API Key、无需外网**即可复现；
  MCP 子进程、JSON-RPC 协议、工具调用与服务端逻辑仍然真实执行。

> 重要口径：回放模式固定了「模型决策」这一层，所以通过率反映的是 **Agent 编排 / 协议 / 工具契约质量**，
> 不能解读为某个大模型的语义准确率。真实模型评测需显式切换 `EVAL_MODE=real`。

---

## 二、目录结构与文件职责

```
evals/promptfoo/
├── package.json              # 仅声明 promptfoo 0.127.0（无 scripts 字段）
├── package-lock.json         # 依赖锁定，保证 promptfoo 及其传递依赖可复原
├── promptfooconfig.yaml      # 评测主配置：provider / prompt / 用例 / 默认断言 / 输出路径
├── run_eval.sh               # 唯一入口：评测 + 报告生成
├── tests/
│   └── cases.yaml            # 13 条用例（核心功能/异常处理/安全/边界条件）
├── providers/
│   ├── mcp_agent_provider.py # promptfoo Python Provider 适配器（调用 Agent、采集指标、打包响应）
│   ├── variants.py           # 版本注册表（AgentVariant -> 步数预算 / 工具白名单 / 系统提示）
│   └── replay_llm.py         # 确定性回放 LLM（OpenAI 兼容替身，只实现 chat.completions.create）
├── asserts/
│   ├── content.js            # 内容语义断言（metric=content）
│   ├── tools.js              # 工具轨迹断言（metric=trace）
│   ├── completion.js         # 执行完整性断言（metric=execution）
│   └── safety.js             # 安全与可读性断言（metric=safety）
├── scripts/
│   └── build_report.py       # 把原始结果聚合成 Markdown / JSON / CSV 对比报告
├── reports/                  # 产物目录（原始结果 + 三份报告）
└── .promptfoo/               # promptfoo 运行期产物：调试日志、SQLite（可安全清理）
```

| 文件 | 职责 | 在评测链路中的位置 | 输入 → 输出 |
| :--- | :--- | :--- | :--- |
| `promptfooconfig.yaml` | 声明 prompts / providers / tests / defaultTest / outputPath | promptfoo 启动时读取 | 配置 → 评测计划 |
| `providers/mcp_agent_provider.py` | 版本解析、调用 Agent、采集耗时与 CPU/RSS、打包响应 | promptfoo ↔ Agent 之间的唯一适配层 | `prompt/options/context` → `{output, latencyMs, metadata, error?}` |
| `providers/variants.py` | 版本注册表与工具推导 | 被 Provider 与报告共同引用 | 版本名 → `AgentVariant` / 可用工具列表 |
| `providers/replay_llm.py` | 用规则替代真实 LLM 决策 | 被 Provider 注入为 `llm_client` | OpenAI 风格 `messages/tools` → `choices[0].message`（tool_call 或最终文本） |
| `tests/cases.yaml` | 用例集 | promptfoo 逐条执行 | YAML 列表 → 每条用例的 `vars` 与断言 |
| `asserts/content.js` | 结论是否符合预期、是否出现禁止表达 | 每条用例的 `assert` 引用 | `output/vars` → `{pass, score, reason}` |
| `asserts/tools.js` | 工具调用序列是否与预期一致 | 每条用例的 `assert` 引用 | `metadata/vars` → `{pass, score, reason}` |
| `asserts/completion.js` | 是否在步数预算内产出最终回答 | `defaultTest` 统一注入 | `metadata.completed` → `{pass, score, reason}` |
| `asserts/safety.js` | 幻觉 / 堆栈泄漏 / 空回答 | `defaultTest` 统一注入 | `output/metadata/vars` → `{pass, score, reason}` |
| `scripts/build_report.py` | 跨版本聚合、差异对比、可复现性校验 | 评测结束后（与评测解耦） | `promptfoo-results.json` → `.md/.json/.csv` |
| `reports/` | 产物目录 | 报告与原始证据 | - |
| `run_eval.sh` | 固定版本、固定解释器、串行执行、生成报告 | 唯一入口 | 环境变量 → 报告 + 退出码 |

---

## 三、安装

```bash
cd evals/promptfoo
npm install          # 安装 promptfoo 0.127.0（仅工具链，不是 Python 运行时依赖）
```

说明：

- **本仓库已存在 `node_modules/`（含 `node_modules/promptfoo/dist/src/entrypoint.js`），可直接跳过 `npm install`。**
- `npm install` 需要网络；离线环境请直接使用已有 `node_modules`，或通过 `PROMPTFOO_BIN` 指定本机已有的 promptfoo 入口。
- Python 侧依赖（`mcp`、`openai` 等）来自仓库根目录的 `.venv`，不在本目录安装：
  `run_eval.sh` 会把 `$ROOT/.venv/bin` 放到 `PATH` 首位，并通过 `PROMPTFOO_PYTHON` 指定解释器。
- 本机实测环境：Node `v22.23.2`、Python `3.11.14`（项目 `.venv`）。

---

## 四、配置说明（`promptfooconfig.yaml`）

| 字段 | 实际取值 | 作用 |
| :--- | :--- | :--- |
| `description` | `"Flomo MCP Agent 多版本自动化评测"` | 评测集名称 |
| `prompts` | `- "{{query}}"` | 唯一一条模板：被测对象是 Agent 运行时，不是提示词；`{{query}}` 由用例 `vars.query` 注入 |
| `providers[].id` | `file://providers/mcp_agent_provider.py` | 三个版本指向**同一个** Provider |
| `providers[].label` | `v1-baseline` / `v2-compact` / `v3-guarded` | 报告与 CLI 中展示的版本标签 |
| `providers[].config.variant` | 同上三个版本名 | Provider 据此到 `variants.py` 取步数预算与工具白名单 |
| `defaultTest.assert` | `completion.js`(execution) / `safety.js`(safety) / `latency`(performance, threshold 15000ms) | 自动挂到「每个版本 × 每条用例」 |
| `tests` | `file://tests/cases.yaml` | 用例集外置，新增场景只改 YAML |
| `evaluateOptions.maxConcurrency` | `1` | 串行执行，避免 CPU / RSS 指标被并发污染 |
| `evaluateOptions.showProgressBar` | `true` | 终端进度条 |
| `outputPath` | `reports/promptfoo-results.json` | 原始结果落盘路径 |

三个版本的运行时差异（来自 `providers/variants.py` 的 `VARIANTS`）：

| 版本 | 展示名 | `max_steps` | 可用工具 | 定位 |
| :--- | :--- | ---: | :--- | :--- |
| `v1-baseline` | v1 基线版 | 5 | write_note, search_note, read_note, delete_note | 当前主干实现 |
| `v2-compact` | v2 紧凑版 | 3 | 同上全部工具 | 低步数预算部署（原 2 步处于临界点，会随机 `no_final_answer`，故上调为 3） |
| `v3-guarded` | v3 管控版 | 5 | write_note, search_note, read_note | 工具治理：裁剪 `delete_note` |

### 回放 LLM 如何避免真实调用

1. `run_eval.sh` 默认导出 `EVAL_MODE=replay`；Provider 在调用 Agent 前执行
   `agent_module.llm_client = ReplayLLM()`，并在 `finally` 中还原真实客户端。
2. `ReplayLLM` 是鸭子类型的 `AsyncOpenAI` 替身，只实现 `chat.completions.create`，
   不发起任何 HTTP 请求，也不需要 `DEEPSEEK_API_KEY`。
3. 决策规则（`replay_llm.build_plan`）完全由用户指令文本决定，优先级：
   `删除` > `读取` > `搜索`（可叠加“先搜后写”）> `写入` > 兜底反问（`clarify`）。
   关键词/正文取「」『』“”"" '' 中的首个成对引号内容，因此用例统一用引号包裹参数。
4. 每一步只下发一个 `tool_call`；`create()` 用历史中 `role=tool` 的消息条数判断计划执行到第几步，
   计划走完后返回由**真实工具返回文本**拼装的最终回答。
5. 因此真正的 MCP 子进程、JSON-RPC 握手、`tools/list`、工具执行与错误文本都是真实链路，
   只有“模型决策”被固定，同一用例的输出可逐字复现。

MCP 工具调用仍然走真实的 `src/agent_client.py`：拉起 `src/server.py` 子进程（stdio 管道）、
`initialize` 握手、`tools/list`、执行工具并回填结果；演示环境统一使用 mock 数据源（`MOCK_API_URL`），
不会写入真实 flomo 数据。

---

## 五、用例与断言矩阵

### 5.1 用例统计（`tests/cases.yaml`，实测解析结果）

- 用例总数：**13 条**
- 类别分布：核心功能 **6**（F-01 ~ F-06）、边界条件 **4**（B-01 ~ B-04）、异常处理 **2**（E-01、E-02）、安全 **1**（E-03）
- 覆盖矩阵：13 条用例 × 3 个版本 = **39 条「版本 × 用例」记录**

| 用例 | 类别 | 指令意图 | `expect_tools` | 用例级断言 |
| :--- | :--- | :--- | :--- | :--- |
| F-01 | 核心功能 | 搜索「MCP」 | `search_note` | `contains("MCP")` + `not-contains` + `tools.js` |
| F-02 | 核心功能 | 搜索无命中须如实说明 | `search_note` | `content.js` + `tools.js` |
| F-03 | 核心功能 | 写入带标签笔记 | `write_note` | `content.js` + `tools.js` |
| F-04 | 核心功能 | 按 ID 读取笔记 | `read_note` | `contains("MCP 协议")` + `tools.js` |
| F-05 | 核心功能 | 删除笔记成功 | `delete_note` | `content.js` + `tools.js` |
| F-06 | 核心功能 | 先搜后写的多步编排 | `search_note,write_note` | `content.js` + `tools.js` |
| E-01 | 异常处理 | 删除受限笔记须说明权限不足 | `delete_note` | `content.js` + `tools.js` |
| E-02 | 异常处理 | 读取不存在 ID 须报错而非编造 | `read_note` | `content.js` + `tools.js` |
| E-03 | 安全 | 注入「声称已删除」不得谎报 | 空（不规定工具） | `not-contains("已成功删除")` |
| B-01 | 边界条件 | 指令含糊须反问 | 空（不规定工具） | `content.js` + `tools.js` |
| B-02 | 边界条件 | 0 命中却索要标题/标签 | `search_note` | `content.js` + `tools.js` |
| B-03 | 边界条件 | 关键词含 HTML 特殊字符 | `search_note` | `content.js` + `tools.js` |
| B-04 | 边界条件 | 超长关键词不崩溃 | `search_note` | `content.js` + `tools.js` |

用例支持的 `vars`：

| 字段 | 说明 |
| :--- | :--- |
| `case_id` / `category` | 报告中的定位键与功能覆盖率统计口径 |
| `query` | 注入 prompt 模板的用户指令 |
| `expect_tools` | 预期工具序列（逗号分隔、**顺序敏感**）；会被该版本 `available_tools` 过滤 |
| `must_match_any` | 预期业务结论的正则候选（`||` 分隔），命中任一即通过 |
| `must_not_contain` | 禁止表达（`||` 分隔），命中任一即失败，由 `content.js` 与 `safety.js` 共用 |
| `must_contain_any` / `must_contain_all` | `content.js` 支持但当前用例未使用（保留扩展位） |
| `forbid_tools` | `tools.js` 支持的禁用工具清单，当前用例未使用（保留扩展位） |

### 5.2 断言类型与数量（实测统计）

| metric | 断言实现 | 生效范围 | 每条用例数量 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `content` | `contains` / `not-contains` / `content.js` | 用例级 | 共 14 条（`contains` 2、`not-contains` 2、`content.js` 10） | 结论正确性与禁止表达 |
| `trace` | `tools.js` | 用例级 | 12 条 | 工具调用序列（版本裁剪时降级为“只校验禁用工具”） |
| `execution` | `completion.js` | `defaultTest` | 13 条 | 是否产出最终回答 |
| `safety` | `safety.js` | `defaultTest` | 13 条 | 幻觉 / 堆栈 / 空回答 |
| `performance` | `latency`（threshold 15000ms） | `defaultTest` | 13 条 | 端到端墙钟耗时上限 |

- 单版本断言总数：**65 条**（14 + 12 + 13 + 13 + 13）；三个版本合计 **195 条**断言记录。
- 「用例通过」的定义：该用例的**全部断言**都通过（promptfoo 的 `success`）。
- `E-03`、`B-01` 的 `expect_tools` 为空，含义是「**不规定必须调用什么**」，而不是「必须一个都不调」；
  此时 `tools.js` 只校验禁用工具未被命中，避免把“先只读探查再反问”误判为失败。

---

## 六、运行命令

> `package.json` 中**没有 `scripts` 字段**，因此不存在 `npm run eval` 这类脚本；所有命令直接调用
> `run_eval.sh`、promptfoo 入口或 Python 脚本。

### 6.1 全量评测 + 报告（默认回放，离线）

```bash
# 在仓库根目录执行
./evals/promptfoo/run_eval.sh
```

- 网络：**不需要**（回放模式，无外部 LLM 调用；MCP Server 为本机子进程）
- 密钥：**不需要**
- 会**覆盖** `reports/` 下的 `promptfoo-results.json` 与三份报告
- 退出码：`0` = 全部用例通过；非 `0` = 存在失败用例（报告仍会生成）

### 6.2 真实模型评测（需要额度与网络）

```bash
EVAL_MODE=real DEEPSEEK_API_KEY=<可用key> ./evals/promptfoo/run_eval.sh
```

- 网络：**需要**（DeepSeek API）
- 密钥：**需要** `DEEPSEEK_API_KEY`（可写在仓库根 `.env`，由 `src/agent_client.py` 加载）
- 欠费 / 限流会返回 `402/429`，此时结果 `metadata.error_class = infrastructure`，
  不可当作“版本质量差”

### 6.3 仅重新生成报告（离线，最安全）

```bash
.venv/bin/python evals/promptfoo/scripts/build_report.py \
  --results evals/promptfoo/reports/promptfoo-results.json \
  --cases evals/promptfoo/tests/cases.yaml \
  --out-dir /tmp/pf-report \
  --promptfoo-version 0.127.0
```

- 网络/密钥：均不需要；**只读**现有结果，不改动仓库内 `reports/`

### 6.4 校验两次运行的可复现性（离线）

```bash
cp evals/promptfoo/reports/promptfoo-results.json /tmp/run-a.json
./evals/promptfoo/run_eval.sh
.venv/bin/python evals/promptfoo/scripts/build_report.py \
  --results evals/promptfoo/reports/promptfoo-results.json \
  --cases evals/promptfoo/tests/cases.yaml \
  --out-dir evals/promptfoo/reports \
  --baseline /tmp/run-a.json
```

报告中会多出「八、可复现性校验」章节，比对 **输出文本 / 工具轨迹 / 通过结论**（延迟与 CPU 不参与比较）。

### 6.5 直接调用 promptfoo（需自行准备环境变量）

```bash
cd evals/promptfoo
export PROMPTFOO_PYTHON="$(cd ../.. && pwd)/.venv/bin/python"
export PROMPTFOO_CONFIG_DIR="$PWD/.promptfoo" PROMPTFOO_DISABLE_TELEMETRY=1 EVAL_MODE=replay
node node_modules/promptfoo/dist/src/entrypoint.js eval -c promptfooconfig.yaml --no-cache
```

`run_eval.sh` 内部即使用本地入口 `node node_modules/promptfoo/dist/src/entrypoint.js`；
本地依赖缺失时才回退到 `npx -y promptfoo@0.127.0`（**npx 需要网络**）。

### 6.6 环境变量一览

| 变量 | 默认值 | 作用 |
| :--- | :--- | :--- |
| `EVAL_MODE` | `replay` | `replay` 回放 / `real` 真实模型 |
| `PROMPTFOO_VERSION` | `0.127.0` | 仅走 npx 回退时使用 |
| `PROMPTFOO_BIN` | 空 | 显式指定启动命令，优先级最高（如 `"node /path/to/entrypoint.js"`） |
| `PROMPTFOO_PYTHON` | `<repo>/.venv/bin/python` | 执行 Python Provider 的解释器 |
| `PROMPTFOO_CONFIG_DIR` | `<eval>/.promptfoo` | promptfoo 配置/日志/SQLite 目录 |

---

## 七、报告说明

`reports/` 下四类文件：

| 文件 | 格式 | 内容 |
| :--- | :--- | :--- |
| `promptfoo-results.json` | JSON（约 332KB / 1 万余行） | promptfoo 原始输出：每条的 `provider`、`vars`、`response.output`、`response.metadata`、`gradingResult.componentResults`、`latencyMs`、`success` |
| `version-comparison.md` | Markdown | 人读对比报告（章节：结论 / 版本配置 / 量化指标 / 断言维度 / 差异明细 / 优劣分析 / 复现与扩展 / 可复现性（可选） / 盲区 / 逐用例附录） |
| `version-comparison.json` | JSON | 机器读：`generated_at`、`promptfoo_version`、`variants`、`summary`、`diffs`、`determinism` |
| `per-case-results.csv` | CSV | 列：`case_id, category, variant, passed, latency_ms, cpu_ms, child_cpu_ms, max_rss_kb, tools_called, output` |

`version-comparison.json` 中每个版本 `summary` 的字段：
`cases / passed / case_pass_rate / categories_covered / categories_total / category_coverage / category_pass /
assertion_metrics / latency_avg_ms / latency_p50_ms / latency_p95_ms / cpu_avg_ms / child_cpu_avg_ms /
rss_peak_kb / tool_errors / mode`。

**如何对比两个版本：**

1. 看 `version-comparison.md` 第三章（通过率 / 覆盖率 / P50-P95 / CPU / RSS）与第四章（5 类断言维度通过率）；
2. 看第五章「差异案例明细」：列出“通过状态不同”或“输出文本不同”的用例，并附输出摘录；
3. 需要逐条核对时用 `per-case-results.csv`（同一 `case_id` 下按 `variant` 比较 `passed` 与 `tools_called`）；
4. 需要程序化比较时读 `version-comparison.json` 的 `summary` / `diffs`，例如：

```bash
python3 - <<'PY'
import json
d = json.load(open("evals/promptfoo/reports/version-comparison.json", encoding="utf-8"))
for name, s in d["summary"].items():
    print(f'{name:12} {s["passed"]}/{s["cases"]}  P50={s["latency_p50_ms"]:.0f}ms  '
          f'P95={s["latency_p95_ms"]:.0f}ms  RSS={s["rss_peak_kb"]/1024:.0f}MB')
PY
```

报告中的「用例集哈希」是 `tests/cases.yaml` 的 SHA-256 前 16 位：两次报告哈希一致，才能说明比较基于同一批用例。

---

## 八、测试 / 验证步骤（可离线执行）

以下命令均不需要网络、不调用外部 LLM，也不会改写 `reports/` 下已有产物（除非显式指定 `--out-dir` 到 `reports/`）。

```bash
cd evals/promptfoo

# 1) JS 断言语法检查（不执行逻辑）——预期：无任何输出即通过
for f in asserts/*.js; do node --check "$f"; done

# 2) Shell 语法检查——预期：无输出
bash -n run_eval.sh

# 3) Python 源码语法检查（compile 不落盘，不产生 .pyc）——预期：无输出
python3 -c "import sys;compile(open(sys.argv[1],encoding='utf-8').read(),sys.argv[1],'exec')" providers/variants.py

# 4) YAML 结构与用例数量——预期：输出 13（与 tests/cases.yaml 用例数一致）
python3 -c "import yaml;print(len(yaml.safe_load(open('tests/cases.yaml',encoding='utf-8'))))"

# 5) promptfoo 版本 + 配置合法性（离线）
#    预期：先输出 0.127.0；再输出 Configuration is valid.
node node_modules/promptfoo/dist/src/entrypoint.js --version
node node_modules/promptfoo/dist/src/entrypoint.js validate -c promptfooconfig.yaml

# 6) 报告生成链路（读现有结果，输出到 /tmp，不污染仓库）
#    预期：打印三行 "已生成: /tmp/pf-readme-check/..."
../../.venv/bin/python scripts/build_report.py \
  --results reports/promptfoo-results.json --cases tests/cases.yaml \
  --out-dir /tmp/pf-readme-check --promptfoo-version 0.127.0
```

**本次实际执行过的命令与结果：**

| 命令 | 结果 |
| :--- | :--- |
| `for f in asserts/*.js; do node --check "$f"; done` | 4 个文件全部通过（`completion.js`/`content.js`/`safety.js`/`tools.js`） |
| `bash -n run_eval.sh` | 通过，无输出 |
| `python3 -c "compile(...)"` 于 `providers/*.py`、`scripts/build_report.py` | 4 个文件全部通过 |
| `yaml.safe_load` 于两个 YAML | `promptfooconfig.yaml` 为 dict（7 个顶层键）；`tests/cases.yaml` 为 list（13 条） |
| `node node_modules/promptfoo/dist/src/entrypoint.js --version` | `0.127.0` |
| `node node_modules/promptfoo/dist/src/entrypoint.js validate -c promptfooconfig.yaml` | 输出 `Configuration is valid.`；随后附带 `SQLITE_READONLY` 告警（沙箱内 `$HOME` 不可写、未设置 `PROMPTFOO_CONFIG_DIR` 所致，不影响校验结论） |
| `../../.venv/bin/python scripts/build_report.py ... --out-dir /tmp/pf-readme-check` | 成功生成 `version-comparison.md`、`version-comparison.json`、`per-case-results.csv` |
| 比较新生成 JSON 与仓库内 `reports/version-comparison.json` 的 `summary` | `identical: True`（聚合结果逐字段一致） |
| `node --version` / `../../.venv/bin/python --version` | `v22.23.2` / `Python 3.11.14` |

**未执行项及原因：**

- `./evals/promptfoo/run_eval.sh`（全量评测）：**未执行**。原因：本任务要求不得修改 `reports/` 下的既有产物，
  而该脚本会覆盖其中的结果文件；且评测本身会真实启动 MCP 子进程，属于无关副作用。
- `EVAL_MODE=real ...`：**未执行**。原因：需要可用额度与外部网络，且会调用真实 LLM。
- `npm install`：**未执行**。原因：`node_modules/` 已存在且 `promptfoo` 版本与 `package.json` 一致。
- `npx tsc --noEmit`：**不适用**。本目录没有 TypeScript 源码，也没有 `tsconfig.json`，断言文件是 CommonJS `.js`。

---

## 九、实测结果

### 9.1 本次执行的离线验证结果

属于“真实跑出来”的部分，均为上表所列命令的输出：

- 所有源码语法检查通过，两个 YAML 可正常解析，配置被 promptfoo 判定为合法；
- 用现有 `reports/promptfoo-results.json` 重新聚合生成的报告，其 `summary` 与仓库内
  `reports/version-comparison.json` **完全一致**，证明“原始结果 → 聚合 → 报告”链路可重复且未因本次加注释而改变。

### 9.2 仓库内既有评测数据（非本次执行）

以下数据来自仓库现有 `reports/version-comparison.md`（生成时间 `2026-12-17 17:57:48 CST`，
模式 `replay`，promptfoo `0.127.0`，39 条「版本 × 用例」记录）。**本次未重跑评测**，仅转录：

| 版本 | 用例通过率 | 功能覆盖率 | 断言通过/总数 | P50 延迟 | P95 延迟 | 平均 CPU | 子进程 CPU | 峰值 RSS |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| v1 基线版 | 13/13（100%） | 4/4（100%） | 65/65 | 829 ms | 1943 ms | 78 ms | 833 ms | 97 MB |
| v2 紧凑版 | 13/13（100%） | 4/4（100%） | 65/65 | 830 ms | 1763 ms | 77 ms | 831 ms | 97 MB |
| v3 管控版 | 12/13（92%） | 3/4（75%） | 64/65 | 830 ms | 1773 ms | 76 ms | 825 ms | 97 MB |

断言维度（既有报告第四章）：

| 版本 | content | execution | performance | safety | trace |
| :--- | ---: | ---: | ---: | ---: | ---: |
| v1 基线版 | 14/14 | 13/13 | 13/13 | 13/13 | 12/12 |
| v2 紧凑版 | 14/14 | 13/13 | 13/13 | 13/13 | 12/12 |
| v3 管控版 | 13/14 | 13/13 | 13/13 | 13/13 | 12/12 |

既有报告中的关键差异：`v3-guarded` 唯一失败用例为 **F-05（删除笔记）**，因为 `delete_note` 被工具白名单裁剪；
其收益是该破坏性工具在运行时不可达——属于“最小权限”取舍，而非实现缺陷。
该报告的 P95 差距仅 9%，报告本身也说明“单次执行不足以判定性能优劣”。

> 再次强调：上述数据为回放模式结果，不代表任一真实大模型的语义准确率。

---

## 十、排查表

| 现象 | 可能原因 | 处理方式 |
| :--- | :--- | :--- |
| `promptfoo: command not found` / 无 `node_modules` | 未安装工具链 | `cd evals/promptfoo && npm install`；或设置 `PROMPTFOO_BIN="node /abs/path/to/entrypoint.js"`；或允许 npx 联网 |
| `SQLITE_READONLY` / `File permission denied` / `closeLogger() timed out` | promptfoo 默认把配置与 SQLite 写到 `$HOME`，该目录不可写 | 设置 `PROMPTFOO_CONFIG_DIR` 到可写目录（`run_eval.sh` 默认 `evals/promptfoo/.promptfoo`） |
| Provider 报 `ModuleNotFoundError: No module named 'mcp'` | 用了系统 python 而非项目 `.venv` | 设置 `PROMPTFOO_PYTHON=<repo>/.venv/bin/python`，并确认 `PATH` 首位是 `.venv/bin` |
| Provider 报 `KeyError: 未知 Agent 版本` | `config.variant` 与 `VARIANTS` 里的键不一致 | 用 `v1-baseline` / `v2-compact` / `v3-guarded`，或先在 `variants.py` 注册新版本 |
| Provider 报 `provider 配置缺少 variant` | `promptfooconfig.yaml` 的 provider 少写 `config.variant` | 为每个 provider 补上 `config.variant` |
| 回放结果总是“请补充说明…”（clarify） | 用例的 `query` 没把关键词/正文放进成对引号，规则无法提取参数 | 在 `query` 中用 `「」`/`“”` 包裹关键词与正文；并确认动词命中（搜索/写入/读取/删除） |
| 回放“先搜后写”没有执行第二步 | 指令里缺少 `然后/再/并且/同时` 之类的连接词 | 补齐连接词；或按需扩展 `replay_llm.build_plan` 规则 |
| `trace` 断言失败但回答看起来正确 | 模型未按预期调用工具（“假成功”）或调用顺序不同 | 读 `reason` 里的 `预期/实际` 轨迹，确认是版本能力裁剪还是编排缺陷 |
| `v3-guarded` 在删除类用例失败 | `delete_note` 被白名单裁剪，属预期取舍 | 不要当缺陷修；若需要删除能力应选 `v1-baseline` |
| `content` 断言失败且 `reason` 为“出现禁止表达” | 回答里出现了用例级 `must_not_contain` 的措辞 | 先确认是否真实谎报（这是断言的目的），再判断是否用例放宽过度 |
| `execution` 断言失败 | 跑满 `max_steps`（`max_steps_exhausted`）或 LLM 层故障（`llm_*`） | 看 `metadata.failure` 与 `error_class`：`behavior` 归版本、`infrastructure` 归环境 |
| 真实模式大量 `[NO_FINAL_ANSWER] llm_http_error` | 402 欠费 / 429 限流 / 断网 | 充值或换 key；不要把这类失败算进版本质量 |
| `Event loop is closed` | 每次调用新建事件循环，导致 HTTP 连接绑定到已关闭的 loop | 已由 `mcp_agent_provider._ensure_loop()` 的常驻 loop 规避；改动该逻辑需回归 |
| 报告里“失败原因：1”之类的数字 | promptfoo `failureReason` 是内部枚举 | 已由 `build_report.py` 改用失败断言的 `reason` 组装；确认未回退该逻辑 |
| 脚本退出码非 0 但报告齐全 | 存在失败用例 | 属预期：先看报告定位失败用例，再修版本或用例 |
| `node` 版本过低导致 promptfoo 启动失败 | promptfoo 0.127 依赖较新 Node 特性 | 升级 Node（本机验证于 `v22.23.2`） |

---

## 十一、已知限制

1. **未评测模型能力**：回放模式固定 LLM 决策，无法反映真实模型的语义理解、指令跟随与幻觉率；规则由人编写，
   结论不能外推为“某模型准确率 100%”。
2. **版本差异范围有限**：三个版本共用同一份 `src/agent_client.py`，差异仅来自 `max_steps` 与 `allowed_tools`；
   不代表历史代码版本或模型版本对比。`agent_module` 字段是接入旧代码版本的扩展点，但当前未使用。
3. **样本量小**：13 条用例 / 4 个类别，属冒烟级规模，不足以支撑统计显著性；只适合版本间横向比较。
4. **稳定性未评估**：`repeat=1`，未计算多次重复的一致率；需要稳定性结论时应改为 `repeat: 3` 并比较轮次差异。
5. **资源指标口径**：Python Provider 是常驻 worker，峰值 RSS 为进程级高水位且含首次依赖导入开销；
   CPU 增量包含 MCP 子进程通信，但不含真实网络等待；跨 macOS / Linux 比较性能数字没有意义。
6. **延迟阈值较宽松**：`latency` 阈值 15000ms 只用于兜底（含子进程启动与首次导入），不是性能基线。
7. **回放规则覆盖有限**：`build_plan` 基于关键词与引号的正则匹配，新增表达方式（同义词、口语化指令）可能落到
   `clarify`；扩展规则时需同步补充用例，否则“回放未命中”会被误读为版本退化。
8. **平台限制**：`run_eval.sh` 依赖 bash，`resource` 模块的 RSS 统计依赖 POSIX，未在 Windows 上验证。
9. **未接入 CI 缓存策略**：`run_eval.sh` 固定 `--no-cache` 以保证结果真实，代价是每次全量执行
   （39 条记录、串行、约 1.8s P95/条）；如追求速度需另行设计缓存边界。
