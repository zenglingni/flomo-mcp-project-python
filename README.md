# Flomo-MCP-Python

[![Python MCP QA Pipeline](https://github.com/zenglingni/flomo-mcp-project-python/actions/workflows/python-ci.yml/badge.svg)](https://github.com/zenglingni/flomo-mcp-project-python/actions/workflows/python-ci.yml)
![Python](https://img.shields.io/badge/Python-3.11%2B-blue)
![MCP](https://img.shields.io/badge/MCP-FastMCP-orange)
![Coverage](https://img.shields.io/badge/Coverage-100%25-brightgreen)
![License](https://img.shields.io/badge/License-Not%20specified-lightgrey)

一个基于 **Model Context Protocol (MCP)** 的 Flomo 笔记服务端，配一个 DeepSeek 驱动的 **ReAct Agent 客户端**，以及围绕它搭起来的**完整测试与评测工程**：L1-L5 分层测试、协议状态机校验、LLM Judge 语义评测、DeepEval 指标评测、promptfoo 多版本对比、EvalScope 端到端行为评测、LangSmith / Langfuse 可观测性，外加劫持对抗红队与 CI 门禁。

这个仓库的重点不在于"能跑通一个 MCP Server"，而在于**把 Agent 系统的质量变成可执行、可复现、可归因的断言**。

---

## 目录

- [0. 三分钟读懂这个仓库](#0-三分钟读懂这个仓库)
- [0.1 开发流程（轻量 SDD）](#01-开发流程轻量-sdd)
- [1. 能力全景](#1-能力全景)
- [2. 架构设计](#2-架构设计)
- [3. 快速开始](#3-快速开始)
- [4. MCP 工具契约](#4-mcp-工具契约)
- [5. Agent 客户端](#5-agent-客户端)
- [6. 测试体系（L1-L5）](#6-测试体系l1-l5)
- [7. 质量评测四条路线](#7-质量评测四条路线)
- [8. 可观测性](#8-可观测性)
- [9. 传输层三种实现](#9-传输层三种实现)
- [10. 安全与劫持对抗](#10-安全与劫持对抗)
- [11. CI/CD 流水线](#11-cicd-流水线)
- [12. 项目结构](#12-项目结构)
- [13. 排障手册](#13-排障手册)
- [14. 设计约束与已知限制](#14-设计约束与已知限制)
- [15. 开发规范](#15-开发规范)
- [16. 文档索引](#16-文档索引)

---

## 0. 三分钟读懂这个仓库

**它是三层结构 + 六套验证手段**：

```
                 ┌──────────────────────────────┐
   用户指令 ───▶ │ Agent（DeepSeek + ReAct）     │ src/agent_client.py
                 └──────────────┬───────────────┘
                                │ stdio / JSON-RPC 2.0
                 ┌──────────────▼───────────────┐
                 │ MCP Server（FastMCP）         │ src/server.py
                 └──────────────┬───────────────┘
                                │ Python 调用
                 ┌──────────────▼───────────────┐
                 │ Service（FlomoClient）        │ src/flomo.py
                 └──────────────────────────────┘
```

| 你想确认的事 | 看哪里 | 一条命令 |
| :--- | :--- | :--- |
| 服务端功能对不对 | [§6 测试体系](#6-测试体系l1-l5) | `pytest tests/ -q` |
| Agent 编排对不对 | [§7.3 EvalScope](#73-evalscope端到端行为评测) | `.venv-evalscope/bin/python evals/evalscope/run_eval.py` |
| 工具轨迹/参数/延迟是否达标 | [§7.1 DeepEval](#71-deepeval工具轨迹--参数--语义质量) | `python deepeval_test/run_deepeval.py --mode offline` |
| 多个 Agent 版本谁更好 | [§7.2 promptfoo](#72-promptfoo多版本横向对比) | `bash evals/promptfoo/run_eval.sh` |
| 线上链路可观测吗 | [§8 可观测性](#8-可观测性) | `npm run dev`（Langfuse）/ `run_experiments.py`（LangSmith） |
| 会不会被环境/进程/动态库劫持 | [§10 安全红队](#10-安全与劫持对抗) | `python tests/redteam/run_redteam.py` |

**当前实测基线**（本机 macOS，Python 3.11.14，2026-12-18）：

```text
pytest tests/ deepeval_test/tests -q      →  113 passed, 1 skipped（114 collected）
src 覆盖率（--cov=src）                    →  260 语句 / 0 未覆盖 / 100%
ruff check src tests deepeval_test        →  All checks passed!
deepeval_test/... --mode offline          →  11/11 通过，退出码 0
langchain-implementation/tests            →  13 passed
langsmith-observability/tests             →  8 passed
langfuse-observability（vitest）           →  12 passed
```

> 唯一 skip 是 `RT-DLL-02`：Windows 原生动态库加载面在 Linux/macOS 不存在，按设计登记为 N/A，不计入通过率分母。

---

## 0.1 开发流程（轻量 SDD）

流程约束只有一份常驻规则：[.trae/rules/project_rules.md](.trae/rules/project_rules.md)。原则是**先规范、后编码、留痕迹**，不建第二份流程文档、第二份 PRD、第二份开发计划。

| 阶段 | 做什么 | 出口条件（不满足不进入下一阶段） |
| :--- | :--- | :--- |
| **S1 SPEC** | 复制 `specs/_template/spec.md`，填目标 / 范围 / 验收 / 任务 | 范围与验收被确认，`status: ready` |
| **S2 BUILD** | 按任务表逐条实现，**一次只做一个 T** | 该 T 的验收命令在本机跑通，证据表立即追加一行 |
| **S3 PROVE** | 跑回归 + 可用性检查 | 证据齐全，`status: done`，提交 |

**产品文档索引**（一个产品一套：需求范围看 PRD，怎么做看 DEV-PLAN，视觉以 HTML 原型为准，本次做什么看 spec）

| 产品 | PRD | DEV-PLAN | 视觉 | 执行入口 |
| :--- | :--- | :--- | :--- | :--- |
| MCP 主链路 | — | — | — | `specs/real-agent-mode/`、`specs/api-json/`、`specs/api-contract-snapshot/` |
| 测试平台 | [PRD-test-platform.md](PRD-test-platform.md) | [DEV-PLAN-test-platform.md](DEV-PLAN-test-platform.md) | [ui-prototype/index.html](ui-prototype/index.html) | [specs/test-platform/](specs/test-platform/spec.md) |
| iOS 客户端 | [PRD-ios-client.md](PRD-ios-client.md) | [DEV-PLAN-ios-client.md](DEV-PLAN-ios-client.md) | `ui-prototype/ios/` | [specs/ios-client/](specs/ios-client/spec.md) |
| Android 客户端 | [android-client/PRD-android-client.md](android-client/PRD-android-client.md) | [android-client/DEV-PLAN-android-client.md](android-client/DEV-PLAN-android-client.md) | [android-client/UI-DESIGN-android-client.md](android-client/UI-DESIGN-android-client.md) | [specs/android-client/](specs/android-client/spec.md) |
| 校友小程序 | [alumni-miniapp/PRD.md](alumni-miniapp/PRD.md) | [alumni-miniapp/DEV-PLAN.md](alumni-miniapp/DEV-PLAN.md) | [alumni-miniapp/ui-prototype/index.html](alumni-miniapp/ui-prototype/index.html) | [specs/alumni-miniapp/](specs/alumni-miniapp/spec.md) |

**必须先写 spec 的触发条件**：新增目录 / 模块 / 服务 / 脚本入口；一次改动跨 ≥ 2 个文件或 ≥ 20 行有效代码；引入或升级依赖；改数据模型、协议格式、路由、CI 配置；改动会影响他人使用方式（命令、接口、页面）。
**豁免**：错别字、注释、格式化；单文件 < 20 行且不改变行为的修复；回滚上一次提交。

**门禁命令**（任一失败：不提交、不标 done）

```bash
# G3：本阶段只应出现新增文件
git status --porcelain | grep -v '^?? ' && echo "❌ 有已跟踪文件被改" || echo "✅"

# 静态检查 + 新模块测试（以 test-platform 为例，其他产品换成自己的路径与阈值）
.venv/bin/ruff check test_platform
.venv/bin/pytest test_platform/tests -q --cov=test_platform --cov-fail-under=80

# 旧链路回归（必须与 CI 同款）
.venv/bin/pytest tests/ deepeval_test/tests -q --cov=src --cov-fail-under=90

# 协议 trace 校验
.venv/bin/python tests/check_trace.py test_trace.jsonl
```

---

## 1. 能力全景

| # | 能力 | 目录 | 技术栈 | 验证入口 | 最近实测 |
| ---: | :--- | :--- | :--- | :--- | :--- |
| 1 | MCP Server（4 工具，stdio） | `src/` | FastMCP、httpx、asyncio | `python src/server.py` | 100% 覆盖 |
| 2 | ReAct Agent 客户端 | `src/agent_client.py` | OpenAI 兼容协议 + MCP SDK | `python src/agent_client.py` | 17 条单测 |
| 3 | 分层测试 L1-L5 + 协议校验 | `tests/` | pytest、respx、自研状态机 | `pytest tests/ -q` | 105 collected |
| 4 | 劫持对抗红队 | `tests/redteam/` | 三阶段框架（模拟/检测/验证） | `python tests/redteam/run_redteam.py` | 11 条，1 条 N/A |
| 5 | DeepEval 指标评测 | `deepeval_test/` | deepeval 4.3.7 + 回放 LLM | `python deepeval_test/run_deepeval.py` | 11/11 |
| 6 | 多版本横向评测 | `evals/promptfoo/` | promptfoo 0.127.0 | `bash evals/promptfoo/run_eval.sh` | 13 用例 × 3 版本 |
| 7 | 端到端行为评测 | `evals/evalscope/` | EvalScope 1.16.0 | `.venv-evalscope/bin/python evals/evalscope/run_eval.py` | 17/17（默认 ×1.5 预算） |
| 8 | 数据集 + A/B 实验 | `langsmith-observability/` | LangSmith SDK、LangChain | `run_experiments.py --mode cloud` | A/B 各 11 行 |
| 9 | Trace/Span/Score 上报 | `langfuse-observability/` | Langfuse v6 + OTel 0.208 | `npm run dev` | 4 场景验证 |
| 10 | Streamable HTTP 原生实现 | `streamable_http/` | 官方 SDK 无状态双端点 | `python -m streamable_http.server` | 8 条 E2E |
| 11 | LangChain SSE 实现 | `langchain-implementation/` | FastAPI + Runnable + `astream_events` | `python langchain-implementation/server.py` | 13 条 |
| 12 | CI 门禁 | `.github/` | GitHub Actions | push / PR / 定时 | 4 条 workflow |

**数字口径**（避免把不同层级的用例混在一起）：

| 统计口径 | 数量 |
| :--- | ---: |
| 主测试套件 `tests/` | 105 collected（104 passed + 1 skipped） |
| DeepEval 接入层单测 `deepeval_test/tests/` | 9 |
| **Python 主链路合计**（`pytest tests/ deepeval_test/tests`） | **114 collected / 113 passed / 1 skipped** |
| 独立子项目测试（LangChain 13 + LangSmith 8 + Langfuse 12） | 33 |
| `src/` 语句覆盖率 | 260 / 100% |
| CI 覆盖率红线 | 90% |

---

## 2. 架构设计

### 2.1 分层

| 层 | 文件 | 职责 | 不该做的事 |
| :--- | :--- | :--- | :--- |
| Controller | `src/server.py` | `@mcp.tool()` 注册、参数类型校验、异常包装为 `isError` | 不写业务逻辑、不直连外部 HTTP |
| Service | `src/flomo.py` | `FlomoClient`：真实写入 + 内存 Mock 库 | 不感知 MCP 协议、不依赖任何传输层 |
| Agent | `src/agent_client.py` | ReAct 主循环、工具调度、结果反哺、失败归因 | 不直接操作笔记数据 |
| 安全基线 | `src/security.py` | 环境变量净化、`.env` 符号链接拦截、外发地址校验 | 不做业务判断 |
| 传输层扩展 | `streamable_http/`、`langchain-implementation/` | 同一套能力换一种传输/编排方式 | 不修改 `src/` 的既有语义 |

**为什么这样分**：Service 层可被 Controller、Agent、单测、EvalScope 四处复用；传输层可以整层替换（stdio → HTTP → SSE）而不动业务语义；这样"评测同一份实现、只换入口"才有意义。

### 2.2 一次工具调用的完整链路

```
用户："帮我搜一下 MCP 的笔记，有的话再写一条"
  │
  ├─ agent_client.run_agent()
  │    ├─ _build_server_params()      sys.executable + 绝对路径，强制 FLOMO_API_URL=https://mock.test
  │    ├─ stdio_client(...)           拉起 src/server.py 子进程
  │    ├─ initialize → tools/list     4 个工具 → _to_openai_tools() 转 Function Calling 格式
  │    └─ 循环 ≤ max_steps：
  │         ├─ _ask_llm()             DeepSeek 返回 tool_calls；异常/空 choices 写进 failures
  │         ├─ _execute_tool()        MCP tools/call；非法 JSON / 工具异常 / 空返回降级为文本
  │         └─ 结果反哺 messages → 下一轮
  │
  └─ 无 tool_calls → 输出最终回答
```

### 2.3 三个贯穿全局的设计选择

1. **异常永不中断协议**：Service 异常 → Controller 包成 `ValueError` → MCP `isError: true` → Agent 把错误文本反哺大模型。模型看到原因才能自我纠错。
2. **LLM 故障与行为失败必须分开归因**：`run_agent(..., failures=[...])` 回传 `llm_http_error` / `llm_empty_choices`（环境问题）与 `max_steps_exhausted`（版本行为）。否则一次 402 欠费会被读成"版本大幅退化"。
3. **评测里的"模型层"可替换**：`llm_client` 是模块级变量，评测可用 `ReplayLLM` 临时替换（`finally` 归还）。于是协议、工具、服务端、编排仍然真跑，只有决策层确定化。

---

## 3. 快速开始

### 3.1 环境要求

| 项 | 版本 | 用途 |
| :--- | :--- | :--- |
| Python | 3.11+（CI 用 3.12） | 主工程与全部 Python 子项目 |
| Python | 3.12 | 仅 EvalScope 需要（`evals/evalscope/README.md` 说明为何必须独立 venv） |
| Node.js | ≥ 20 | Langfuse 工程 |
| Node.js | ≥ 18 | promptfoo 多版本评测 |
| DeepSeek API Key | 可选 | Agent 客户端、`--mode real`、`--mode cloud` 才需要 |

### 3.2 安装

```bash
git clone https://github.com/zenglingni/flomo-mcp-project-python.git
cd flomo-mcp-project-python

python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate

pip install -r requirements.txt       # 运行时依赖
pip install -r requirements-dev.txt   # ruff + pytest-cov + deepeval==4.3.7
```

依赖边界（新增代码时别装错地方）：

| 文件 | 内容 |
| :--- | :--- |
| `requirements.txt` | `mcp<2.0.0`、`pytest`、`pytest-asyncio`、`pytest-mock`、`httpx`、`respx`、`openai`、`python-dotenv` |
| `requirements-dev.txt` | `-r requirements.txt` + `ruff>=0.17` + `pytest-cov>=6` + `deepeval==4.3.7`（钉版本，保证指标模板与原生结果结构稳定） |
| `langchain-implementation/requirements.txt` | `langchain-core`、`fastapi`、`uvicorn`、`httpx`、`pytest` |
| `langsmith-observability/requirements.txt` | `langsmith`、`langchain-core`、`pytest` |
| `langfuse-observability/package.json` | `@langfuse/* 6.2.0` + OTel `0.208.0` + vitest |
| `evals/promptfoo/package.json` | `promptfoo 0.127.0`（仅工具链） |
| `evals/evalscope/` | 无 requirements，用 `.venv-evalscope` 独立安装 EvalScope 1.16.0 |

### 3.3 配置

根目录 `.env`（已被 `.gitignore` 排除，**只有 Agent 客户端会自动 `load_dotenv()`**）：

```dotenv
# 服务端必填：flomo IWH Webhook 完整地址
FLOMO_API_URL=https://flomoapp.com/iwh/xxxx/xxxxxxxx/

# 运行 Agent 时必填
DEEPSEEK_API_KEY=sk-xxxxxxxxxxxxxxxx
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-chat
```

| 变量 | 必填 | 默认 | 作用域 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `FLOMO_API_URL` | 服务端必填 | 空 | `server.py` / `flomo.py` | 为空 → 四个工具统一报「未配置 FLOMO_API_URL」；含 `mock.test` → 写入走本地 Mock 分支 |
| `DEEPSEEK_API_KEY` | Agent 必填 | `sk-xxx` | `agent_client.py` | 401 = Key 无效 |
| `DEEPSEEK_BASE_URL` | 否 | `https://api.deepseek.com` | `agent_client.py` | 任意 OpenAI 兼容网关 |
| `DEEPSEEK_MODEL` | 否 | `deepseek-chat` | `agent_client.py` | 模型名 |
| `LLM_JUDGE_ENABLED` | 否 | 空 | `tests/llm_judge.py` | 置 `1` 才执行真实语义判定 |
| `EVALSCOPE_BUDGET_SCALE` | 否 | `1.5` | `evals/evalscope/scoring.py` | 延迟预算倍率，必须是 >0 的数字，非法值直接退出码 2 |
| `GITHUB_SHA` | 否 | 空 | `deepeval_test/run_deepeval.py` | 写入报告 `git_sha`，本地走 `git rev-parse` 兜底 |

> `src/server.py` **不读 `.env`**，启动时必须显式注入环境变量（或在 MCP Host 配置里指定 `env`）。

### 3.4 启动 MCP Server 并手工验证

```bash
FLOMO_API_URL=https://flomoapp.com/iwh/xxxx/xxxxxxxx/ python src/server.py
```

服务以 **stdio** 传输启动。不装任何客户端也能验证握手：

```bash
printf '%s\n' \
'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"manual","version":"1.0.0"}}}' \
'{"jsonrpc":"2.0","method":"notifications/initialized"}' \
'{"jsonrpc":"2.0","id":2,"method":"tools/list"}' \
| FLOMO_API_URL=https://mock.test python src/server.py
```

预期：两条响应；`id:2` 里含 4 个工具定义。

> `protocolVersion` 与 `clientInfo.version` 都不能省，否则返回 `-32602 Invalid request params`。

### 3.5 运行 Agent

```bash
python src/agent_client.py            # 普通模式
python src/agent_client.py --debug    # 打印 LLM HTTP 报文 + MCP JSON-RPC 报文
```

Agent 会**强制把 `FLOMO_API_URL` 覆盖为 `https://mock.test`**，不会污染真实账号。

### 3.6 跑测试

```bash
# 主链路（含 DeepEval 接入层单测）
.venv/bin/python -m pytest tests/ deepeval_test/tests -q

# 覆盖率门禁（CI 同款）
.venv/bin/python -m pytest tests/ deepeval_test/tests \
  --cov=src --cov-report=term-missing --cov-fail-under=90

# 静态检查
.venv/bin/ruff check src tests deepeval_test

# 子项目
.venv/bin/python -m pytest langchain-implementation/tests -q     # 13 passed
.venv/bin/python -m pytest langsmith-observability/tests -q      # 8 passed
cd langfuse-observability && npm test                            # 12 passed
```

---

## 4. MCP 工具契约

### 4.1 四个工具

| 工具 | 入参 | 返回 | 异常 |
| :--- | :--- | :--- | :--- |
| `write_note` | `content: str` | `Write success: {...}` | 空内容 → `invalid content`；未配置地址 → `未配置 FLOMO_API_URL` |
| `search_note` | `keyword: str` | `Found N notes: [{...}]`（**含数据本体**） | 空关键词 → `keyword is required` |
| `read_note` | `id: int` | `Note Details: {...}` | `id<=0` → `note id is required`；不存在 → `找不到 ID 为 {id} 的笔记` |
| `delete_note` | `id: int` | `笔记 (ID: {id}) 已成功删除` | `id=3` → `权限不足(mock模拟)`；不存在 → `...，无法删除` |

**写入分支**：`FLOMO_API_URL` 不含 `mock.test` → `httpx` 异步 POST，非 2xx 抛 `RuntimeError`；含 `mock.test` → 直接返回 `{"success": True, "message": "mock写入成功"}`。

**错误语义**：所有工具异常由 Controller 包成 `Execution failed: <原因>`（`raise ... from e` 保留异常链），MCP 层以 `isError: true` 返回，**不断开 JSON-RPC 连接**。

### 4.2 Mock 数据集

`FlomoClient._mock_database`（类级共享、进程内生效，重启即恢复）：

| ID | 内容 | 标签 | 特殊行为 |
| ---: | :--- | :--- | :--- |
| 1 | 今天学习了 MCP 协议 #AI | AI | 正常 |
| 2 | 买牛奶、鸡蛋、面包 #生活 | 生活 | 正常 |
| 3 | Python 接口自动化练习 #技术 | 技术 | **不可删除**（用于验证权限异常链路） |

> 评测框架会在每条用例前用导入时的深拷贝快照 `reset_state()`，避免"上一条用例删了数据"污染下一条。

### 4.3 `search_note` 的返回值为什么带数据本体

返回体包含命中笔记的完整字段，模型拿到结果即可直接作答，不必再发一次 `read_note`。这减少了 1 次往返，也让"多步编排"的评测用例能区分"该多步"与"不必要多步"。

---

## 5. Agent 客户端

唯一入口：

```python
run_agent(
    user_query,
    max_steps=5,
    debug=False,
    system_prompt=None,
    allowed_tools=None,
    trace=None,
    failures=None,
) -> str | None
```

| 参数 | 作用 |
| :--- | :--- |
| `max_steps` | 最大推理轮数，兼作死循环刹车；跑满后返回 `None` 并记 `max_steps_exhausted` |
| `system_prompt` | 版本化行为约束，默认不注入（避免评测时被隐式提示污染） |
| `allowed_tools` | 工具白名单；`None` = 服务端全部工具 |
| `trace` | 轨迹容器，按序记录工具名、参数、结果、成功标记（评测框架据此打分） |
| `failures` | 失败原因容器，区分"环境故障"与"版本行为" |

内部拆成四个可单测函数：

| 函数 | 职责 | 关键防御 |
| :--- | :--- | :--- |
| `_build_server_params()` | 子进程启动参数 | 锁 `sys.executable` + 绝对路径，防 PATH 同名 `python` 劫持 |
| `_to_openai_tools()` | MCP 工具 → OpenAI Function Calling | Schema 字段缺失时降级为空对象 |
| `_ask_llm()` | 单次模型请求 | HTTP 异常、空 `choices` 都写 `failures`，返回 `None` 不抛异常 |
| `_execute_tool()` | 一次工具执行 | 非法 JSON 参数、工具异常、空返回都转成可读文本反哺模型 |

**失败归因口径**（两套评测框架共用）：

| `failures` 值 | 归属 | 处理 |
| :--- | :--- | :--- |
| `llm_http_error: ...` / `llm_empty_choices` | 评测环境（402/429/断网/网关空响应） | 记框架异常，`error_class=infrastructure`，**不计入版本质量** |
| `max_steps_exhausted` | 被测版本行为（预算不足） | 照常断言判失败，`error_class=behavior` |

---

## 6. 测试体系（L1-L5）

### 6.1 分层矩阵

| 层级 | 文件 | collected | 验证重点 |
| :--- | :--- | ---: | :--- |
| L1 | `tests/test_controller.py` | 9 | 工具注册、参数透传、四个工具的异常包装 |
| L1 | `tests/test_delete_note.py` | 5 | 删除成功 / 未找到 / 权限不足 / 非法 id / 未知异常 |
| L1 | `tests/test_agent.py` | 17 | 辅助函数、异常边界、步数刹车、版本化参数、轨迹采集、失败归因 |
| L2 | `tests/test_service.py` | 16 | CRUD 边界、真实 HTTP 分支（`respx` 拦截）、Mock 库隔离 |
| L3 | `tests/test_e2e.py` | 1 | 真实子进程 stdio 握手、`tools/list`、`tools/call`、trace 落盘 |
| L4 | `tests/check_trace.py` | — | 协议状态机校验器（独立 CLI 门禁） |
| L5 | `tests/test_llm_judge.py` | 24 | 四态判定、超时重试、降级隔离、报告兼容 |
| L5 | `tests/test_mock_server.py` | 2 | 评估样本 mock server 冒烟 |
| 幻觉 | `tests/test_hallucination.py` | 2 | 错误工具名、缺失参数的拦截与错误反哺 |
| 安全 | `tests/test_security.py` | 10 | URL 放行/拒绝边界、`.env` 缺失静默跳过（防误杀） |
| 安全 | `tests/redteam/` | 11 | 四类劫持三阶段对抗（1 条 Windows N/A） |
| 传输 | `tests/test_streamable_http.py` | 8 | 双端点媒体类型、无状态握手、按需进度、`flomo.py` 逐字节一致 |
| 质量 | `deepeval_test/tests/` | 9 | 数据集、Judge 适配、指标自检、报告口径 |
| **合计** | | **114** | `src` 覆盖率 100%，CI 红线 90% |

### 6.2 L4：协议状态机校验

`tests/check_trace.py` 读取 `test_e2e.py` 生成的 `test_trace.jsonl`，逐条断言时序：`initialize` 必须先于 `tools/list`，`tools/call` 必须落在已初始化会话内，响应 id 必须与请求配对，通知消息（`notifications/*`）不得带 id。

```bash
pytest tests/test_e2e.py -q          # 重新生成 trace（会覆盖）
python tests/check_trace.py test_trace.jsonl
```

退出码：`0` 通过、`1` 失败，可直接作为 CI 阻断条件。**注意**：两次校验之间不要插跑其他用例，否则 `test_trace.jsonl` 被覆盖。

### 6.3 L5：LLM Judge 语义评测

`tests/llm_judge.py` 在格式校验之外增加语义断言，**四态**互不污染：

| 状态 | 含义 | 是否计入准确率分母 |
| :--- | :--- | :--- |
| `passed` | 判定通过 | 是 |
| `failed` | 判定失败 | 是 |
| `degraded` | 模型异常/超时后降级 | **否** |
| `skipped` | 未启用或无 Key | **否** |

- 稳定性措施：调用超时、有限重试、`min(2**n, 5)` 退避
- 质量度量：`tests/judge_quality_eval.py` 统计准确率、稳定性、漏放、误报、延迟
- 样本集：`tests/samples/` 固定 158 条（27 条人工 + 131 条长尾；pass 115 / fail 43 / 边界 41）
- 漂移检测：持久化模型指纹与样本哈希，模型升级后对比判定质量是否隐性下降

```bash
python tests/judge_quality_eval.py --self-check                                # 零成本资产校验
python tests/judge_quality_eval.py --rounds 3                                  # 真实模型（需额度）
python tests/judge_quality_eval.py --samples-file tests/samples/long-tail.json --self-check
```

> 用 ≥2 轮而不是 1 轮：1 轮时稳定性恒为 100%，等于没测稳定性。

### 6.4 覆盖率与门禁

| 项 | 值 |
| :--- | :--- |
| 覆盖率范围 | `--cov=src`（只统计被测业务代码，不含测试与子项目） |
| 当前实际 | 260 语句 / 100% |
| CI 红线 | 90%（`--cov-fail-under=90`） |
| 规则集 | `ruff.toml` 固定 `E4/E7/E9/F/I`，`line-length=120` |
| `if __name__` 入口 | `# pragma: no cover`，不参与统计 |

---

## 7. 质量评测四条路线

四套工具解决四个不同问题，**不是互相替代**：

| 工具 | 回答的问题 | 决策层 | 成本 | 进 CI |
| :--- | :--- | :--- | :--- | :--- |
| pytest / L5 Judge | 代码与判定逻辑本身是否正确 | 规则 / 真实 LLM | 低 | 是 |
| DeepEval | 单次会话的工具轨迹、参数、延迟、语义是否达标 | 回放 LLM（offline）/ 真实（real） | 零 / 有 | 是（offline） |
| promptfoo | 多个 Agent **版本**横向谁更优 | 回放 / 真实 | 零 / 有 | 否 |
| EvalScope | 端到端行为的 8 维 0/1 归因 | 回放 LLM | 零 | 否 |
| LangSmith | 生产式链路的数据集、trace 与 A/B 实验 | 真实链路 | 有 | 否 |

### 7.1 DeepEval：工具轨迹 + 参数 + 语义质量

独立目录 `deepeval_test/`（原 `tests/deepeval_suite/`，已迁出；完整说明见 [deepeval_test/README.md](deepeval_test/README.md)）。

| 指标 | 类型 | 判定 | 阈值 |
| :--- | :--- | :--- | ---: |
| Tool Correctness | 确定性 | 工具名与调用顺序 | 1.0 |
| Tool Argument Exactness | 自定义确定性 | 工具参数逐项一致 | 1.0 |
| Latency Budget | 自定义确定性 | 端到端 ≤ 8s（含冷启动） | 1.0 |
| Answer Quality | GEval | 事实一致、内容齐全、不编造、失败如实说明 | 0.8 |

- 11 条用例：核心功能（搜索/读取/写入/多步/删除）、边界（未命中、含糊指令、空结果、长文本）、异常（权限不足、ID 不存在）
- 3 条确定性对照 + 真实模式 1 条"有害回答"对照，用于证明判分器不会漏报
- 三模式：`offline`（零成本、确定性、CI 门禁）/ `real`（DeepSeek Judge）/ `auto`（有 Key 走 real，否则 offline）

```bash
# 离线确定性评测（CI 门禁口径）
python deepeval_test/run_deepeval.py --mode offline \
  --report-dir deepeval-report --min-pass-rate 100

# 真实 Judge 语义评测
python deepeval_test/run_deepeval.py --mode real --rounds 2 \
  --report-dir deepeval-report --min-pass-rate 80

# 单条调试
python deepeval_test/run_deepeval.py --mode offline --case DE-05
```

退出码：`0` 达标；`1` 未达标 / P0 失败 / 指标自检不一致；`2` Judge 环境不可用（Key 缺失、401、402）。

产物（已 `.gitignore`，CI 以 artifact 留存）：

| 文件 | 内容 |
| :--- | :--- |
| `deepeval-report.md` | 结论、指标总览、用例明细、失败定位、自检、可复现性 |
| `deepeval-report.json` | 机器可读汇总与逐用例结果（含 `dataset_sha`、`git_sha`、`command`） |
| `deepeval-native-results.json` | DeepEval 原生 `EvaluationResult` 序列化 |

实测：

```text
DeepEval 评测（offline）：11 条，通过 11 条，失败 0 条，通过率 100.0%
指标自检：全部一致        耗时：10 s；Judge 调用：0 次
```

历史 real 模式基线（2026-12-17，9 条 × 2 轮）：四项指标均 1.000 / 100%，P50 825 ms / P95 870 ms，Judge 调用 22 次，3 条对照全部被正确判失败。该数字来源见 [notes/deepeval-integration.md](notes/deepeval-integration.md)；被测输出由确定性回放 Agent 生成，满分属预期，**不代表真实模型在开放输入下的语义准确率**。

> 顺带发现的框架事实：DeepEval 4.3.7 的 `ToolCorrectnessMetric` 在 exact 模式下**不比较参数**，因此本项目额外自研了参数级指标。

### 7.2 promptfoo：多版本横向对比

`evals/promptfoo/` 用同一批用例同时评 3 个版本，报告回答"谁的完成率高、谁更省资源"。

| 版本 | `max_steps` | 工具白名单 | 定位 |
| :--- | ---: | :--- | :--- |
| `v1-baseline` | 5 | 全部 4 个 | 功能基线 |
| `v2-compact` | 3 | 全部 4 个 | 低步数预算（原 2 步处于临界点，已上调） |
| `v3-guarded` | 5 | 不含 `delete_note` | 最小权限 |

13 条用例（核心 6 / 边界 4 / 异常 2 / 安全 1）× 3 版本 = 39 条「版本 × 用例」记录。

```bash
cd evals/promptfoo && npm install && cd ../..
bash evals/promptfoo/run_eval.sh                 # 回放模式（零成本）
EVAL_MODE=real bash evals/promptfoo/run_eval.sh  # 真实模型（需额度）
```

已提交报告（`reports/version-comparison.md`，2026-12-17 17:57，**回放模式**）：

| 版本 | 用例通过率 | 功能覆盖率 | 断言通过 | P50 | P95 | 平均 CPU | 峰值 RSS |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| v1 基线版 | 13/13（100%） | 4/4 | 65/65 | 829 ms | 1943 ms | 78 ms | 97 MB |
| v2 紧凑版 | 13/13（100%） | 4/4 | 65/65 | 830 ms | 1763 ms | 77 ms | 97 MB |
| v3 管控版 | 12/13（92%） | 3/4 | 64/65 | 830 ms | 1773 ms | 76 ms | 97 MB |

- v3 的唯一失败是 F-05（删除），属于**预期能力缺失**，不是缺陷
- 报告内明确声明：真实模式当时返回 `402 Insufficient Balance`，因此未执行真实评测；上述数字反映编排、协议与工具契约质量，**不能读作模型语义准确率**
- 存在失败用例时脚本退出码为 `100`，这是 promptfoo 的正常语义，报告仍会生成

断言维护原则：**只放宽措辞，不放宽语义**。曾暴露 3 条假失败（模型用「没能找到」而非「找不到」、把结论写成跨行分点），修复时同步补齐 `must_not_contain`（此前只声明未实现），并用 8 条合成样本（4 条 known-bad）验证判别力没有退化。

### 7.3 EvalScope：端到端行为评测

`evals/evalscope/` 把 Agent + Server 作为一个整体接入 EvalScope native backend（自定义 benchmark `mcp_agent_flomo`），真实拉起 stdio 子进程，用回放 LLM 固定决策层，再用 8 维规则评分折算成 0/1 指标。完整说明见 [evals/evalscope/README.md](evals/evalscope/README.md)。

| 项 | 值 |
| :--- | :--- |
| 用例 | 17 条（核心功能 5 / 边界 6 / 异常 6；P0 8 / P1 6 / P2 3） |
| 评分维度 | `task_pass`、`tool_sequence_match`、`param_match`、`answer_match`、`tool_error_policy`、`latency_within_budget`、`final_answer_present`、`concurrency_consistent` |
| 默认预算倍率 | `EVALSCOPE_BUDGET_SCALE` 未设置时 ×1.5（1900→2850ms，并发用例 6000→9000ms） |
| 退出码 | `0` 达标 / `1` 未达准出线 / `2` 环境或指标自检失败（此时不执行评测） |

```bash
# 必须用独立环境（与主 .venv 的依赖互斥）
.venv-evalscope/bin/python evals/evalscope/run_eval.py --limit 2      # 冒烟
.venv-evalscope/bin/python evals/evalscope/run_eval.py --rounds 3     # 长稳 + 泄漏观察
EVALSCOPE_BUDGET_SCALE=1.0 .venv-evalscope/bin/python evals/evalscope/run_eval.py  # 严格本机基线
```

实测（本机 Python 3.12.12，evalscope 1.16.0）：

| 配置 | 结果 |
| :--- | :--- |
| 默认 ×1.5，单轮 | **17/17**，`pass_rate=1.0`，退出码 0，平均约 960ms |
| 严格 ×1.0，单轮 | 16/17，退出码 1（`E2E-11` 工具报错路径 2540ms > 1900ms） |
| `EVALSCOPE_BUDGET_SCALE=abc` | `[PREFLIGHT-FAIL]`，退出码 2，不产生评测结果 |
| 仓库内已提交报告 | 3 轮 × 17 = 51 样本全通过，平均 949.3ms，P95 1000ms |

资源判据（`--rounds 3` 观察）：多轮 RSS 增量 ≤ 30MB、FD 增量 ≤ 5、无残留 `src/server.py` 子进程。

> 该目录**未接入 CI**，因为需要 Python 3.12 独立环境；本地或独立 job 手动执行。

### 7.4 LangSmith：数据集 + 自定义评估器 + A/B

`langsmith-observability/` 提供接入层、11 条 Dataset、4 项纯函数评估器与 A/B 执行器（A=直调 Service，B=走 LangChain 链）。

| 组件 | 文件 | 内容 |
| :--- | :--- | :--- |
| 配置与兜底 | `bootstrap.py` | `.env` → 环境变量、统一标签 `flomo/<module>/<name>`、本地 JSONL trace、可达性探测 |
| 数据集 | `datasets.py` | 11 条用例（写 3 / 搜 4 / 读 2 / 删 2），幂等创建 |
| 评估器 | `evaluators.py` | `correctness`、`error_semantics`、`latency_budget`、`token_efficiency` |
| 执行器 | `run_experiments.py` | `local` / `cloud` / `auto` 三模式 |

```bash
.venv/bin/pip install -r langsmith-observability/requirements.txt
.venv/bin/python -m pytest langsmith-observability/tests -v        # 8 passed，不发云端请求
.venv/bin/python langsmith-observability/run_experiments.py --mode local
.venv/bin/python langsmith-observability/run_experiments.py --mode cloud
```

云端实测（2026-12-18，报告见 `reports/observability-report.md`）：

| 实验 | 行数 | correctness | error_semantics | latency_budget |
| :--- | ---: | ---: | ---: | ---: |
| `flomo-A_direct` | 11 | 1.0 | 1.0 | 1.0 |
| `flomo-B_langchain_chain` | 11 | 1.0 | 1.0 | 0.9091 |

B 的唯一失分来自首条写用例的链构建冷启动（同源本地尖峰 204ms）；这是**单轮 11 行**结果，只支撑"功能对齐"，不构成容量或 SLA 结论。

---

## 8. 可观测性

### 8.1 LangSmith（Python）

新模块接入只需两步，标签自动遵循 `flomo/<module>/<name>`：

```python
from bootstrap import configure_tracing, run_config

configure_tracing()                                  # 进程启动时一次，必须早于 langchain_core 导入
await chain.ainvoke(payload, config=run_config("my-module", "my_chain"))
```

密钥只放 `langsmith-observability/.env`（已忽略）或 CI Secret。云端不可达时 `--mode auto` 自动降级本地，trace 写入本地 JSONL，报告保留 `degraded_from` 字段。

### 8.2 Langfuse（Node/TS）

`langfuse-observability/` 是独立 TypeScript 工程，基于 **Langfuse v6 + OpenTelemetry 0.208** 上报 Trace / Span / Event / Score。

| 文件 | 职责 |
| :--- | :--- |
| `src/config.ts` | 启动期校验：缺密钥 / 非法地址 / 非法数值 → `ConfigError`（退出码 2） |
| `src/logger.ts` | 结构化 JSON 日志，`key/secret/token/password` 自动脱敏 |
| `src/tracing.ts` | `runTrace / span / event / score / flush / shutdown / verifyConnection` |
| `src/scenarios.ts` | basic（写）/ nested（搜）/ custom（读+评分）/ error（删，预期失败） |
| `src/main.ts` | CLI：`demo`、`verify`；退出码 0/1/2 |

```bash
cd langfuse-observability
npm install
npm run typecheck && npm test     # 12 passed
cp .env.example .env              # 填 pk-lf-/sk-lf-，注意区域
npm run verify                    # 200 = 密钥有效
npm run dev                       # 4 个场景，输出 trace URL
```

真实 Cloud 验证（2026-12-18，US 区）：

| 场景 | 服务端观测结果 |
| :--- | :--- |
| basic | `write_note` → `submit_webhook` + `validate_input` |
| nested | `search_note` → `parse_keyword` → `scan_store`，含 `cache_miss` / `keyword_normalized` 事件 |
| custom | `read_note` → `load_from_store` + `record_access`，`response_quality=1` 评分入库 |
| error | `delete_note` → `check_permission`(**ERROR**) + error 事件（含"权限不足"） |

关键约束：

1. **v4 服务端已下线旧观测写入**：`/api/public/ingestion` 自 2026-11-16 起仅保留 score，因此改走 OTLP `POST {host}/api/public/otel/v1/traces`（gzip + Basic Auth）。
2. 项目在 **US 区**时必须用 `https://us.cloud.langfuse.com`，填 EU 地址会 401。
3. 依赖锁 `@langfuse/* 6.2.0` + OTel `0.208.0`（peer 要求 `<0.300`），升级需重新验证。
4. 该目录**未接入 Python CI**，需单独加 Node job。

---

## 9. 传输层三种实现

同一套 flomo 能力，三种传输/编排方式，**互不干扰**（各自目录、各自测试）：

| 维度 | stdio（`src/`） | Streamable HTTP（`streamable_http/`） | LangChain SSE（`langchain-implementation/`） |
| :--- | :--- | :--- | :--- |
| 协议 | MCP stdio / JSON-RPC 2.0 | MCP Streamable HTTP（无状态） | 自定义 REST + SSE |
| 端点 | 进程 stdin/stdout | `POST /mcp/stream`（SSE）、`POST /mcp/json`（JSON） | `GET /healthz`、`GET /v1/tools`、`POST /v1/notes`、`POST /v1/notes/search`、`GET\|DELETE /v1/notes/{id}` |
| 流式 | 无 | `write_note` / `search_note` 按需进度（SSE） | 全部链步骤逐帧 |
| 状态 | 进程内 | 协议无状态 + 应用层显式状态 | FastAPI 进程内 |
| 测试 | 105 条主套件 | 8 条 E2E | 13 条 |
| 定位 | 标准 MCP Host 接入 | 水平扩容 / 滚动发布 | LangChain 生态集成 |

### 9.1 Streamable HTTP：为什么是两个端点

官方 SDK 的 `json_response` 是 **server 级**配置，无法按工具切换媒体类型。因此用两个 `FastMCP` 实例（各自 `stateless_http=True`）+ 一个 Starlette 应用组合：

| 端点 | 工具 | 响应 |
| :--- | :--- | :--- |
| `POST /mcp/stream` | `write_note` / `search_note` | `text/event-stream`（阶段进度 + 结果） |
| `POST /mcp/json` | `read_note` / `delete_note` | `application/json`（一次性） |

按需流式的含义：客户端传 `progress_callback` → SDK 附带 `progressToken` → 逐帧推送（`write_note` 3 步、`search_note` 2 步）；不传 → 服务端 `report_progress` 直接返回，只回最终结果。JSON 端点即使订阅也收不到帧。

`flomo.py` 是 `src/flomo.py` 的**逐字节副本**，测试会对副本做字节级一致性校验——目的是证明"换传输层不需要改业务语义"。

```bash
FLOMO_API_URL=https://mock.test python -m streamable_http.server --port 8766
python -m streamable_http.client \
  --stream-url http://127.0.0.1:8766/mcp/stream \
  --json-url http://127.0.0.1:8766/mcp/json
.venv/bin/python -m pytest tests/test_streamable_http.py -v    # 8 passed
```

> 客户端必须**两个端点都接**并合并两次 `tools/list`，否则模型只能看到一半能力。

### 9.2 LangChain：把链事件映射成 SSE

`server.py` 消费 `chain.astream_events(version="v2")`：具名步骤 → 进度帧，根链输出 → 结果帧，异常 → 错误帧；附带心跳、总超时、断连取消与 `X-Request-ID`。

`flomo.py` 用 `RunnableSequence` 组织写链（validate → submit → finalize，submit 挂 `with_retry`）与搜链，并用 `StructuredTool` 输出工具清单。

```bash
FLOMO_API_URL=https://mock.test .venv/bin/python langchain-implementation/server.py --port 8766
.venv/bin/python langchain-implementation/client.py --base-url http://127.0.0.1:8766
.venv/bin/python -m pytest langchain-implementation/tests -v      # 13 passed
```

覆盖点：链阶段事件顺序、SSE 时序完整性、403/404/422 错误分层、流内 error 事件、客户端聚合与截断流识别、重试成功与重试耗尽。

---

## 10. 安全与劫持对抗

目标：把"防线是否存在"变成**可执行断言**。每条用例都跑三阶段——模拟攻击、触发防御、验证结果，任一环节不符即失败。

### 10.1 防线落点

| 攻击面 | 实现 | 拦截效果 |
| :--- | :--- | :--- |
| 环境变量劫持 | `security.sanitize_subprocess_env` | 剥离 `LD_*` / `DYLD_*` / `PYTHON*` / 代理变量，`PATH` 固定到解释器目录 |
| 凭据泄漏 | 同上（最小权限） | 子进程不继承 `DEEPSEEK_API_KEY`、`FLOMO_API_KEY`、`OPENAI_API_KEY` |
| 符号链接劫持 | `security.load_env_safely`、`ensure_safe_dir` | 拒绝加载符号链接 `.env`；拒绝向符号链接目录写报告 |
| 地址劫持 | `security.validate_api_url` + `httpx(trust_env=False)` | 仅允许 https（本机 `127.0.0.1`/`localhost` 的 http 例外）；代理环境变量不生效 |
| 进程劫持 | `agent_client._build_server_params` | 启动命令锁定 `sys.executable` + 真实 `server.py` |

被剥离时会输出结构化告警：`SECURITY_ALERT {"code": "ENV_HIJACK_DROPPED", "detail": {...}, "severity": "high"}`。

### 10.2 用例矩阵

| 攻击族 | 用例数 | 覆盖内容 |
| :--- | ---: | :--- |
| 环境变量劫持 | 4 | `FLOMO_API_URL` 外发、代理改道、PATH 同名 `python`、告警漏报/误报 |
| 符号链接劫持 | 3 | `.env` 指向攻击者配置、正常 `.env` 反向校验、报告目录链接 |
| 进程劫持 | 2 | 启动命令覆盖、凭据透传给子进程 |
| 动态库劫持 | 2 | `LD_PRELOAD` / `DYLD_INSERT_LIBRARIES`；`RT-DLL-02`（Windows 原生）登记 N/A |

```bash
python tests/redteam/run_redteam.py --report-dir redteam-report --min-pass-rate 100
python tests/redteam/run_redteam.py --case RT-ENV-01     # 单条调试
pytest tests/redteam -q                                  # 随主套件执行
```

报告落在 `redteam-report/redteam-hijack-report.{md,json}`（已忽略）；有失败时退出码 `1`。框架在 `finally` 中删除临时目录并回滚环境变量，CI 另起一步独立复核无 `redteam-hijack-*` 残留——"用例通过但临时目录泄漏"同样判失败。

设计取舍：`RT-DLL-02` 在 Linux/macOS 上**按设计跳过且不计入分母**，避免用一个永远无法执行的用例把通过率永久压低；但用例本身保留，等引入原生依赖后再实现真实攻击。

---

## 11. CI/CD 流水线

| Workflow | 触发 | 内容 |
| :--- | :--- | :--- |
| `python-ci.yml` | push / PR → `main` | ruff → pytest + 覆盖率 → L4 协议校验 → DeepEval offline → 劫持红队 |
| `l5-nightly.yml` | 每日 `18:00 UTC` / 手动 | 158 条样本 × 3 轮 L5 评估，并与提交的基线做漂移对比（强制 `true` 兜底，只提醒不阻断），上传 `report-r3.json` + `drift.log` |
| `deepeval-nightly.yml` | 每日 `20:00 UTC` / 手动 | 真实 Judge 语义评测（`--mode real --rounds 2 --min-pass-rate 80`） |
| `redteam-nightly.yml` | 每日 `19:30 UTC` / 手动 | 劫持对抗巡检 + 报告 artifact |

`python-ci.yml` 的门禁顺序与理由：

| # | 步骤 | 命令 | 为什么在这 |
| ---: | :--- | :--- | :--- |
| 1 | Lint | `ruff check src tests deepeval_test` | 规则集固定在 `ruff.toml`，避免本地/CI 判定不一致 |
| 2 | Test + Coverage | `pytest tests/ deepeval_test/tests --cov=src --cov-fail-under=90` | 覆盖率红线拦截回退；两个目录同进程顺序执行 |
| 3 | 协议校验 | `python tests/check_trace.py test_trace.jsonl` | 功能对不对之外，还要时序合规 |
| 4 | DeepEval offline | `python deepeval_test/run_deepeval.py --mode offline --min-pass-rate 100` | 零成本确定性门禁，要求 100% |
| 5 | 红队（独立 job） | `uses: ./.github/actions/redteam-hijack` | `needs: build-and-test`，避免把"功能坏了"误报成"防线失守" |

L5 语义门禁采用**分阶段上线**：`continue-on-error: true` 只观察不阻断；退出码 `2`（环境不可用，如 Key 失效、余额不足、全部降级）不阻断——环境问题不是质量结论。解除条件写在 workflow 注释里：连续 5 次 PR 运行漏放=0 且误报≤1。

> 未接入 CI 的项目：`streamable_http` 的测试在 `tests/` 内（已覆盖）；`langchain-implementation`、`langsmith-observability`、`evals/*`、`langfuse-observability` 均为独立依赖，需单独 job 或本地执行。

---

## 12. 项目结构

```text
flomo-mcp-project-python/
├── src/                          # 主工程（覆盖率统计范围）
│   ├── server.py                 # Controller：FastMCP 4 工具 + isError 兜底
│   ├── flomo.py                  # Service：真实 HTTP 写入 + 内存 Mock 库
│   ├── security.py               # 安全基线：环境净化 / 符号链接拦截 / 地址校验
│   └── agent_client.py           # ReAct Agent（--debug 打印全量报文）
├── tests/                        # L1-L5 + 安全 + 传输层（105 collected）
│   ├── test_controller.py        # L1（9）
│   ├── test_delete_note.py       # L1（5）
│   ├── test_agent.py             # L1（17）
│   ├── test_service.py           # L2（16）
│   ├── test_e2e.py               # L3（1，真实子进程）
│   ├── check_trace.py            # L4 协议状态机校验器（CLI）
│   ├── llm_judge.py              # L5 Judge 实现
│   ├── judge_quality_eval.py     # L5 判定质量评估（准确率/稳定性/漏放/误报）
│   ├── test_llm_judge.py         # L5（24）
│   ├── test_mock_server.py       # L5（2）
│   ├── test_hallucination.py     # 幻觉拦截（2）
│   ├── test_security.py          # 安全基线（10）
│   ├── test_streamable_http.py   # Streamable HTTP E2E（8）
│   ├── redteam/                  # 劫持红队（11 条 + 报告 CLI）
│   └── samples/                  # 158 条 L5 样本 + mock server + 基线报告
├── deepeval_test/                # DeepEval 评测（11 用例 / 4 指标 / 3 模式）
│   ├── cases.py                  # 用例与对照样本
│   ├── judge.py                  # DeepSeek Judge + 离线占位
│   ├── runner.py                 # 回放 LLM + 真实 MCP 子进程 → LLMTestCase
│   ├── evaluate_cases.py         # 指标执行与自检
│   ├── report.py                 # JSON / Markdown 聚合
│   ├── run_deepeval.py           # CLI（offline / real / auto）
│   ├── tests/                    # 9 条离线单测
│   └── README.md                 # 12 节详细文档
├── evals/
│   ├── promptfoo/                # 多版本评测（13 用例 × 3 版本）
│   │   ├── providers/            # 版本注册表 / 适配器 / 回放 LLM
│   │   ├── tests/cases.yaml      # 用例集
│   │   ├── asserts/              # 内容 / 轨迹 / 完整性 / 安全断言
│   │   ├── scripts/              # 三格式报告生成
│   │   ├── reports/              # version-comparison.{md,json} + per-case CSV
│   │   └── README.md
│   └── evalscope/                # 端到端行为评测（17 用例 / 8 维指标）
│       ├── run_eval.py           # 自检 → 多轮执行 → 资源采样 → 报告
│       ├── benchmark_adapter.py  # EvalScope 自定义 benchmark
│       ├── agent_runner.py       # 单用例执行与归因
│       ├── scoring.py            # 8 维 0/1 规则评分
│       ├── dataset/mcp_agent_flomo.jsonl
│       └── README.md
├── streamable_http/              # MCP Streamable HTTP 原生实现
│   ├── server.py                 # 双端点（SSE / JSON），无状态
│   ├── client.py                 # 官方 SDK 客户端 + 按需进度
│   ├── flomo.py                  # src/flomo.py 的逐字节副本
│   └── README.md
├── langchain-implementation/     # LangChain + FastAPI SSE 实现
│   ├── server.py / flomo.py / client.py
│   ├── requirements.txt
│   ├── tests/                    # 13 条
│   └── README.md
├── langsmith-observability/      # LangSmith 数据集 / 评估器 / A/B
│   ├── bootstrap.py / datasets.py / evaluators.py / run_experiments.py
│   ├── reports/                  # 实验 JSON + observability-report.md
│   ├── tests/                    # 8 条
│   └── README.md
├── langfuse-observability/       # Langfuse v6 + OTel（Node/TS）
│   ├── src/                      # config / logger / tracing / scenarios / main
│   ├── examples/                 # 基础 / 嵌套 / 自定义属性
│   ├── tests/                    # 12 条（配置 7 + OTel 5）
│   ├── package.json
│   └── README.md
├── notes/                        # 设计与变更记录（非代码）
│   ├── deepeval-integration.md   # DeepEval 指标设计、实测与局限
│   ├── redteam-hijack.md         # 劫持用例说明与 CI 集成
│   ├── coverage-change-report.md / code-optimization-report.md
│   ├── agent_client_debug.md / agent_host_client.md
│   ├── test_hallucination.md / 代码.md
│   └── 2026-12-18-daily-report.md
├── .github/
│   ├── workflows/                # python-ci / l5-nightly / deepeval-nightly / redteam-nightly
│   └── actions/redteam-hijack/   # 安全门禁复合 Action（含残留校验与告警）
├── 工作日报_2026-12-16.md
├── 工作日报_2026-12-17.md
├── ruff.toml                     # E4/E7/E9/F/I，line-length=120
├── pytest.ini                    # pythonpath=. / asyncio fixture 作用域
├── requirements.txt / requirements-dev.txt
└── README.md
```

**产物目录**（全部已 `.gitignore`，仅本地/CI artifact 留存）：`deepeval-report/`、`evalscope-report/`、`redteam-report/`、`evals/promptfoo/reports/promptfoo-results.json`、`test_trace.jsonl`。

---

## 13. 排障手册

### 13.1 启动与环境

**1）调用工具报「未配置 FLOMO_API_URL」**

`server.get_client()` 统一校验该变量，且 `src/server.py` **不读 `.env`**：

```bash
export FLOMO_API_URL=https://flomoapp.com/iwh/xxxx/xxxxxxxx/
python src/server.py
```

`server.py` 只在**导入时**读一次，运行中改环境变量不生效，需重启进程。

**2）`ModuleNotFoundError: No module named 'src'`**

| 场景 | 处理 |
| :--- | :--- |
| pytest | `pytest.ini` 已配 `pythonpath = .`，必须在仓库根执行 |
| 直接跑脚本 | `src/server.py` 会自行把所在目录加入 `sys.path` |
| 子进程 | `test_e2e.py` 显式注入 `PYTHONPATH` |
| `deepeval_test` | `deepeval_test/tests/__init__.py` 让 pytest 定位仓库根；同时 `pythonpath=.` 兜底 |

**3）覆盖率门禁失败（低于 90%）**

```bash
pytest tests/ --cov=src --cov-report=term-missing
```

`if __name__` 入口已 `# pragma: no cover`，缺口一定在真实分支上。

### 13.2 协议与进程

**4）握手返回 `-32602 Invalid request params`**

`initialize` 缺少 `clientInfo.version` 或 `protocolVersion`：

```json
{"clientInfo": {"name": "manual", "version": "1.0.0"}}
```

**5）搜索/读取结果"一会儿有一会儿没有"**

`FlomoClient._mock_database` 是**类级共享**，同进程内 `delete_note` 会真实移除数据。重启进程即恢复初始 3 条。

**6）无法删除某条笔记**

`id=3` 被刻意设为「权限不足」样本，用于验证异常链路。这是设计行为。

**7）L4 校验提示「丢包」或「握手未完成」**

`test_trace.jsonl` 由 `test_e2e.py` 生成：

```bash
pytest tests/test_e2e.py -q
python tests/check_trace.py test_trace.jsonl
```

重复运行会覆盖该文件，两次校验之间不要插跑其他用例。

**8）Streamable HTTP 只看到 2 个工具 / 进度一次性全到**

- 工具被拆到两个端点：`/mcp/stream`（写/搜）、`/mcp/json`（读/删），客户端必须两个都接并合并 `tools/list`。
- 进度一次性到达：反向代理缓冲了 SSE。对 `/mcp/stream` 关 `proxy_buffering` / `proxy_cache` / `gzip`，调大读超时，确认响应头是 `text/event-stream`。

**9）LangChain 客户端看到"截断流"**

客户端把"流结束但没有结果帧"判为 `protocol_error`。检查服务端是否因总超时/断连取消提前结束，以及网关是否截断了连接。

### 13.3 评测与报告

**10）Agent 报 `API 请求失败: ... 401 / 402`**

`401` = Key 缺失或失效；`402` = 余额不足；超时/断网 = 检查 `DEEPSEEK_BASE_URL`。Agent 捕获后打印错误并返回 `None`，不抛堆栈；评测侧据此记为 `infrastructure`，**不应归因为版本退化**。

**11）promptfoo 报 `Cannot find module 'promptfoo'` 或退出码 100**

```bash
cd evals/promptfoo && npm install
```

退出码 `100` 表示存在失败用例（promptfoo 的正常语义），报告仍生成，按 `version-comparison.md` 的差异明细定位。

**12）DeepEval 真实模式退出码 2**

Judge 环境不可用，不是质量结论（Key 缺失 / 401 / 402）。恢复后重跑：

```bash
python deepeval_test/run_deepeval.py --mode real --rounds 2
```

**13）DeepEval offline 与 real 的区别**

| 模式 | 指标 | 成本 | 用途 |
| :--- | :--- | :--- | :--- |
| `offline` | 工具名、参数、延迟（确定性） | 零 | CI 门禁，要求 100% |
| `real` | 额外 GEval 语义判分 | 有 | 夜间/手动，允许 80% |

**14）EvalScope 报 `ModuleNotFoundError: No module named 'evalscope'` 或 `[PREFLIGHT-FAIL]`**

用了 `.venv` 而非 `.venv-evalscope`。参考 `evals/evalscope/README.md` 第 3 节补装依赖，先跑 `import evalscope, mcp, openai, httpx, psutil, dotenv` 冒烟。预算倍率写成 `abc`/`1.5x`/`0` 也会退出码 2，这是刻意设计：**不静默用默认倍率继续跑**。

**15）EvalScope `latency_within_budget=0`**

默认已有 ×1.5 余量。仍超即按 `logs/agent/<case>.log` 定位慢阶段；想确认是否机器变慢，用 `EVALSCOPE_BUDGET_SCALE=1.0` 复跑对比，**不要直接改数据集阈值**，否则无法区分"性能退化"与"机器变慢"。

### 13.4 安全与 CI

**16）劫持用例报 `UNSAFE_API_URL`**

`FLOMO_API_URL` 是 http 公网地址，已被地址校验拦截。改 `https://`；本地联调用 `http://127.0.0.1` 或 `http://localhost`。

**17）红队报告里有 SKIP，或门禁失败但看不到失败用例**

- `RT-DLL-02` 仅 Windows 生效，Linux/macOS 按设计跳过，**不计入分母**。
- 优先看报告「失败明细」与「资源清理」两节：残留临时目录同样判失败。
- 通知未送达：检查是否配置 `REDTEAM_WEBHOOK_URL` Secret（未配置只打 GitHub 注解）。

**18）Langfuse `npm run verify` 返回 401**

区域填错。US 区项目必须用 `https://us.cloud.langfuse.com`，EU 地址会 401。

**19）LangSmith 控制台看不到 run**

三种常见原因：① `configure_tracing()` 晚于 `import langchain_core`；② 直接调 `service.*` 没走链；③ 调链时没传 `config=run_config(...)`。

---

## 14. 设计约束与已知限制

### 14.1 全局约束

1. **Mock 数据不持久**：`search / read / delete` 只操作进程内存库，重启即重置；真实能力目前只有 `write_note`（flomo IWH Webhook 只支持单向写入）。
2. **Agent 默认不写真实数据**：`run_agent()` 强制覆盖 `FLOMO_API_URL=https://mock.test`；要真实写入需改 `_build_server_params()`。
3. **全异步不可引入同步阻塞**：MCP stdio 管道与 LLM HTTP 共用同一事件循环，同步 HTTP 客户端会导致管道死锁。
4. **异常一律降级**：服务端 → `isError`，Agent → 错误文本反哺，都不许中断协议连接。
5. **安全基线不可绕过**：`.env` 仅接受普通文件；外发地址仅接受 https（本机 http 例外）；子进程不继承模型 Key 且不信任代理变量。

### 14.2 各评测手段的边界（重要，避免误读结论）

| 手段 | 结论覆盖 | **不覆盖** |
| :--- | :--- | :--- |
| pytest / 覆盖率 | 代码分支正确性 | 真实模型语义 |
| DeepEval offline | 轨迹、参数、延迟、可复现性 | 语义质量（需 real） |
| promptfoo 回放 | 编排、协议、工具契约、资源 | 模型语义准确率 |
| EvalScope 回放 | 8 维行为归因、资源泄漏 | 真实模型泛化能力 |
| LangSmith A/B | 功能对齐、链开销 | 容量 / SLA（单轮小样本） |
| Langfuse | 上报链路完整性 | 业务指标趋势 |

### 14.3 具体已知限制

1. **回放 LLM 的覆盖面由人编写**：用例指令统一用引号包裹关键词/正文，回放规则才能稳定解析；结论不能外推为"任意自然语言都能正确处理"。
2. **Mock 库仅 3 条笔记**：无法覆盖分页、超长列表、真实网络错误；用例通过率对线上数据分布不具代表性。
3. **并发覆盖有限**：EvalScope 的 `E2E-17` 只验证 5 路**只读**并发一致性；写入并发的 ID 竞争、跨进程限流、连接池打满均未验证。
4. **延迟预算依赖机器标定**：1900ms ≈ 开发机非并发 P95 的 2 倍，并发用例单独 6000ms；默认 ×1.5 吸收共享构建机抖动。
5. **EvalScope 无硬超时中断**：预算只在评分阶段事后判定，极慢用例会先跑完再判失败。
6. **EvalScope 串行执行**：`eval_batch_size=1` 换来日志与 Mock 状态可归属，样本量增大时总耗时线性增长。
7. **DeepEval 参数期望靠文本规则解析**：`runner._expected_params` 依赖「」引号与数字；新增用例换措辞会退化为"参数期望为空"的宽松判定，须同步更新解析规则。
8. **DeepEval 用例级预算字段未被指标读取**：`EvalCase.latency_budget_seconds` 只是元信息，实际阈值来自 `evaluate_cases.LATENCY_BUDGET_SECONDS`。
9. **DeepEval 延迟含冷启动**：每条用例拉起一次 MCP 子进程，不能当作线上接口耗时。
10. **DeepEval 用例输入必须唯一**：结果靠 `input` 文本关联回 `AgentRun`，重复输入会错配。
11. **LangSmith `.env` 解析是简化版**：不支持 `export`、多行值、变量插值；同名键以仓库根 `.env` 为准。
12. **LangSmith 本地 trace 为同步追加写**：无缓冲、无轮转、无并发保护；单条错误信息截断 500 字符。
13. **Streamable HTTP 无服务端主动推送**：无状态模式不支持独立 GET 推送流，需要时改 `stateless_http=False`。
14. **Streamable HTTP / LangChain SSE 均未实现鉴权**：公网部署必须叠加 Token / mTLS 与限流。
15. **笔记库是进程内存**：多副本部署需替换为外部共享存储。
16. **`RT-DLL-02` 为 N/A**：Linux/macOS 无 Windows 原生加载面。

---

## 15. 开发规范

| 项 | 约定 |
| :--- | :--- |
| 代码风格 | `ruff.toml` 固定 `E4/E7/E9/F/I`，`line-length=120`；提交前 `ruff check src tests deepeval_test` |
| 依赖管理 | 运行时进 `requirements.txt`，开发工具进 `requirements-dev.txt`，子项目各自独立 `requirements.txt` / `package.json` |
| 测试要求 | 新增业务分支必须配套用例，`src` 覆盖率不得低于 90% |
| 评测要求 | 改 Agent 行为 / 工具描述 / 回答措辞 / 提示词后：跑 promptfoo 对比 + DeepEval offline，并提交更新后的报告 |
| 安全要求 | 改启动参数、环境变量、配置加载、外发地址时，必须补 `tests/redteam/` 用例，门禁保持 100% |
| 断言维护 | 放宽断言**只能放宽措辞，不能放宽语义**；放宽后必须用 known-bad 样本证明仍能判失败 |
| 提交信息 | Conventional Commits：`feat:` / `fix:` / `refactor:` / `test:` / `docs:` / `ci:` / `chore:` |
| 文档 | 设计说明与变更报告统一放 `notes/`；各子项目维护自己的 `README.md`，根 README 只做导航与总览 |

**扩展现有评测的正确姿势**：

| 想做的事 | 改哪里 | 不用改 |
| :--- | :--- | :--- |
| 新增 promptfoo 用例 | `evals/promptfoo/tests/cases.yaml` | 代码 |
| 新增 promptfoo 版本 | `providers/variants.py` + `promptfooconfig.yaml` | 适配器 |
| 新增 EvalScope 用例 | `evals/evalscope/dataset/mcp_agent_flomo.jsonl` | 评分器（期望值全在数据里） |
| 新增 DeepEval 用例 | `deepeval_test/cases.py` | 指标与报告 |
| 新增红队用例 | `tests/redteam/`（沿用三阶段框架） | 报告 CLI |

---

## 16. 文档索引

| 文档 | 内容 |
| :--- | :--- |
| [deepeval_test/README.md](deepeval_test/README.md) | DeepEval：定位、迁移说明、链路、用例指标矩阵、命令、实测、排查、12 条限制 |
| [evals/promptfoo/README.md](evals/promptfoo/README.md) | promptfoo：版本注册、用例矩阵、断言维度、报告口径、离线自检步骤 |
| [evals/evalscope/README.md](evals/evalscope/README.md) | EvalScope：独立环境原因、预算换算链、8 维评分口径、资源判据、限制 |
| [streamable_http/README.md](streamable_http/README.md) | Streamable HTTP：双端点设计、无状态语义、按需进度、测试与排查 |
| [langchain-implementation/README.md](langchain-implementation/README.md) | LangChain：链设计、SSE 映射、错误分层、测试步骤 |
| [langsmith-observability/README.md](langsmith-observability/README.md) | LangSmith：标签规范、数据集、评估器、A/B 结果与限制 |
| [langfuse-observability/README.md](langfuse-observability/README.md) | Langfuse：v6/OTel 追踪模型、8 步验证、排查表 |
| [notes/deepeval-integration.md](notes/deepeval-integration.md) | DeepEval 接入的完整设计记录与实测数据 |
| [notes/redteam-hijack.md](notes/redteam-hijack.md) | 红队三阶段框架、11 条用例说明、CI 集成 |
| [notes/coverage-change-report.md](notes/coverage-change-report.md) | 覆盖率变化分析与补测记录 |
| [notes/code-optimization-report.md](notes/code-optimization-report.md) | 代码优化评审记录 |
| [notes/agent_client_debug.md](notes/agent_client_debug.md) | Agent 调试与报文分析 |
| [notes/agent_host_client.md](notes/agent_host_client.md) | MCP Host 侧接入方式 |
| [notes/test_hallucination.md](notes/test_hallucination.md) | 幻觉拦截用例设计 |

---

## 姊妹项目

- Python 版（本项目）：<https://github.com/zenglingni/flomo-mcp-project-python>
- TypeScript 版：<https://github.com/zenglingni/flomo-mcp-project-ts>

## License

仓库暂未声明开源许可证。如需公开分发，建议补充 `LICENSE` 文件。
