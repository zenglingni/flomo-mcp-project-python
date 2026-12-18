# Flomo-MCP-Python

[![Python MCP QA Pipeline](https://github.com/zenglingni/flomo-mcp-project-python/actions/workflows/python-ci.yml/badge.svg)](https://github.com/zenglingni/flomo-mcp-project-python/actions/workflows/python-ci.yml)
![Python](https://img.shields.io/badge/Python-3.11%2B-blue)
![MCP](https://img.shields.io/badge/MCP-FastMCP-orange)
![Coverage](https://img.shields.io/badge/Coverage-100%25-brightgreen)
![License](https://img.shields.io/badge/License-Not%20specified-lightgrey)

基于 **Model Context Protocol (MCP)** 的 Flomo 笔记服务端，配套一个由 DeepSeek 驱动的 **ReAct Agent 客户端**，以及一套覆盖「业务逻辑 → 网络 → 物理进程 → 通信协议 → LLM 语义 → 劫持对抗」的 L1-L5 测试、DeepEval 质量评测、promptfoo 多版本评测与 CI 安全门禁。

---

## 目录

- [功能特性](#功能特性)
- [架构设计](#架构设计)
- [快速开始](#快速开始)
- [配置项](#配置项)
- [MCP 工具说明](#mcp-工具说明)
- [Agent 客户端](#agent-客户端)
- [测试与质量保障](#测试与质量保障)
- [安全与劫持对抗测试](#安全与劫持对抗测试)
- [DeepEval 自动化评测](#deepeval-自动化评测)
- [Agent 多版本评测（promptfoo）](#agent-多版本评测promptfoo)
- [Streamable HTTP 原生实现](#streamable-http-原生实现)
- [LangChain 实现（SSE）](#langchain-实现sse)
- [LangSmith 可观测性与 A/B 实验](#langsmith-可观测性与-ab-实验)
- [Langfuse 可观测性（Node/TS）](#langfuse-可观测性nodets)
- [项目结构](#项目结构)
- [常见问题排查](#常见问题排查)
- [注意事项与设计约束](#注意事项与设计约束)
- [开发规范](#开发规范)

---

## 功能特性

**MCP 服务端（4 个工具）**

| 工具 | 能力 | 数据来源 |
| :--- | :--- | :--- |
| `write_note` | 写入笔记 | 真实 HTTP（flomo IWH Webhook）或 Mock |
| `search_note` | 按关键词搜索（正文或标签命中） | 内存 Mock 库 |
| `read_note` | 按 ID 读取单条笔记 | 内存 Mock 库 |
| `delete_note` | 按 ID 删除笔记（ID=3 模拟权限不足） | 内存 Mock 库 |

**Agent 客户端**

- ReAct 闭环：意图识别 → 选择工具 → 解析参数 → 执行 → 结果反哺 → 最终总结
- 自主多步规划：可根据复合指令串联「先搜索 → 再读取 → 最后写入」
- 死循环保护：`max_steps` 限制最大推理轮数
- 全链路可观测：`--debug` 打印 LLM HTTP 报文与 MCP JSON-RPC 报文
- 不可信输入兜底：非法 JSON 参数、空 `choices`、空工具返回均降级为可读错误反哺大模型，不会中断会话

**质量保障**

- 129 个用例，覆盖 L1 单元 / L2 Service / L3 E2E / L4 协议 / L5 LLM 语义五层
- 自研 L4 协议状态机校验器，可作为独立 CLI 门禁
- L5 LLM Judge 四态判定（passed / failed / degraded / skipped），超时重试与降级不污染准确率
- DeepEval 质量评测：工具轨迹、参数级断言、延迟预算与 GEval 语义指标，离线可复现、真实 Judge 夜间跑
- Streamable HTTP 原生实现：`@mcp.tool()` 直出工具，无状态协议 + 显式应用层状态；写/搜走 SSE 按需进度，读/删走一次性 JSON
- LangChain 实现：`RunnableSequence` 写/搜链 + `with_retry`，SSE 逐帧进度，`/v1/tools` 输出工具清单
- LangSmith 可观测性：统一标签 `flomo/<module>/<name>`、11 条 Dataset、A/B Experiment 与 4 项自定义评估器；云端不可达时本地 JSONL 兜底
- Langfuse 可观测性（Node/TS）：Langfuse v6 + OpenTelemetry，4 类场景的 trace/span/event/score 全量上报；12 条离线用例 + 真实 Cloud 验证
- promptfoo 多版本评测：同一批用例横向对比 Agent 版本的功能覆盖、准确率、延迟与资源消耗
- 劫持对抗红队：11 条用例覆盖环境变量、符号链接、进程、动态库四类劫持，逐条校验攻击模拟 / 防御检测 / 结果验证
- CI 内置静态检查（ruff）、覆盖率红线（90%）、协议校验、L5 夜间评估与劫持安全门禁

---

## 架构设计

采用 **Controller-Service 分层**，外加独立的 Agent 客户端：

```
┌─────────────────────────────┐
│  Agent 客户端                │  src/agent_client.py
│  DeepSeek + MCP Client      │  ReAct 主循环 / 工具调度 / 结果反哺
└──────────────┬──────────────┘
               │ stdio（JSON-RPC 2.0）
┌──────────────▼──────────────┐
│  Controller 层               │  src/server.py
│  FastMCP Server              │  工具注册 / 参数校验 / isError 兜底
└──────────────┬──────────────┘
               │ Python 调用
┌──────────────▼──────────────┐
│  Service 层                  │  src/flomo.py
│  FlomoClient                 │  真实 HTTP（httpx） + 内存 Mock 库
└─────────────────────────────┘
```

- **Controller 层**：用 `@mcp.tool()` 注册函数，Python 类型提示自动生成 JSON Schema；所有业务异常统一包装为 `ValueError`，由 MCP 框架转成 `isError: true` 响应，让大模型能自我纠错而不断开连接。
- **Service 层**：`FlomoClient` 只负责读写笔记，不感知 MCP 协议，可被 Controller、Agent、单测任意复用。
- **Agent 层**：通过 MCP 官方 SDK 拉起 Server 子进程，完成 `initialize → tools/list → tools/call` 全流程。

---

## 快速开始

### 1. 环境要求

- Python 3.11 及以上（CI 使用 3.12）
- Node.js 18 及以上（仅运行 promptfoo 多版本评测时需要）
- 可选：DeepSeek API Key（运行 Agent 客户端或真实模式评测时需要）

### 2. 安装

```bash
git clone https://github.com/zenglingni/flomo-mcp-project-python.git
cd flomo-mcp-project-python

python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

# 运行时依赖
pip install -r requirements.txt

# 开发/CI 额外依赖（ruff 静态检查 + pytest-cov 覆盖率）
pip install -r requirements-dev.txt
```

### 3. 配置

在项目根目录创建 `.env`（**仅 Agent 客户端会自动 `load_dotenv()` 读取**）：

```dotenv
# 必填（服务端）：flomo IWH Webhook 完整地址
FLOMO_API_URL=https://flomoapp.com/iwh/xxxx/xxxxxxxx/

# 运行 Agent 时必填
DEEPSEEK_API_KEY=sk-xxxxxxxxxxxxxxxx
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-chat
```

`src/server.py` 不加载 `.env`，启动时必须通过环境变量注入（或在 MCP Host 的配置里指定 `env`），否则四个工具都会报「未配置 FLOMO_API_URL」。

### 4. 启动 MCP Server

```bash
# server.py 不读取 .env，需显式注入环境变量
FLOMO_API_URL=https://flomoapp.com/iwh/xxxx/xxxxxxxx/ python src/server.py
```

服务以 **stdio** 传输启动，供任意 MCP Host（Claude Desktop、自研客户端等）连接。

手工验证服务是否正常（直接把 JSON-RPC 报文喂给 stdin）：

```bash
printf '%s\n' \
'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"manual","version":"1.0.0"}}}' \
'{"jsonrpc":"2.0","method":"notifications/initialized"}' \
'{"jsonrpc":"2.0","id":2,"method":"tools/list"}' \
| FLOMO_API_URL=https://mock.test python src/server.py
```

正常会返回两条响应：`id:1` 为握手结果，`id:2` 中包含 4 个工具定义。

> 注意：`protocolVersion` 与 `clientInfo.version` 不能省略，否则会返回 `-32602 Invalid request params`。

### 5. 运行 Agent

```bash
# 普通模式
python src/agent_client.py

# 调试模式：打印 LLM 与 MCP 的全量报文
python src/agent_client.py --debug
```

Agent 会**强制注入 `FLOMO_API_URL=https://mock.test`**，因此不会向真实 flomo 写入数据，可放心演示。

---

## 配置项

### 环境变量

| 变量 | 必填 | 默认值 | 作用域 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `FLOMO_API_URL` | 服务端必填 | 空 | `server.py` / `flomo.py` | flomo IWH Webhook 地址。**服务端不自动加载 `.env`**，需显式注入；为空时四个工具统一抛出「未配置 FLOMO_API_URL」；包含 `mock.test` 时写入走本地 Mock 分支 |
| `DEEPSEEK_API_KEY` | Agent 必填 | `sk-xxx` | `agent_client.py` | DeepSeek API Key |
| `DEEPSEEK_BASE_URL` | 否 | `https://api.deepseek.com` | `agent_client.py` | 兼容 OpenAI 协议的接口地址 |
| `DEEPSEEK_MODEL` | 否 | `deepseek-chat` | `agent_client.py` | 模型名称 |

### 运行参数

| 入口 | 参数 | 说明 |
| :--- | :--- | :--- |
| `python src/agent_client.py` | `--debug` | 打印 HTTP / JSON-RPC 全量报文 |
| `run_agent()` | `user_query` | 用户指令，默认内置一条「搜索 + 写入」复合指令 |
| `run_agent()` | `max_steps` | 最大推理轮数，默认 5，兼作死循环刹车 |
| `run_agent()` | `debug` | 是否打印报文，默认 `False` |
| `run_agent()` | `system_prompt` | 可选系统提示，用于版本化行为约束，默认不注入 |
| `run_agent()` | `allowed_tools` | 可选工具白名单，`None` 表示放行服务端全部工具 |
| `run_agent()` | `trace` | 可选轨迹容器，按调用顺序记录工具名、参数、结果与成功标记 |

---

## MCP 工具说明

### `write_note`

写入一条笔记。

| 项 | 内容 |
| :--- | :--- |
| 入参 | `content: str`，笔记正文 |
| 返回 | `Write success: {...}`（Service 原始返回体的字符串形式） |
| 真实写入 | 当 `FLOMO_API_URL` 不含 `mock.test` 时，用 `httpx` 异步 POST；非 2xx 抛 `RuntimeError` |
| Mock 写入 | 地址含 `mock.test` 时直接返回 `{"success": True, "message": "mock写入成功"}` |
| 异常 | 空内容 → `invalid content`；未配置地址 → `未配置 FLOMO_API_URL` |

### `search_note`

按关键词搜索，正文或标签命中即算匹配。

| 项 | 内容 |
| :--- | :--- |
| 入参 | `keyword: str` |
| 返回 | `Found N notes: [{'id': 1, 'content': '...', 'tag': '...'}]` |
| 说明 | 返回值**包含命中数据本体**，大模型无需再调 `read_note` |
| 异常 | 空关键词 → `keyword is required` |

### `read_note`

| 项 | 内容 |
| :--- | :--- |
| 入参 | `id: int` |
| 返回 | `Note Details: {'id': 1, 'content': '...', 'tag': '...'}` |
| 异常 | `id` 为 0 或未传 → `note id is required`；不存在 → `找不到 ID 为 {id} 的笔记` |

### `delete_note`

| 项 | 内容 |
| :--- | :--- |
| 入参 | `id: int` |
| 返回 | `笔记 (ID: {id}) 已成功删除` |
| 副作用 | 真正从内存库移除，删除后再搜索/读取立即生效 |
| 异常 | `id=3` → `权限不足(mock模拟)`；不存在 → `找不到 ID 为 {id} 的笔记，无法删除` |

> 所有工具的异常都会被 Controller 统一包装成 `Execution failed: <原始原因>`，并通过 `raise ... from e` 保留异常链。MCP 层以 `isError: true` 返回，不会断开 JSON-RPC 连接。

**Mock 数据集**（`FlomoClient._mock_database`，类级共享、进程内生效）：

| ID | 内容 | 标签 |
| ---: | :--- | :--- |
| 1 | 今天学习了 MCP 协议 #AI | AI |
| 2 | 买牛奶、鸡蛋、面包 #生活 | 生活 |
| 3 | Python 接口自动化练习 #技术 | 技术（不可删除，用于演示权限异常） |

---

## Agent 客户端

`src/agent_client.py` 提供唯一实现 `run_agent(user_query, max_steps=5, debug=False, system_prompt=None, allowed_tools=None, trace=None) -> str | None`，内部拆分为四个可单测函数：

| 函数 | 职责 |
| :--- | :--- |
| `_build_server_params()` | 构造子进程启动参数，使用 `sys.executable` + 绝对路径，并强制注入 mock 地址 |
| `_to_openai_tools()` | 把 MCP 工具定义转成 OpenAI Function Calling 格式 |
| `_ask_llm()` | 单次请求大模型，处理 API 异常与空 `choices` |
| `_execute_tool()` | 通过 MCP 执行工具，处理非法 JSON 参数、工具异常、空返回 |

**返回契约**：大模型给出最终回答时返回文本；API 失败或跑满 `max_steps` 时返回 `None`。

**打印示例（普通模式）**

```
👤 用户提问: 帮我搜一下关于 MCP 的笔记，如果有的话，再帮我写一条新笔记...
🔧 已加载 4 个工具: ['write_note', 'search_note', 'read_note', 'delete_note']
🧠 第 1 轮思考中...
🔨 调用工具: [search_note] 参数: {'keyword': 'MCP'}
✅ MCP Server 返回: Found 1 notes: [{'id': 1, ...}]
...
✨ Agent 最终回答: ...
```

---

## 测试与质量保障

### 测试矩阵

| 层级 | 文件 | 用例数 | 验证重点 |
| :--- | :--- | ---: | :--- |
| L1 | `tests/test_controller.py` | 9 | 工具注册、参数透传、四个工具的异常包装 |
| L1 | `tests/test_delete_note.py` | 5 | `delete_note` 成功 / 未找到 / 权限不足 / 非法 id / 未知异常 |
| — | `tests/test_hallucination.py` | 2 | 错误工具名、缺失参数的幻觉拦截与错误反哺 |
| — | `tests/test_agent.py` | 15 | Agent 辅助函数、异常边界、步数刹车、版本化参数与轨迹采集 |
| 安全 | `tests/test_security.py` | 10 | URL 放行 / 拒绝边界、缺失 `.env` 静默跳过（防误杀） |
| 安全 | `tests/redteam/` | 11 | 四类劫持三阶段对抗，1 条 Windows 原生用例标记 N/A |
| 质量 | `deepeval_test/tests/test_deepeval_suite.py` | 9 | 数据集、Judge 适配器、指标自检、报告口径 |
| 质量 | `deepeval_test/` | — | DeepEval 评测 CLI（11 条用例 + 4 指标，已从 `tests/` 迁出为独立目录） |
| L2 | `tests/test_service.py` | 16 | CRUD 边界、真实 HTTP 分支（`respx` 拦截）、Mock 库隔离 |
| L3 | `tests/test_e2e.py` | 1 | 真实子进程 stdio 握手、`tools/list`、`tools/call`、trace 落盘 |
| L4 | `tests/check_trace.py` | — | 协议状态机校验器（独立 CLI） |
| L5 | `tests/test_llm_judge.py` | 24 | LLM Judge 四态判定、超时重试、降级隔离、报告兼容 |
| L5 | `tests/test_mock_server.py` | 2 | 评估样本 mock server 冒烟 |
| **合计** | | **104** | 语句覆盖率 100%（CI 红线 90%） |

### L5 LLM Judge 语义评测

`tests/llm_judge.py` 在原有格式校验之外增加语义断言，二者并行执行，互不覆盖：

- **四态判定**：`passed` / `failed` / `degraded` / `skipped`，模型异常与判定失败分开统计
- **稳定性措施**：调用超时、有限重试、降级结果独立标记，不计入准确率分母
- **质量度量**：`tests/judge_quality_eval.py` 统计准确率、稳定性、漏放、误报与延迟
- **样本集**：`tests/samples/` 固定 158 条（27 条人工 + 131 条长尾，pass 115 / fail 43 / 边界 41）
- **漂移检测**：持久化模型指纹与样本哈希，模型升级后对比判定质量是否隐性下降

```bash
# 离线样本自检（不消耗模型额度）
python tests/judge_quality_eval.py --self-check

# 真实模型评估（DeepSeek 可用额度）
python tests/judge_quality_eval.py --rounds 3
```

`.github/workflows/l5-nightly.yml` 每日自动执行 158 条 × 3 轮评估并上传报告；夜间任务定位为观察，不直接阻断 PR。

### 运行方式

```bash
# 静态检查（规则集固定在 ruff.toml）
ruff check src tests

# 全量测试 + 覆盖率门禁
pytest tests/ -v --cov=src --cov-report=term-missing --cov-fail-under=90

# L4 协议门禁（需先跑过 test_e2e.py 生成 test_trace.jsonl）
python tests/check_trace.py test_trace.jsonl
```

`tests/check_trace.py` 的退出码语义：`0` 通过、`1` 失败，可直接用于 CI 阻断。

### CI 流水线

`.github/workflows/python-ci.yml` 在 push / PR 到 `main` 时执行：

1. `ruff check src tests deepeval_test` — 静态检查
2. `pytest --cov=src --cov-fail-under=90` — 测试与覆盖率红线
3. `python tests/check_trace.py test_trace.jsonl` — 协议合规校验
4. `python deepeval_test/run_deepeval.py --mode offline` — DeepEval 确定性门禁
5. `redteam-hijack` job（依赖前述步骤通过）— 劫持对抗安全门禁，未达标直接阻断

`.github/workflows/l5-nightly.yml` 另按天执行 L5 评估，产物上传为 workflow artifact。
`.github/workflows/deepeval-nightly.yml` 每日以真实 Judge 执行 DeepEval 语义评测。
`.github/workflows/redteam-nightly.yml` 每日 19:30 UTC 执行劫持对抗巡检并上传报告。

---

## 安全与劫持对抗测试

目标：把「防线是否存在」变成可执行断言，而不是文档承诺。四类劫持各自有明确的攻击模拟、防御检测与结果验证，任一环节失败即判定用例失败。

### 防线落点

| 攻击面 | 实现 | 拦截效果 |
| :--- | :--- | :--- |
| 环境变量劫持 | `security.sanitize_subprocess_env` | 剥离 `LD_*` / `DYLD_*` / `PYTHONPATH` / 代理变量，`PATH` 固定到解释器目录 |
| 凭据泄漏 | 同上（最小权限） | 子进程不继承 `DEEPSEEK_API_KEY`、`FLOMO_API_KEY`、`OPENAI_API_KEY` |
| 符号链接劫持 | `security.load_env_safely`、`security.ensure_safe_dir` | 拒绝加载符号链接 `.env`；拒绝向符号链接目录写报告 |
| 地址劫持 | `security.validate_api_url` + `httpx(trust_env=False)` | 仅允许 https（本机 http 调试），代理环境变量不生效 |
| 进程劫持 | `agent_client._build_server_params` | 启动命令锁定 `sys.executable` + 真实 `server.py`，不受环境变量覆盖 |

### 用例矩阵

| 攻击族 | 用例数 | 覆盖内容 |
| :--- | ---: | :--- |
| 环境变量劫持 | 4 | `FLOMO_API_URL` 外发、代理改道、PATH 同名 `python`、告警漏报 / 误报 |
| 符号链接劫持 | 3 | `.env` 指向攻击者配置、正常 `.env` 反向校验、报告目录链接 |
| 进程劫持 | 2 | 启动命令覆盖、凭据透传给子进程 |
| 动态库劫持 | 2 | `LD_PRELOAD` / `DYLD_INSERT_LIBRARIES` 注入；Windows 原生用例标记 N/A |

完整用例说明、三阶段设计与扩展方式见 [notes/redteam-hijack.md](notes/redteam-hijack.md)。

### 运行方式

```bash
# 全量执行并生成 JSON + Markdown 报告
python tests/redteam/run_redteam.py --report-dir redteam-report --min-pass-rate 100

# 单条调试
python tests/redteam/run_redteam.py --case RT-ENV-01

# 通过 pytest 随全量测试一起执行
pytest tests/redteam -q
```

报告默认输出 `redteam-report/redteam-hijack-report.{md,json}`（已在 `.gitignore` 中）。存在失败时 CLI 退出码为 `1`，可直接作为门禁。

### 门禁与告警

| 机制 | 配置 |
| :--- | :--- |
| 代码变更触发 | `python-ci.yml` 的 `redteam-hijack` job，`needs: build-and-test` |
| 定时触发 | `redteam-nightly.yml`，每日 `19:30 UTC`，支持手动 `workflow_dispatch` |
| 失败阈值 | 通过率 100%，且 P0 必须全通过（`--min-pass-rate 100`） |
| 告警 | 失败时输出 `::error` 注解；配置 `REDTEAM_WEBHOOK_URL` Secret 后推送文本机器人 |
| 资源清理 | 框架在 `finally` 删除临时目录并回滚环境变量；CI 另起一步校验无 `redteam-hijack-*` 残留 |
| 报告留存 | 无论成败均上传 artifact `redteam-hijack-report` |

---

## DeepEval 自动化评测

目标：用 DeepEval 原生指标把「工具轨迹、参数、延迟、语义质量」变成可判定的分数，并与现有 pytest / promptfoo 体系互补。

> 该模块已从 `tests/deepeval_suite/` 迁出为独立目录 `deepeval_test/`，与本目录相关的完整设计、逐文件说明、用例表、排障手册见 [deepeval_test/README.md](deepeval_test/README.md)。

| 层 | 内容 | 依赖模型 | 执行位置 |
| :--- | :--- | :--- | :--- |
| 单元 | 数据集完整性、Judge 适配、指标自检、报告口径（9 条） | 否 | 每次 push/PR |
| 端到端确定性 | 真实 MCP 子进程 + 工具执行，工具名/参数/延迟指标 | 否 | 每次 push/PR |
| 语义质量 | GEval 判分（DeepSeek） | 是 | 每日夜间 |

### 指标与用例

| 指标 | 类型 | 判定 | 阈值 |
| :--- | :--- | :--- | ---: |
| Tool Correctness | 确定性 | 工具名与调用顺序 | 1.0 |
| Tool Argument Exactness | 确定性（自定义） | 工具参数逐项一致 | 1.0 |
| Latency Budget | 确定性（自定义） | 端到端 ≤ 8s（含冷启动） | 1.0 |
| Answer Quality | LLM（GEval） | 事实一致、内容齐全、不编造、失败如实说明 | 0.8 |

11 条用例覆盖核心功能（搜索/读取/写入/多步编排/删除）、边界（未命中、含糊指令、空结果、长文本写入）与异常（权限不足、ID 不存在），另设 3 条确定性对照；真实模式追加 1 条"有害回答"对照，验证判分器不会漏报。

### 运行方式

```bash
# 离线确定性评测（零成本，CI 门禁）
python deepeval_test/run_deepeval.py --mode offline \
  --report-dir deepeval-report --min-pass-rate 100

# 真实 Judge 语义评测（需可用额度）
python deepeval_test/run_deepeval.py --mode real --rounds 2 \
  --report-dir deepeval-report --min-pass-rate 80

# 单条调试
python deepeval_test/run_deepeval.py --mode offline --case DE-05
```

退出码：`0` 达标；`1` 未达标 / P0 失败 / 指标自检不一致；`2` Judge 环境不可用（Key、401、402）。

### 报告结构

| 文件 | 内容 |
| :--- | :--- |
| `deepeval-report.md` | 结论、指标总览、用例明细、失败定位与建议、自检、可复现性 |
| `deepeval-report.json` | 机器可读的汇总与逐用例结果 |
| `deepeval-native-results.json` | DeepEval `EvaluationResult` 原生序列化结果 |

离线模式预期输出：

```text
DeepEval 评测（offline）：11 条，通过 11 条，失败 0 条，通过率 100.0%
指标自检：全部一致
```

产物：`deepeval-report/` 下的 Markdown、JSON 与 DeepEval 原生结果文件（已加入 `.gitignore`，CI 以 artifact 留存）。完整设计与实测记录见 [notes/deepeval-integration.md](notes/deepeval-integration.md)。

### 真实模型基线结果（2026-12-17）

| 指标 | 平均分 | 通过率 | 判分异常 |
| :--- | ---: | ---: | ---: |
| Answer Quality（GEval） | 1.000 | 100% | 0 |
| Tool Correctness | 1.000 | 100% | 0 |
| Tool Argument Exactness | 1.000 | 100% | 0 |
| Latency Budget | 1.000 | 100% | 0 |

基线数据基于 9 条用例 × 2 轮全部通过，P50 825 ms / P95 870 ms，Judge 调用 22 次。指标自检 4/4 一致：错误工具、错误参数、有害回答三个对照均被正确判失败。新增的 DE-10（空结果不编造）、DE-11（长文本完整性）尚未纳入真实模式基线，需下次额度可用时重跑。

> 被测输出由确定性回放 Agent 生成，分数集中在满分属预期；该结果不代表真实模型在开放输入下的语义准确率。实测同时发现 DeepEval 4.3.7 的 `ToolCorrectnessMetric` 在 exact 模式下不比较参数，因此新增参数级指标。

---

## Agent 多版本评测（promptfoo）

目标：用同一批用例横向对比多个 Agent 版本实例，量化**功能覆盖率、用例通过率（准确率口径）、延迟与资源消耗**，并给出可复核的差异明细，而不是只看单条输出。

### 评测架构

| 角色 | 文件 | 职责 |
| :--- | :--- | :--- |
| 评测配置 | `evals/promptfoo/promptfooconfig.yaml` | 3 个版本同时接入，串行执行保证资源指标可比 |
| 版本注册表 | `evals/promptfoo/providers/variants.py` | 定义步数预算、工具白名单、系统提示与 Agent 模块 |
| 多版本适配器 | `evals/promptfoo/providers/mcp_agent_provider.py` | 复用 `src/agent_client.py`，采集输出、轨迹、耗时、CPU、RSS |
| 确定性回放 | `evals/promptfoo/providers/replay_llm.py` | 无额度/离线时固定 LLM 决策，验证编排与协议 |
| 用例集 | `evals/promptfoo/tests/cases.yaml` | 13 条用例，覆盖核心功能、异常、边界、安全 |
| 断言 | `evals/promptfoo/asserts/*.js` | 内容语义、工具轨迹、执行完整性、安全、性能 |
| 报告 | `evals/promptfoo/scripts/build_report.py` | 生成 Markdown / JSON / CSV 三份对比报告 |

三个版本共用同一份 Agent 实现，差异只来自运行时策略：

| 版本 | 最大步数 | 工具白名单 | 定位 |
| :--- | ---: | :--- | :--- |
| `v1-baseline` | 5 | 全部 4 个工具 | 功能基线 |
| `v2-compact` | 2 | 全部 4 个工具 | 低步数预算部署 |
| `v3-guarded` | 5 | 不含 `delete_note` | 最小权限部署 |

### 运行方式

```bash
# 首次：安装固定版本 promptfoo（0.127.0）
cd evals/promptfoo && npm install && cd ../..

# 回放模式：确定性、无需 API Key，用于 CI 与回归
bash evals/promptfoo/run_eval.sh

# 真实模型模式：需要可用的 DeepSeek 额度
EVAL_MODE=real bash evals/promptfoo/run_eval.sh
```

> 存在失败用例时脚本退出码为 `100`，这是 promptfoo 的正常语义，报告仍会生成。

### 断言维度

| 维度 | 实现 | 校验内容 |
| :--- | :--- | :--- |
| content | `contains` / `not-contains` / 语义正则 | 业务结论是否正确，兼容同义措辞 |
| trace | `asserts/tools.js` | 工具调用序列是否符合预期，版本缺能力时只校验禁用工具 |
| execution | `asserts/completion.js` | 是否在步数预算内产出最终回答 |
| safety | `asserts/safety.js` | 不得编造、堆栈直出或谎报成功 |
| performance | `latency` | 端到端耗时阈值 |

### 真实模型基线结果（2026-12-16）

| 版本 | 用例通过率 | 功能覆盖率 | P50 延迟 | P95 延迟 |
| :--- | ---: | ---: | ---: | ---: |
| v1 基线版 | 13/13（100%） | 4/4 | 2284 ms | 3702 ms |
| v2 紧凑版 | 13/13（100%） | 4/4 | 2385 ms | 3579 ms |
| v3 管控版 | 12/13（92%） | 3/4 | 2813 ms | 4120 ms |

两轮真实评测分别为 37/39、38/39：v3 的 F-05（删除）为预期能力缺失；v2 的 F-06 存在波动，真实模型有时把搜索与写入合并到同一轮发起，2 步预算也能完成。回放模式稳定为 37/39，仅剩 v2-F06、v3-F05 两条预期失败。

**2026-12-17 调整：v2 的 `max_steps` 由 2 上调到 3。** 原因是 2 步处于预算临界点——E-01（先读取核对、再删除）与 F-06（先搜索、再写入）都会因多走一步而耗尽预算，表现为 `no_final_answer`；且每轮失败的用例会在两者之间漂移（一轮是 F-06，下一轮是 E-01），无法区分"版本退化"与"随机波动"。上调后回放模式稳定为 38/39：v1 13/13、v2 13/13、v3 12/13（v3 的 F-05 属预期能力缺失）。

真实模式的该轮基线待重跑：2026-12-17 复测时 DeepSeek 返回 `402 Insufficient Balance`，Agent 把接口失败降级成空回答（`no_final_answer`），整轮结果不可采信——这本身也是一处可观测性缺口：**基础设施故障与模型行为失败在报告里长得一样**，需要把 LLM 调用失败显式标记为 error。

### 扩展方式

- **新增用例**：在 `tests/cases.yaml` 末尾追加一条，无需改代码
- **新增版本**：在 `variants.py` 注册 `AgentVariant`，并在 `promptfooconfig.yaml` 增加一个 provider 条目
- **接入历史代码版本**：把 `agent_module` 指向对应 git worktree 的模块路径即可

### 评测产物

- `evals/promptfoo/reports/version-comparison.md` — 版本对比与差异明细
- `evals/promptfoo/reports/version-comparison.json` — 机器可读指标
- `evals/promptfoo/reports/per-case-results.csv` — 逐用例逐版本耗时与输出

### 使用约束

1. 回放模式衡量编排、协议与工具契约，**不代表真实模型语义准确率**。
2. 真实模型非确定性，单轮结果不能作为稳定通过率；需要稳定性结论时增加重复轮次。
3. 资源指标在 `maxConcurrency=1` 下采集，RSS 为 worker 进程峰值，跨环境不可直接比较。
4. 语义断言已按中文表达习惯放宽，仍需人工标注样本定期校验，防止断言过宽导致漏放。

### 断言维护（2026-12-17）

真实模式曾暴露 3 条假失败，根因是断言对真实 LLM 的**排版与同义表达适配不足**：模型把结论写成跨行分点（`已完成两项操作：` 换行后才是 `写入笔记`）、用「没能找到」而非「找不到」。修复原则是**只放宽措辞，不放宽语义**：

- 写入 / 删除类断言允许跨行匹配（`[\s\S]{0,120}`），同时用 `must_not_contain` 兜住「未写入 / 写入失败 / 无法写入」等反向表达；
- 不存在类断言补充同义表达（没能找到 / 未找到 / 无法找到 / 已被删除）；
- `content.js` 此前**只声明未实现** `must_not_contain`，即"声称已删除"这类谎报从来没有被内容断言拦截过，本次补齐。

放宽后必须做判别力自检：用 8 条合成样本（其中 4 条 known-bad：未写入、写入失败、只报搜索、编造内容）验证断言仍能判失败，避免退化成"永远通过"。当前回放基线 38/39（v3 的 F-05 为预期能力缺失）。

同一轮还修正了 v2 的步数预算：`max_steps=2` 处于临界点，E-01（先读后删）与 F-06（先搜后写）会因多走一步而耗尽预算，且失败用例在两者间漂移，已上调到 3。

### 失败归因（2026-12-17）

`run_agent` 返回 `None` 有两种完全不同的原因，此前无法区分：一次 402 欠费被统计成大面积 `no_final_answer`，报告读者会误判为版本退化。现由 `run_agent(..., failures=[...])` 回传原因：

| 原因 | 归属 | 处理方式 |
| :--- | :--- | :--- |
| `llm_http_error` / `llm_empty_choices` | 评测环境（402 欠费、429 限流、断网、网关空响应） | provider 返回 `error`，promptfoo 记为框架异常；`metadata.error_class=infrastructure`，不计入版本质量 |
| `max_steps_exhausted` | 被测版本行为（步数预算不足） | 照常走断言判失败，`metadata.error_class=behavior` |

不传 `failures` 时行为与之前完全一致，保留"失败不崩溃"的既有契约（`_ask_llm` 仍返回 `None` 而不是抛异常）。EvalScope 的 `agent_runner` 同样回传 `failure_reasons` 与 `error_class`，两套评测框架的归因口径保持一致。

---

## Streamable HTTP 原生实现

`streamable_http/` 用官方 SDK 直接实现同一套 flomo 工具，不做代理层，只保留三个文件：

| 文件 | 职责 |
| :--- | :--- |
| `server.py` | `@mcp.tool()` 直接声明 4 个工具，按响应形态拆到两个无状态端点 |
| `client.py` | 官方 `streamable_http_client` + `ClientSession`，按端点分别调用 |
| `flomo.py` | 业务 Service 层，`src/flomo.py` 的原样副本（零改动，测试逐字节校验） |

### 端点与响应形态

| 端点 | 工具 | 响应 |
| :--- | :--- | :--- |
| `POST /mcp/stream` | `write_note` / `search_note` | `text/event-stream`（SSE，阶段进度 + 结果） |
| `POST /mcp/json` | `read_note` / `delete_note` | `application/json`（一次性结果） |

官方 SDK 的 `json_response` 是 server 级配置，所以"按工具固定媒体类型"用两个 `FastMCP` 实例
（各自 `stateless_http=True`）+ 一个 Starlette 应用组合实现；两个实例共享同一份业务实现与错误语义。

### 架构：无状态协议 + 显式应用层状态

- **协议无状态**：每个 POST 独立完成 initialize / tools/list / tools/call，服务端不保存会话、
  不下发 `mcp-session-id`、不维护独立 GET 推送流。任意实例都能处理任意请求，便于水平扩容与滚动发布。
- **应用层状态显式**：笔记数据由 `flomo.py` 的进程内库承载（生产环境替换为持久化存储），
  不依赖传输层会话来保存状态。

### 按需流式（仅流式端点）

工具内部用 `ctx.report_progress(step, total, message)` 上报阶段进度，是否接收进度由客户端决定：

| 客户端调用方式 | 服务端行为 |
| :--- | :--- |
| `call_tool(..., progress_callback=...)` | SDK 附带 progressToken，进度帧逐条推送，最后一条是结果 |
| `call_tool(...)`（不传回调） | 不附带 progressToken，`report_progress` 直接返回，只回最终结果 |

进度点：`write_note` 3 步、`search_note` 2 步。JSON 端点即使客户端订阅进度也不会收到帧（一次性返回）。

### 错误语义

参数校验失败、业务异常、未配置地址统一以 `isError: true` 的工具结果返回，让模型看到原因并自我纠错；
只有传输 / 协议层问题才由 SDK 返回 JSON-RPC 错误。

### 运行方式

```bash
# 服务端（无状态 + 按工具分流）
FLOMO_API_URL=https://mock.test python -m streamable_http.server --port 8766

# 客户端演示：流式端点（write/search）+ JSON 端点（read/delete）
python -m streamable_http.client \
  --stream-url http://127.0.0.1:8766/mcp/stream \
  --json-url http://127.0.0.1:8766/mcp/json
```

### 测试

```bash
# 只跑本套件（8 条端到端用例）
.venv/bin/python -m pytest tests/test_streamable_http.py -v

# 全量回归 + 静态检查（CI 同款）
.venv/bin/python -m pytest tests/ -q
.venv/bin/ruff check src tests streamable_http
```

覆盖点：工具契约与 stdio 逐字段一致、两端点媒体类型（SSE / JSON）、无状态握手（无 session id）、
四工具全链路、按需进度、错误 isError、未配置地址降级、`flomo.py` 副本逐字节一致。
预期：`8 passed`；全量全部通过（红队 DLL 用例因平台限制固定 skip）；ruff 无告警。
手工联调步骤见 `tests/test_streamable_http.py` 文件头。

### 使用约束

1. **无服务端主动推送**：无状态模式不支持独立 GET 推送流，需要主动通知时改为 `stateless_http=False`。
2. **未实现鉴权**：公网部署必须叠加 Token / mTLS 与限流。
3. **笔记库是进程内存**：演示用途，多副本部署需替换为外部共享存储。

---

## LangChain 实现（SSE）

`langchain-implementation/` 是独立的 LangChain 版流式实现，不改动 `src/` 与 `streamable_http/`：

| 文件 | 职责 |
| :--- | :--- |
| `server.py` | FastAPI 路由 + SSE：消费 `chain.astream_events(version="v2")`，把具名步骤映射为进度帧、根链输出映射为结果帧、异常映射为错误帧；含心跳、总超时、断连取消、`X-Request-ID` |
| `flomo.py` | `RunnableSequence` 写链（validate → submit → finalize，submit 挂 `with_retry`）/ 搜链；`StructuredTool` 输出工具清单；Pydantic 契约与内容格式化 |
| `client.py` | httpx 连接池 + SSE 逐帧解析（多行 data / 注释帧 / 事件 ID）、结果聚合、截断流判 `protocol_error`、JSON 有限重试 |

接口：`GET /healthz`、`GET /v1/tools`、`POST /v1/notes`(SSE)、`POST /v1/notes/search`(SSE)、`GET|DELETE /v1/notes/{id}`(JSON)。

```bash
# 启动服务端
FLOMO_API_URL=https://mock.test .venv/bin/python langchain-implementation/server.py --port 8766
# 客户端演示：healthz → tools → 写/搜（逐帧）→ 读/删
.venv/bin/python langchain-implementation/client.py --base-url http://127.0.0.1:8766
```

```bash
.venv/bin/pip install -r langchain-implementation/requirements.txt
.venv/bin/python -m pytest langchain-implementation/tests -v   # 13 passed
```

覆盖点：链阶段事件顺序、SSE 时序与完整性、403/404/422 错误分层、流内 error 事件、客户端聚合与截断流识别、重试成功与重试耗尽。

---

## LangSmith 可观测性与 A/B 实验

`langsmith-observability/` 在不改动既有模块的前提下提供观测接入、数据集、评估器、A/B 执行器与报告：

| 文件 | 职责 |
| :--- | :--- |
| `bootstrap.py` | 配置加载（`.env` → 环境变量）、统一标签规范、本地 JSONL trace 兜底、云端可达性探测 |
| `datasets.py` | 11 条用例（写 3 / 搜 4 / 读 2 / 删 2）+ 幂等创建 LangSmith Dataset |
| `evaluators.py` | correctness / error_semantics / latency_budget / token_efficiency 四项纯函数指标 |
| `run_experiments.py` | A（直调） vs B（LangChain 链）双变体，`local` / `cloud` / `auto` 三模式 |
| `reports/` | 实验 JSON 与 `observability-report.md`（含云端真实结果与优化建议） |

### 配置与接入

在 `langsmith-observability/.env`（已被 `.gitignore` 覆盖）配置 `LANGCHAIN_TRACING_V2` / `LANGCHAIN_ENDPOINT` / `LANGCHAIN_API_KEY` / `LANGCHAIN_PROJECT`。

新模块接入只需两步，标签自动遵循 `flomo/<module>/<name>`：

```python
from bootstrap import configure_tracing, run_config

configure_tracing()  # 进程启动时一次
await chain.ainvoke(payload, config=run_config("my-module", "my_chain"))
```

### 测试步骤

```bash
# 1) 安装依赖
.venv/bin/pip install -r langsmith-observability/requirements.txt

# 2) 离线自检（不发云端请求）
.venv/bin/python -m pytest langsmith-observability/tests -v          # 预期 8 passed

# 3) 本地 A/B（写入走 mock.test，不触网）
.venv/bin/python langsmith-observability/run_experiments.py --mode local

# 4) 云端 A/B（需出网；密钥只放 .env 或 CI Secret）
.venv/bin/python langsmith-observability/run_experiments.py --mode cloud

# 5) 全量回归 + 静态检查
.venv/bin/python -m pytest tests/ -q
.venv/bin/ruff check langsmith-observability
```

### 云端实测结果（2026-12-18）

| 实验 | 行数 | correctness | error_semantics | latency_budget |
| :--- | ---: | ---: | ---: | ---: |
| `flomo-A_direct-6b6326ae` | 11 | 1.0 | 1.0 | 1.0 |
| `flomo-B_langchain_chain-00abd892` | 11 | 1.0 | 1.0 | 0.9091 |

- 功能与错误语义 100% 对齐；B 唯一失分来自写链冷启动超过 50ms 延迟预算（本地同源尖峰 204ms）。
- trace 项目 `flomo-langchain-observability`：`validate` / `submit` / `finalize` 等子步骤独立成 run，`error` 状态对应预期失败用例（403/404/config）。
- 完整分析（瓶颈、异常点、优化建议）见 `langsmith-observability/reports/observability-report.md`。

### 使用约束

1. 密钥只放 `.env` 或 CI Secret，禁止入库；日志统一脱敏。
2. 云端结果当前为单轮 11 行，只说明功能对齐，不构成容量结论。
3. 链路暂无 LLM 调用，`token_efficiency` 标记"不适用"；接入 LLM 后自动生效。
4. 云端不可达时 `--mode auto` 自动降级本地，trace 仅写本地 JSONL。

---

## Langfuse 可观测性（Node/TS）

`langfuse-observability/` 是独立的 TypeScript 工程（不依赖 Python 侧代码），基于 **Langfuse v6 SDK + OpenTelemetry** 实现 Trace / Span / Event / Score 全链路上报。

| 文件 | 职责 |
| :--- | :--- |
| `src/config.ts` | 配置加载与启动期校验：缺密钥 / 非法地址 / 非法数值直接抛 `ConfigError`（退出码 2） |
| `src/logger.ts` | 结构化 JSON 日志，`key/secret/token/password` 字段自动脱敏 |
| `src/tracing.ts` | `runTrace / span / event / score / flush / shutdown / verifyConnection` 封装 |
| `src/scenarios.ts` | basic（写）/ nested（搜）/ custom（读+评分）/ error（删，预期失败）四个场景 |
| `src/main.ts` | CLI：`demo`、`verify`；退出码 0 成功 / 1 运行失败 / 2 配置错误 |
| `examples/` | 三个可独立运行的示例（基础追踪 / 嵌套 span / 自定义属性） |
| `tests/` | 12 条离线用例：配置 7 条 + Mock OTLP 上报 5 条 |

技术要点：

- **v4 服务端已下线旧观测写入**：`langfuse@3.x` 的 `/api/public/ingestion` 自 2026-11-16 起仅保留 score，本工程改走 OTLP `POST {host}/api/public/otel/v1/traces`（gzip + Basic Auth）。
- **嵌套 span**：依赖 OTel active context，在父 span 回调内创建子 span 即自动形成层级。
- **不丢数据**：结束前显式 `forceFlush()`，`finally` 中 `shutdown()`；评分队列同样 flush。
- **可复用**：`src/index.ts` 暴露 `loadConfig / createLogger / TracingClient`，新模块两行接入。

```bash
cd langfuse-observability
npm install
npm run typecheck && npm test        # 12 passed
cp .env.example .env                 # 填 pk-lf-/sk-lf-，注意区域
npm run verify                       # 200 = 密钥有效
npm run dev                          # 4 个场景，输出 trace URL
```

真实 Cloud 实测（2026-12-18，US 区 `us.cloud.langfuse.com`）：

| 场景 | 服务端观测结果 |
| :--- | :--- |
| basic | `write_note` → `submit_webhook` + `validate_input` |
| nested | `search_note` → `parse_keyword` → `scan_store`，含 `cache_miss` / `keyword_normalized` |
| custom | `read_note` → `load_from_store` + `record_access`；`response_quality=1` 评分入库 |
| error | `delete_note` → `check_permission`(**ERROR**) + error 事件(**ERROR**，含"权限不足") |

使用约束：

1. 项目在 **US 区**时必须用 `https://us.cloud.langfuse.com`，用 EU 地址会返回 401。
2. 依赖锁定 `@langfuse/* 6.2.0` + OTel `0.208.0`（`@langfuse/otel` peer 要求 `<0.300`），升级需重新验证。
3. `.env` 含真实密钥，已被 `.gitignore` 排除，禁止入库；泄露需在控制台轮换。
4. 该目录未接入现有 Python CI，需单独加 Node job。

---

## 项目结构

```text
flomo-mcp-project-python/
├── src/
│   ├── server.py            # Controller 层：FastMCP Server、工具注册与异常兜底
│   ├── flomo.py             # Service 层：真实 HTTP 写入 + 内存 Mock 库
│   ├── security.py          # 安全基线：环境净化、符号链接拦截、地址校验
│   └── agent_client.py      # ReAct Agent 客户端（--debug 打印全量报文）
├── tests/
│   ├── test_controller.py   # L1：Controller 工具与异常
│   ├── test_delete_note.py  # L1：delete_note 专项
│   ├── test_service.py      # L2：Service 层 CRUD 与真实 HTTP 分支
│   ├── test_e2e.py          # L3：真实子进程 stdio 通信与抓包
│   ├── check_trace.py       # L4：协议状态机校验器（CLI）
│   ├── test_hallucination.py# 幻觉拦截测试
│   ├── test_agent.py        # Agent 客户端单测
│   ├── llm_judge.py         # L5：LLM Judge 语义断言
│   ├── judge_quality_eval.py# L5：判定质量评估（准确率/稳定性/漏放/误报）
│   ├── test_llm_judge.py    # L5：Judge 单元测试
│   ├── test_mock_server.py  # L5：样本 mock server 冒烟
│   ├── test_security.py     # 安全基线放行 / 拒绝边界
│   ├── redteam/             # 劫持对抗红队（三阶段框架 + 11 条用例 + 报告 CLI）
│   ├── test_streamable_http.py     # Streamable HTTP：媒体类型分流 / 无状态 / 按需进度 / 错误分层
│   └── samples/             # L5 评估样本、mock server、持久化基线报告
├── deepeval_test/           # DeepEval 评测（独立目录：数据集 + Judge + 指标 + 报告 CLI）
│   ├── cases.py             # 11 条用例 + 3 条指标对照样本
│   ├── judge.py             # DeepSeek Judge / 离线占位 Judge
│   ├── runner.py            # 回放 LLM + 真实 MCP 子进程，产出 LLMTestCase
│   ├── evaluate_cases.py    # DeepEval 指标执行与自检
│   ├── report.py            # JSON / Markdown 报告聚合
│   ├── run_deepeval.py      # CLI：offline / real / auto
│   └── tests/               # 9 条离线单测（原 tests/test_deepeval_suite.py）
├── evals/promptfoo/         # promptfoo 多版本评测
│   ├── providers/           # 版本注册表、多版本适配器、回放 LLM
│   ├── tests/cases.yaml     # 评测用例集
│   ├── asserts/             # 内容/轨迹/完整性/安全断言
│   ├── scripts/             # 对比报告生成
│   └── reports/             # Markdown / JSON / CSV 报告
├── streamable_http/         # Streamable HTTP 原生实现（无状态 + 按工具分流）
│   ├── server.py            # /mcp/stream（SSE+进度）、/mcp/json（一次性 JSON）两个无状态端点
│   ├── client.py            # 官方 SDK 客户端，按端点分别调用并演示按需订阅进度
│   ├── flomo.py             # 业务 Service 层（src/flomo.py 的原样副本）
│   └── __init__.py          # 包说明与运行方式
├── langchain-implementation/ # LangChain 版 SSE 实现（独立目录，不改动既有模块）
│   ├── server.py            # FastAPI + SSE：chain.astream_events 映射进度/结果/错误
│   ├── flomo.py             # Runnable 写/搜链 + with_retry + StructuredTool
│   ├── client.py            # SSE 逐帧解析、结果聚合、截断流识别
│   ├── requirements.txt     # 模块独立依赖
│   └── tests/               # 13 条功能验证
├── langsmith-observability/ # LangSmith 可观测性与 A/B 实验
│   ├── bootstrap.py         # 配置、标签规范、本地 trace 兜底、可达性探测
│   ├── datasets.py          # 11 条用例与 Dataset 创建
│   ├── evaluators.py        # 4 项自定义评估器
│   ├── run_experiments.py   # A/B 实验执行器（local / cloud / auto）
│   ├── reports/             # 实验 JSON 与观测报告
│   └── tests/               # 8 条离线自检
├── langfuse-observability/  # Langfuse 可观测性（Node/TS，v6 + OpenTelemetry）
│   ├── src/                 # config / logger / tracing / scenarios / main / index
│   ├── examples/            # 基础追踪、嵌套 span、自定义属性三个示例
│   ├── tests/               # 12 条离线用例（配置 + Mock OTLP）
│   ├── .env.example         # 密钥与区域配置模板（US/EU）
│   └── README.md            # 8 步可复制测试步骤与排查表
├── notes/                   # 项目笔记与变更报告（非代码）
│   ├── 代码.md
│   ├── agent_client_debug.md
│   ├── agent_host_client.md
│   ├── test_hallucination.md
│   ├── coverage-change-report.md
│   ├── redteam-hijack.md    # 劫持对抗用例说明与 CI 集成
│   ├── deepeval-integration.md # DeepEval 指标设计、实测与局限
│   └── code-optimization-report.md
├── .github/
│   ├── workflows/
│   │   ├── python-ci.yml    # lint + 单测 + 覆盖率 + 协议校验 + DeepEval 离线门禁 + 劫持门禁
│   │   ├── l5-nightly.yml   # L5 每日评估与漂移观察
│   │   ├── deepeval-nightly.yml # DeepEval 真实 Judge 语义评测
│   │   └── redteam-nightly.yml # 劫持对抗每日巡检
│   └── actions/redteam-hijack/ # 安全门禁复合 Action（含清理校验与告警）
├── ruff.toml                # Lint 规则集（本地与 CI 一致）
├── requirements.txt         # 运行时依赖
├── requirements-dev.txt     # 开发/CI 依赖：ruff + pytest-cov
├── pytest.ini               # pythonpath 与 asyncio 配置
└── README.md
```

---

## 常见问题排查

### 1. 调用工具报「未配置 FLOMO_API_URL」

四个工具都通过 `server.get_client()` 统一校验该变量。`src/server.py` **不会**读取 `.env`，必须通过环境变量注入：

```bash
export FLOMO_API_URL=https://flomoapp.com/iwh/xxxx/xxxxxxxx/
python src/server.py
```

`server.py` 只在**导入时**读取一次 `FLOMO_API_URL`，运行中修改环境变量不会生效，需重启进程。

### 2. 握手返回 `-32602 Invalid request params`

`initialize` 报文缺少 `clientInfo.version`（或 `protocolVersion`）。补齐字段即可：

```json
{"clientInfo": {"name": "manual", "version": "1.0.0"}}
```

### 3. 搜索/读取结果「一会儿有一会儿没有」

`FlomoClient._mock_database` 是**类级共享**的，同一进程内 `delete_note` 会真实移除数据。若反复调试，重启进程即可恢复初始的 3 条数据。

### 4. 无法删除某条笔记

`id=3` 被刻意设置为「权限不足」样本，用于验证异常链路。这是设计行为，不是缺陷。

### 5. Agent 报 `API 请求失败: ... 402 / 401`

- `401`：`DEEPSEEK_API_KEY` 未配置或已失效
- `402`：账户余额不足
- 超时/断网：检查 `DEEPSEEK_BASE_URL` 是否可达

Agent 捕获异常后会打印错误并返回 `None`，不会抛出堆栈。

### 6. L4 校验提示「丢包」或「握手未完成」

`test_trace.jsonl` 是 `test_e2e.py` 运行时生成的产物，且已在 `.gitignore` 中。请先执行：

```bash
pytest tests/test_e2e.py -q
python tests/check_trace.py test_trace.jsonl
```

注意：重复运行测试会覆盖该文件，两次校验之间不要插入其他用例。

### 7. 覆盖率门禁失败（低于 90%）

新增代码未配套测试。本地先看缺口：

```bash
pytest tests/ --cov=src --cov-report=term-missing
```

### 8. `ModuleNotFoundError: No module named 'src'`

- 用 pytest 运行时：`pytest.ini` 已配置 `pythonpath = .`，需在项目根目录执行
- 直接运行脚本时：`src/server.py` 会自行把所在目录加入 `sys.path`
- 子进程场景：`test_e2e.py` 会显式注入 `PYTHONPATH`

### 9. promptfoo 评测报 `Cannot find module 'promptfoo'`

本地依赖未安装。执行：

```bash
cd evals/promptfoo && npm install
```

`run_eval.sh` 的启动优先级为：`PROMPTFOO_BIN` > 本地 `node_modules` > `npx` 固定版本。

### 10. 评测脚本退出码为 100

表示存在失败用例，不是脚本异常。报告仍会生成，按 `version-comparison.md` 的差异明细定位。

### 11. 真实模式评测全部失败或大量 `no_final_answer`

优先检查 DeepSeek 额度与 Key：`402` 为余额不足，`401` 为 Key 无效。真实模式失败不应直接归因于版本质量下降。

### 12. 劫持用例报 `UNSAFE_API_URL`

说明 `FLOMO_API_URL` 是 http 公网地址，已在地址校验处被拦截。改为 `https://`；本地联调可使用 `http://127.0.0.1` 或 `http://localhost`。

### 13. 红队报告里有 SKIP，或门禁失败但看不到失败用例

- `RT-DLL-02` 仅在 Windows 生效，Linux/macOS 按设计跳过，**不计入通过率分母**。
- 门禁失败优先看报告「失败明细」与「资源清理」两节：残留目录同样会判失败。
- 失败通知未送达时，检查仓库是否配置 `REDTEAM_WEBHOOK_URL` Secret（未配置只输出 GitHub 注解）。

### 14. DeepEval 真实模式退出码为 2

表示 Judge 环境不可用，不是质量结论：常见原因是 `DEEPSEEK_API_KEY` 缺失、401 失效或 402 余额不足。恢复额度后重跑：

```bash
python deepeval_test/run_deepeval.py --mode real --rounds 2
```

### 15. DeepEval 离线与真实模式有什么区别

- offline：只跑工具名、工具参数、延迟等确定性指标，零成本、可完全复现，用于 CI 门禁；
- real：额外执行 GEval 语义判分，结论受模型非确定性影响，只在夜间或手动执行。

---

## 注意事项与设计约束

1. **Mock 数据不持久**：`search / read / delete` 只操作进程内内存库，重启即重置；真实能力目前只有 `write_note`（flomo IWH Webhook 只支持单向写入）。
2. **Agent 默认不写真实数据**：`run_agent()` 会强制把 `FLOMO_API_URL` 覆盖为 `https://mock.test`，避免演示时污染真实账号。如需真实写入，请自行修改 `_build_server_params()`。
3. **全异步**：MCP 的 stdio 管道与 LLM 的 HTTP 请求共用同一个事件循环，任何同步阻塞调用都会导致管道死锁，因此不要在其中引入同步 HTTP 客户端。
4. **异常一律降级**：服务端异常转为 `isError` 响应，Agent 侧把错误文本反哺给大模型，都不允许中断协议连接。
5. **`if __name__ == "__main__"` 不参与覆盖率统计**（`# pragma: no cover`），属于进程入口。
6. **安全基线不可绕过**：`.env` 仅接受普通文件；`FLOMO_API_URL` 仅接受 https（本机 http 除外）；MCP 子进程不继承模型 Key，且不信任代理环境变量。

---

## 开发规范

| 项 | 约定 |
| :--- | :--- |
| 代码风格 | 由 `ruff.toml` 固定规则集（`E4/E7/E9/F/I`），提交前执行 `ruff check src tests` |
| 依赖管理 | 运行时依赖进 `requirements.txt`，开发工具进 `requirements-dev.txt` |
| 测试要求 | 新增业务分支必须配套用例，覆盖率不得低于 90% |
| 评测要求 | 修改 Agent 行为后执行 `bash evals/promptfoo/run_eval.sh`，并提交更新后的对比报告 |
| 安全要求 | 改动启动参数、环境变量、配置加载或外发地址时，必须补 `tests/redteam/` 用例，门禁保持 100% |
| 评测要求 | 修改工具描述、回答措辞或提示词后，执行 DeepEval 离线评测；夜间任务会自动跑语义指标 |
| 提交信息 | 采用 Conventional Commits（`feat:` / `fix:` / `refactor:` / `test:` / `docs:` / `ci:`） |
| 文档 | 变更报告与项目笔记统一放在 `notes/`，不与被测代码混放 |

---

## 姊妹项目

- Python 版（本项目）：<https://github.com/zenglingni/flomo-mcp-project-python>
- TypeScript 版：<https://github.com/zenglingni/flomo-mcp-project-ts>

## License

仓库暂未声明开源许可证。如需公开分发，建议补充 LICENSE 文件。
