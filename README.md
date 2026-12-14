[![Python MCP QA Pipeline](https://github.com/zenglingni/flomo-mcp-project-python/actions/workflows/python-ci.yml/badge.svg)](https://github.com/zenglingni/flomo-mcp-project-python/actions/workflows/python-ci.yml)


这是一份为你量身定制的、**面向大厂高薪测开岗位**的 Python 版 `README.md`。

它完美保留了你 TypeScript 版本中的“双轨制”与“L1-L4 测试金字塔”的核心思想，同时突出了 Python 生态（`pytest`、`asyncio`、`unittest.mock`）的工程实践。

你可以直接复制以下内容，保存为 `flomo-mcp-project-python/README.md`。

---

```markdown
# Flomo-MCP-Python | 基于 Python 的 AI 助手与全链路质量保障体系

![Python Version](https://img.shields.io/badge/Python-3.12-blue)
![Pytest](https://img.shields.io/badge/Tested%20with-Pytest-green)
![MCP](https://img.shields.io/badge/MCP-FastMCP-orange)
![CI](https://github.com/你的用户名/flomo-mcp-project-python/actions/workflows/python-ci.yml/badge.svg)

## 📖 项目简介 (Introduction)

本项目是一个面向 AI 大模型生态的 **Model Context Protocol (MCP) 服务端应用 (Python 版)**。它允许大模型通过标准化的工具调用（Tool Calling）能力，安全、稳定地与 [Flomo](https://flomoapp.com/) 笔记进行无缝交互。


**核心价值**：本项目不仅是业务代码的堆砌，更体现了高级测试开发工程师的工程思维。我们利用 Python 生态的强大测试框架（`pytest` + `asyncio`），从零构建了一套覆盖**业务逻辑、异步通信、物理进程管道与 JSON-RPC 协议时序**的工业级 L1-L4 质量保障体系。

### 🧠 真实的 ReAct Agent 调度引擎 (Agent Client)
本项目不仅实现了 MCP Server，还提供了一个基于 DeepSeek 驱动的全功能 Agent 客户端 (`src/agent_client.py`)。
- **自主规划与多步调用**：大模型可根据复杂指令自主决定调用顺序（例如：先搜索，再根据结果读取详情，最后写入新笔记）。
- **Function Calling 闭环**：自动将 MCP 工具转化为大模型可识别的 Schema，并完整实现“意图识别 -> 工具调度 -> 结果反哺 -> 最终总结”的推理循环。
- **优雅的异常隔离**：完美处理大模型 API 报错与 MCP 工具执行失败，确保多进程异步通信的绝对稳定。
- **可观测与可测试**：Agent 逻辑只有唯一实现，`python src/agent_client.py --debug` 打印 LLM 与 MCP 的全量报文；`max_steps` 兼作死循环保护；单测通过 `user_query` 注入幻觉场景。

## 🏗️ 核心架构 (Architecture)

本项目采用经典的 **Controller-Service 分层架构**：

1. **Controller 层 (`src/server.py`)**：基于官方 `FastMCP` 构建。利用 Python 的类型提示（Type Hints）自动生成大模型所需的 JSON Schema。该层仅负责 MCP 协议的参数拦截、异常兜底（符合 MCP 的 `isError` 规范）与路由分发。
2. **Service 层 (`src/flomo.py`)**：纯粹的业务逻辑。包含真实的外部 HTTP 请求（使用 `httpx` 异步发送），以及用于测试隔离的本地内存 Mock 数据库。

## 🧪 高阶测试矩阵 (The Testing Matrix)

本项目的灵魂在于严格执行了**测试金字塔**，并完美接入 CI 门禁。通过不同维度的测试，确保大模型工具调用的极高稳定性：

| 层级 | 测试类型 | 文件 | Python 核心实现原理 |
| :--- | :--- | :--- | :--- |
| **L1** | Controller 白盒单测 | `test_controller.py` | 使用 `unittest.mock.patch` **深度劫持 Service 层**。不启动真实进程，毫秒级验证路由分发、工具注册与异常拦截。 |
| **L2** | Service 网络单测 | `test_service.py` | 利用内置的 `mock.test` 兜底逻辑与 `pytest-asyncio`，完全隔离外部 HTTP 网络，验证 CRUD 的核心业务边界。 |
| **L3** | 端到端 E2E 通信测试 | `test_e2e.py` | 使用 `asyncio.create_subprocess_exec` 拉起真实子进程。通过 `stdin/stdout` 物理管道进行 JSON-RPC 通信，验证完整握手流程。 |
| **L4** | 协议 Trace 门禁校验 | `check_trace.py` | **降维打击**。拦截双向报文并落盘，自研基于状态机的 CLI 校验器。严苛检测握手时序、请求/响应 ID 配对、丢包与乱序。 |

> **🔌 独立门禁设计**：`check_trace.py` 是一个独立于测试框架的运行工具。在 CI/CD 中，你可以直接执行 `python tests/check_trace.py test_trace.jsonl` 来阻断不合规的代码合并。

## 🚀 快速开始 (Quick Start)

### 1. 环境准备与安装
```bash
# 创建并激活虚拟环境
python -m venv venv
source venv/bin/activate  # Windows 使用 venv\Scripts\activate

# 安装依赖
pip install -r requirements.txt

# 开发/CI 额外依赖（ruff 静态检查 + pytest-cov 覆盖率）
pip install -r requirements-dev.txt
```

### 2. 运行全量自动化测试
```bash
# 静态检查（规则集固定在 ruff.toml，保证本地与 CI 一致）
ruff check src tests

# 运行 L1 / L2 / L3 自动化测试用例（含 E2E 抓包与覆盖率门禁）
pytest tests/ -v --cov=src --cov-report=term-missing --cov-fail-under=90
```

### 3. 运行独立的 L4 协议状态机门禁
```bash
# 独立运行协议校验器（模拟 CI 阻断动作）
python tests/check_trace.py test_trace.jsonl
```

## 📂 项目结构

```text
flomo-mcp-project-python/
├── src/
│   ├── flomo.py            # Service层：真实 API + 内存 Mock
│   ├── server.py           # Controller层：FastMCP Server 实现
│   └── agent_client.py     # ReAct Agent 客户端（--debug 打印全量报文）
├── tests/
│   ├── test_service.py     # L2 测试：Service 业务逻辑单测
│   ├── test_controller.py  # L1 测试：Controller 路由与参数校验
│   ├── test_delete_note.py # L1 测试：delete_note 工具（mock FlomoClient）
│   ├── test_hallucination.py # 幻觉拦截测试：错误工具名 / 缺失参数
│   ├── test_agent.py       # Agent 客户端单测：报文打印、工具执行、步数刹车
│   ├── test_e2e.py         # L3 测试：真实子进程 Stdio 通信与抓包
│   └── check_trace.py      # L4 测试：协议状态机校验器
├── notes/                  # 项目笔记与历史操作记录（非代码）
│   ├── 代码.md
│   ├── agent_client_debug.md
│   ├── agent_host_client.md
│   └── test_hallucination.md
├── ruff.toml               # Lint 规则集（本地与 CI 一致）
├── requirements-dev.txt    # 开发/CI 依赖：ruff + pytest-cov
├── pytest.ini              # Pytest 路径与 Asyncio 配置
├── requirements.txt        # 项目依赖
└── README.md
```

## 🚧 工程化深水区记录 (Deep Dive & Troubleshooting)

在构建 Python 版 MCP 全链路测试时，解决了以下底层深水区问题：

1. **Pydantic 极其严格的参数校验**：在 E2E 握手阶段，`initialize` 报文如果缺失 `clientInfo.version` 字段，底层的 Pydantic 模型会直接拒绝并抛出 `-32602 Invalid request parameters`。通过在测试中补齐完整参数，彻底攻克此坑。
2. **模块路径地狱 (ModuleNotFoundError)**：Pytest 默认无法跨目录识别 `src` 包。通过在 `pytest.ini` 中配置 `pythonpath = .`，以及在 `src/server.py` 中动态挂载 `sys.path`，完美兼顾了“脚本执行”与“包导入”两种场景。
3. **跨进程环境变量继承**：在 `asyncio.create_subprocess_exec` 启动子进程时，不仅需要注入 `FLOMO_API_URL`，还必须通过 `env["PYTHONPATH"]` 传递根目录，确保子进程不会因为找不到依赖而崩溃。
4. **异步文件写入竞态**：在 `test_e2e.py` 中，抓包文件必须在子进程终止、文件流完全 flush 之后，才能交给状态机去读取校验，防止出现“丢包”的假象。

## 🎙️ 面试高光总结 (For Interviewers)

- **跨语言测试架构能力**：能够熟练在 TypeScript 和 Python 生态中，利用 `unittest.mock` / `pytest` / `asyncio` 落地复杂的 L1-L4 测试矩阵。
- **底层通信掌控力**：不仅会调第三方库，还能手写 `subprocess` 管道通信，并自研基于状态机的 Trace 协议校验器，将“测试左移”落实到通信协议层。
- **DevOps 基础设施思维**：具备从编写业务逻辑、Mock 隔离设计、到设计 CI 门禁的完整闭环交付能力。

---
*Generated by a seasoned Test Development Engineer.*
```

---

### 🎁 下一步动作

把文件保存好后，在终端运行：
```bash
git add README.md
git commit -m "docs: add comprehensive README"
git push origin main
```

测试结果：
> ⚠️ 以下为重构前的历史终端输出，当时全量用例为 8 个；当前为 15 个用例（含 `test_delete_note.py`），最新结果请以第 2 步命令的实际输出为准。
(base) zengzini@zengzinideMacBook-Air flomo-mcp-project-python % python tests/check_trace.py test_trace.jsonl
✅ **PASS：协议校验全部通过**
(base) zengzini@zengzinideMacBook-Air flomo-mcp-project-python % pytest tests/test_service.py tests/test_controller.py -v
/opt/homebrew/Caskroom/miniforge/base/lib/python3.12/site-packages/pytest_asyncio/plugin.py:306: PytestDeprecationWarning: The configuration option "asyncio_default_fixture_loop_scope" is unset.
The event loop scope for asynchronous fixtures will default to the fixture scope. Future versions of pytest-asyncio will default the loop scope for asynchronous fixtures to "function" scope. Set the default fixture loop scope explicitly in order to avoid unexpected behavior in the future. Valid fixture loop scopes are: "function", "class", "module", "package", "session". Set it to "fixture-scope" to keep the current behavior.

  warnings.warn(PytestDeprecationWarning(_DEFAULT_FIXTURE_LOOP_SCOPE_UNSET))
================================================= test session starts ==================================================
platform darwin -- Python 3.12.12, pytest-9.2.0, pluggy-1.6.0 -- /opt/homebrew/Caskroom/miniforge/base/bin/python3.12
cachedir: .pytest_cache
rootdir: /Users/zengzini/mcp/flomo-mcp-project-python
plugins: platformdirs-4.14.8, langsmith-0.16.0, anyio-4.12.1, Faker-40.37.0, deepeval-4.3.4, repeat-0.9.4, xdist-3.8.0, mcp-agent-test-0.1.0, rerunfailures-16.7, asyncio-1.5.0
asyncio: mode=Mode.STRICT, debug=False, asyncio_default_fixture_loop_scope=None, asyncio_default_test_loop_scope=function
collected 7 items                                                                                                      

tests/test_service.py::test_write_note_success PASSED                                                            [ 14%]
tests/test_service.py::test_write_note_empty_content PASSED                                                      [ 28%]
tests/test_service.py::test_delete_note_permission_denied PASSED                                                 [ 42%]
tests/test_service.py::test_read_note_not_found PASSED                                                           [ 57%]
tests/test_controller.py::test_controller_tools_registration PASSED                                              [ 71%]
tests/test_controller.py::test_controller_write_note_success PASSED                                              [ 85%]
tests/test_controller.py::test_controller_write_note_missing_api_url PASSED                                      [100%]Running teardown with pytest sessionfinish...


================================================== 7 passed in 0.22s ===================================================
(base) zengzini@zengzinideMacBook-Air flomo-mcp-project-python % pytest tests/test_e2e.py -v -s              
/opt/homebrew/Caskroom/miniforge/base/lib/python3.12/site-packages/pytest_asyncio/plugin.py:306: PytestDeprecationWarning: The configuration option "asyncio_default_fixture_loop_scope" is unset.
The event loop scope for asynchronous fixtures will default to the fixture scope. Future versions of pytest-asyncio will default the loop scope for asynchronous fixtures to "function" scope. Set the default fixture loop scope explicitly in order to avoid unexpected behavior in the future. Valid fixture loop scopes are: "function", "class", "module", "package", "session". Set it to "fixture-scope" to keep the current behavior.

  warnings.warn(PytestDeprecationWarning(_DEFAULT_FIXTURE_LOOP_SCOPE_UNSET))
================================================= test session starts ==================================================
platform darwin -- Python 3.12.12, pytest-9.2.0, pluggy-1.6.0 -- /opt/homebrew/Caskroom/miniforge/base/bin/python3.12
cachedir: .pytest_cache
rootdir: /Users/zengzini/mcp/flomo-mcp-project-python
plugins: platformdirs-4.14.8, langsmith-0.16.0, anyio-4.12.1, Faker-40.37.0, deepeval-4.3.4, repeat-0.9.4, xdist-3.8.0, mcp-agent-test-0.1.0, rerunfailures-16.7, asyncio-1.5.0
asyncio: mode=Mode.STRICT, debug=False, asyncio_default_fixture_loop_scope=None, asyncio_default_test_loop_scope=function
collected 1 item                                                                                                       

tests/test_e2e.py::test_e2e_handshake_and_call PASSEDRunning teardown with pytest sessionfinish...


================================================== 1 passed in 0.32s ===================================================
(base) zengzini@zengzinideMacBook-Air flomo-mcp-project-python % python tests/check_trace.py test_trace.jsonl
✅ **PASS：协议校验全部通过**
(base) zengzini@zengzinideMacBook-Air flomo-mcp-project-python % python tests/check_trace.py test_trace.jsonl
✅ **PASS：协议校验全部通过**
(base) zengzini@zengzinideMacBook-Air flomo-mcp-project-python % 

(base) zengzini@zengzinideMacBook-Air flomo-mcp-project-python % python src/agent_client.py
⏳ 正在启动 MCP Server 并建立通信管道...
✅ MCP Server 已就绪！
[12/13/26 21:38:55] INFO     Processing request of type ListToolsRequest                                   server.py:733
🔧 已加载 4 个工具: ['write_note', 'search_note', 'read_note', 'delete_note']

👤 用户提问: 帮我搜一下关于 MCP 的笔记，如果有的话，再帮我写一条新笔记，内容是：Agent 通信测试成功，标签 #AI

🧠 正在等待大模型思考...

🔨 大模型决定调用工具: [search_note]
📦 传入参数: {'keyword': 'MCP'}
[12/13/26 21:38:58] INFO     Processing request of type CallToolRequest                                    server.py:733
✅ MCP Server 返回: Found 1 notes.

🧠 正在等待大模型思考...

🔨 大模型决定调用工具: [read_note]
📦 传入参数: {'id': 1}
                    INFO     Processing request of type CallToolRequest                                    server.py:733
✅ MCP Server 返回: Note Details: {'id': 1, 'content': '今天学习了 MCP 协议 #AI', 'tag': 'AI'}

🧠 正在等待大模型思考...

🔨 大模型决定调用工具: [write_note]
📦 传入参数: {'content': 'Agent 通信测试成功，标签 #AI'}
[12/13/26 21:38:59] INFO     Processing request of type CallToolRequest                                    server.py:733
✅ MCP Server 返回: Write success: {'success': True, 'message': 'mock写入成功'}

🧠 正在等待大模型思考...

✨ Agent 最终回答:
完成了：

1. **搜索 MCP** — 找到 1 条笔记（#1）：「今天学习了 MCP 协议 #AI」
2. **写入新笔记** — 成功：「Agent 通信测试成功，标签 #AI」
(base) zengzini@zengzinideMacBook-Air flomo-mcp-project-python % 

项目名称：基于 MCP 协议的 AI Agent 调度引擎与全链路质量保障体系 (TS/Python 双栈)

Agent 核心调度架构：独立开发基于 ReAct（Reasoning + Acting）模式的 Agent 客户端。深度集成 DeepSeek 大模型，实现从“意图识别 -> 工具选择 -> 参数解析 -> 结果反哺 -> 最终总结”的完整 Function Calling 闭环。
自主多步规划能力：系统支持大模型根据复杂指令动态规划执行路径（如自主串联“搜索笔记 -> 读取详情 -> 写入新笔记”），实现高度智能化的任务编排。
高可用异常隔离机制：针对大模型 API 网络异常（如 402/断网）与 MCP Server 业务异常，设计双层 try-catch 兜底。将错误信息标准化反哺给大模型触发自我纠错，确保异步事件循环不崩溃。
DevOps 与协议一致性：手写基于状态机的 MCP 协议 Trace 校验器（L4），严苛校验通信时序与 ID 配对；在 CI 流水线中锁定底层 SDK 大版本（mcp<2.0.0），解决依赖漂移导致的跨平台构建失败问题。

项目地址:
https://github.com/zenglingni/flomo-mcp-project-python
https://github.com/zenglingni/flomo-mcp-project-ts


项目名称：基于 MCP 协议的 AI 助手服务端与全链路质量保障体系（TS/Python 双语言）
技术栈： TypeScript, Python, MCP SDK, pytest, Vitest, asyncio, GitHub Actions, CI/CD

项目描述：
针对大模型 AI Agent（智能体）工具调用场景，独立从零开发了 MCP (Model Context Protocol) 服务端，并构建了覆盖“业务逻辑、网络、物理进程、通信协议”的 L1-L4 工业级自动化测试矩阵。

核心职责与产出：
底层协议掌控与架构设计：不仅熟练运用官方 SDK，更纯手工零依赖手写了基于 stdin/stdout 的原生 JSON-RPC 服务端与客户端，深入掌握流式报文分包、粘包处理与全双工管道通信机制。
L1~L4 全链路测试基建：运用 unittest.mock (Python) 与 vi.mock (TS) 深度劫持底层路由，实现 0.05s 级零网络依赖的 Controller 单测；通过 asyncio 与 child_process 实现真实子进程 E2E 抓包通信。
自研 L4 协议状态机门禁：独立开发 check_trace CLI 校验工具。通过状态机严格验证 MCP 通信的 INIT -> READY 时序、请求响应 ID 配对、及丢包检测，将此工具接入 CI 流水线，实现 100% 协议合规性阻断。
DevOps 与工程化治理：搭建 GitHub Actions 自动化门禁，成功排查并解决跨平台依赖漂移（mcp<2 版本锁定）、Mac 与 Linux 底层原生绑定差异、以及多进程环境变量污染等深水区问题。

项目地址:
https://github.com/zenglingni/flomo-mcp-project-python
https://github.com/zenglingni/flomo-mcp-project-ts
