# Flomo-MCP-Python

[![Python MCP QA Pipeline](https://github.com/zenglingni/flomo-mcp-project-python/actions/workflows/python-ci.yml/badge.svg)](https://github.com/zenglingni/flomo-mcp-project-python/actions/workflows/python-ci.yml)
![Python](https://img.shields.io/badge/Python-3.11%2B-blue)
![MCP](https://img.shields.io/badge/MCP-FastMCP-orange)
![Coverage](https://img.shields.io/badge/Coverage-100%25-brightgreen)
![License](https://img.shields.io/badge/License-Not%20specified-lightgrey)

基于 **Model Context Protocol (MCP)** 的 Flomo 笔记服务端，配套一个由 DeepSeek 驱动的 **ReAct Agent 客户端**，以及一套覆盖「业务逻辑 → 网络 → 物理进程 → 通信协议」的 L1-L4 测试与 CI 门禁。

---

## 目录

- [功能特性](#功能特性)
- [架构设计](#架构设计)
- [快速开始](#快速开始)
- [配置项](#配置项)
- [MCP 工具说明](#mcp-工具说明)
- [Agent 客户端](#agent-客户端)
- [测试与质量保障](#测试与质量保障)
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

- 46 个用例，语句 / 分支 / 函数覆盖率均为 100%
- 自研 L4 协议状态机校验器，可作为独立 CLI 门禁
- CI 内置静态检查（ruff）、覆盖率红线（90%）与协议校验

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
- 可选：DeepSeek API Key（仅运行 Agent 客户端时需要）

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

`src/agent_client.py` 提供唯一实现 `run_agent(user_query, max_steps=5, debug=False) -> str | None`，内部拆分为四个可单测函数：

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
| — | `tests/test_agent.py` | 13 | Agent 辅助函数、LLM 与工具执行的异常边界、debug 全链路、步数刹车 |
| L2 | `tests/test_service.py` | 16 | CRUD 边界、真实 HTTP 分支（`respx` 拦截）、Mock 库隔离 |
| L3 | `tests/test_e2e.py` | 1 | 真实子进程 stdio 握手、`tools/list`、`tools/call`、trace 落盘 |
| L4 | `tests/check_trace.py` | — | 协议状态机校验器（独立 CLI） |
| **合计** | | **46** | 语句 182/182、分支 46/46、函数 17/17，均 100% |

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

1. `ruff check src tests` — 静态检查
2. `pytest --cov=src --cov-fail-under=90` — 测试与覆盖率红线
3. `python tests/check_trace.py test_trace.jsonl` — 协议合规校验

---

## 项目结构

```text
flomo-mcp-project-python/
├── src/
│   ├── server.py            # Controller 层：FastMCP Server、工具注册与异常兜底
│   ├── flomo.py             # Service 层：真实 HTTP 写入 + 内存 Mock 库
│   └── agent_client.py      # ReAct Agent 客户端（--debug 打印全量报文）
├── tests/
│   ├── test_controller.py   # L1：Controller 工具与异常
│   ├── test_delete_note.py  # L1：delete_note 专项
│   ├── test_service.py      # L2：Service 层 CRUD 与真实 HTTP 分支
│   ├── test_e2e.py          # L3：真实子进程 stdio 通信与抓包
│   ├── check_trace.py       # L4：协议状态机校验器（CLI）
│   ├── test_hallucination.py# 幻觉拦截测试
│   └── test_agent.py        # Agent 客户端单测
├── notes/                   # 项目笔记与变更报告（非代码）
│   ├── 代码.md
│   ├── agent_client_debug.md
│   ├── agent_host_client.md
│   ├── test_hallucination.md
│   ├── coverage-change-report.md
│   └── code-optimization-report.md
├── .github/workflows/python-ci.yml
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

---

## 注意事项与设计约束

1. **Mock 数据不持久**：`search / read / delete` 只操作进程内内存库，重启即重置；真实能力目前只有 `write_note`（flomo IWH Webhook 只支持单向写入）。
2. **Agent 默认不写真实数据**：`run_agent()` 会强制把 `FLOMO_API_URL` 覆盖为 `https://mock.test`，避免演示时污染真实账号。如需真实写入，请自行修改 `_build_server_params()`。
3. **全异步**：MCP 的 stdio 管道与 LLM 的 HTTP 请求共用同一个事件循环，任何同步阻塞调用都会导致管道死锁，因此不要在其中引入同步 HTTP 客户端。
4. **异常一律降级**：服务端异常转为 `isError` 响应，Agent 侧把错误文本反哺给大模型，都不允许中断协议连接。
5. **`if __name__ == "__main__"` 不参与覆盖率统计**（`# pragma: no cover`），属于进程入口。

---

## 开发规范

| 项 | 约定 |
| :--- | :--- |
| 代码风格 | 由 `ruff.toml` 固定规则集（`E4/E7/E9/F/I`），提交前执行 `ruff check src tests` |
| 依赖管理 | 运行时依赖进 `requirements.txt`，开发工具进 `requirements-dev.txt` |
| 测试要求 | 新增业务分支必须配套用例，覆盖率不得低于 90% |
| 提交信息 | 采用 Conventional Commits（`feat:` / `fix:` / `refactor:` / `test:` / `docs:` / `ci:`） |
| 文档 | 变更报告与项目笔记统一放在 `notes/`，不与被测代码混放 |

---

## 姊妹项目

- Python 版（本项目）：<https://github.com/zenglingni/flomo-mcp-project-python>
- TypeScript 版：<https://github.com/zenglingni/flomo-mcp-project-ts>

## License

仓库暂未声明开源许可证。如需公开分发，建议补充 LICENSE 文件。
