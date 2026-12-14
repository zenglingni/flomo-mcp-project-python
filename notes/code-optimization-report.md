# 代码优化变更报告

- 项目：flomo-mcp-project-python
- 报告时间：2026-12-14 21:40 CST
- 代码版本：`4455d13`（branch `main`）+ 本地未提交工作区改动
- 优化范围：`src/agent_client.py`、`src/flomo.py`；`src/server.py` 经评估后未改动
- 验证环境：macOS / Python 3.11.14 / pytest 9.2.0 / pytest-cov 7.1.0 / ruff 0.17.7

---

## 1. 变更概览

| 文件 | 变更类型 | 变更点 | 对行为的影响 |
| :--- | :--- | :--- | :--- |
| `src/agent_client.py` | 缺陷修复 | 非法 JSON 参数不再导致整个 Agent 崩溃 | 异常路径由「崩溃」改为「降级返回错误文本」 |
| `src/agent_client.py` | 缺陷修复 | 工具返回空 `content` 不再抛 `IndexError` | 同上 |
| `src/agent_client.py` | 缺陷修复 | 大模型返回空 `choices` 不再抛 `IndexError` | 同上 |
| `src/agent_client.py` | 类型强化 | `_ask_llm` / `_to_openai_tools` 收紧返回类型 | 无运行时影响 |
| `src/flomo.py` | 代码去重 | 抽出 `_find_note()`，`read_note` / `delete_note` 复用 | 无变化（文案、语义、返回值保持原样） |
| `src/server.py` | 未改动 | 四个工具的 `get_client → try → except ... from e` 已是最小重复单元 | — |
| `tests/test_agent.py` | 用例补充 | 新增 3 个用例锁定上述三条异常路径 | 测试数 10 → 13 |

规模变化（可追溯，来自覆盖率统计）：

| 指标 | 优化前 | 优化后 | 变化 |
| :--- | ---: | ---: | ---: |
| `src/agent_client.py` 语句数 | 84 | 97 | +13 |
| `src/flomo.py` 语句数 | 40 | 42 | +2 |
| 业务代码语句总数 | 167 | 182 | +15 |
| 函数总数 | 16 | 17 | +1（`_find_note`） |
| 测试用例数 | 43 | 46 | +3 |

---

## 2. 逐项详解

### 2.1 修复：非法 JSON 参数导致 Agent 崩溃

**问题**：大模型返回的 `tool_call.function.arguments` 是字符串，原实现在 `try` 块之外直接 `json.loads()`。一旦模型输出非法 JSON（如漏引号的 `{keyword: MCP`），异常会穿透 `_execute_tool` 与 `run_agent`，整个会话中断，与「幻觉可自愈」的设计目标冲突。

**位置**：[agent_client.py#L167-L175](file:///Users/zengzini/mcp/flomo-mcp-project-python/src/agent_client.py#L167-L175)

```python
# 修复前：解析在 try 之外，异常直接上抛
fn_args = json.loads(tool_call.function.arguments)

# 修复后：解析失败只降级本次调用，并把错误反哺给大模型
try:
    fn_args = json.loads(tool_call.function.arguments or "{}")
except json.JSONDecodeError as e:
    error_text = f"Error: 工具参数不是合法 JSON: {e}"
    print(f"❌ {error_text}")
    return error_text
```

**附带收益**：`or "{}"` 同时覆盖 `arguments` 为 `None` 的情况，避免 `TypeError`。

### 2.2 修复：工具返回空 `content` 抛 `IndexError`

**问题**：MCP 的 `content` 是数组，原实现直接取 `content[0].text`。若工具返回空数组，`IndexError` 会被外层 `except Exception` 捕获并包装成 `Error: list index out of range`——虽然不崩溃，但对大模型毫无信息量。

**位置**：[agent_client.py#L197-L201](file:///Users/zengzini/mcp/flomo-mcp-project-python/src/agent_client.py#L197-L201)

```python
# 修复后
if not tool_result.content:
    error_text = "Error: 工具返回内容为空"
    print(f"❌ {error_text}")
    return error_text
```

### 2.3 修复：空 `choices` 抛 `IndexError`

**问题**：部分代理/网关异常时会返回 `choices: []`。原实现 `response.choices[0].message` 会直接越界，且该行在 `try` 之外，同样会把 `run_agent` 带崩。

**位置**：[agent_client.py#L143-L145](file:///Users/zengzini/mcp/flomo-mcp-project-python/src/agent_client.py#L143-L145)

```python
if not response.choices:
    print("❌ API 返回了空 choices，无法解析大模型意图")
    return None
```

返回 `None` 与既有约定一致：`run_agent` 中 `if llm_msg is None: break`，属于已实现且已测试的退出路径。

### 2.4 优化：返回值类型收紧

| 函数 | 修改前 | 修改后 |
| :--- | :--- | :--- |
| `_ask_llm` | `-> Any \| None` | `-> ChatCompletionMessage \| None` |
| `_to_openai_tools` | `-> list[dict]` | `-> list[dict[str, Any]]` |

引入 `from openai.types.chat import ChatCompletionMessage`（[L31](file:///Users/zengzini/mcp/flomo-mcp-project-python/src/agent_client.py#L31)），使调用方 `llm_msg.tool_calls` / `llm_msg.model_dump()` 具备静态类型检查能力。纯注解改动，无运行时影响。

### 2.5 优化：抽取 `_find_note()` 消除重复查找

**问题**：`read_note` 与 `delete_note` 各写了一遍相同的线性查找与「找不到」异常，属于典型的复制粘贴重复。

**位置**：[flomo.py#L62-L68](file:///Users/zengzini/mcp/flomo-mcp-project-python/src/flomo.py#L62-L68)

```python
def _find_note(self, note_id: int) -> dict[str, Any] | None:
    """在内存库中按 ID 查找笔记。

    :param note_id: 笔记 ID
    :return: 命中时返回库中对象（引用，可被原地删除）；未命中返回 None
    """
    return next((item for item in self._mock_database if item["id"] == note_id), None)
```

调用方改为「取 → 判空 → 处理」，两个方法的异常文案（`找不到 ID 为 X 的笔记` / `找不到 ID 为 X 的笔记，无法删除`）与权限拦截顺序完全保持原样。

### 2.6 `src/server.py` 未改动的原因

四个工具各自 6 行，结构为「取客户端 → 调用 → 返回文本」，差异仅在返回文案。若抽成通用装饰器，会与 `@mcp.tool()` 形成装饰器嵌套，反而降低可读性，且类型提示也可能被包装层削弱。评估结论：当前形态即最优，不做为改而改。

---

## 3. 行为一致性分析

| 场景 | 优化前行为 | 优化后行为 | 是否一致 |
| :--- | :--- | :--- | :--- |
| 正常写入/搜索/读取/删除 | 正常返回 | 正常返回 | ✅ 完全一致 |
| 工具不存在、参数校验失败 | 包装为 `Error: ...` | 同左 | ✅ 完全一致 |
| 权限不足（id=3） | `Error: ...权限不足...` | 同左 | ✅ 完全一致 |
| 大模型返回非法 JSON | **异常上抛，会话崩溃** | 返回 `Error: 工具参数不是合法 JSON` 并继续会话 | ⚠️ 有意变更（修复） |
| 工具返回空 content | `Error: list index out of range` | `Error: 工具返回内容为空` | ⚠️ 有意变更（错误信息更明确） |
| 大模型返回空 choices | **`IndexError` 上抛，会话崩溃** | 返回 `None`，`run_agent` 正常结束 | ⚠️ 有意变更（修复） |
| 跑满 `max_steps` | 打印告警并返回 `None` | 同左 | ✅ 完全一致 |

结论：**正常业务路径 100% 行为一致**；三处差异全部位于「原本会崩溃」的异常路径，属于本次明确要求修复的边界缺陷，且已通过新增用例固化，不存在兼容性回归。

---

## 4. 注释与可读性改进

1. **模块级**：`agent_client.py` 头部新增「设计约束」两条——全异步的原因（stdio 管道与 HTTP 共用事件循环）、失败不崩溃的原则（大模型是不可信输入源）。
2. **函数级**：`_build_server_params`、`_to_openai_tools`、`_ask_llm`、`_execute_tool`、`run_agent` 的 docstring 补齐 `:param` / `:return`。
3. **边界清单**：`_execute_tool` 的 docstring 单独列出三种不可信输入（非法 JSON / 工具异常 / 空 content）及各自降级方式，便于后续维护者快速判断。
4. **保留坑点注释**：`sys.executable` 的动机、`tool_call.id` 必须配对的原因、`for-else` 表达死循环刹车、`ensure_ascii=False` 防中文乱码等关键注释均保持。

---

## 5. 验证证据

| 验证项 | 命令 | 结果 |
| :--- | :--- | :--- |
| 静态检查 | `ruff check src tests` | All checks passed |
| 单元测试 | `pytest tests -q` | 46 passed in 5.54s |
| 语句覆盖率 | `pytest --cov=src --cov-branch` | 182/182 = 100% |
| 分支覆盖率 | 同上 | 46/46 = 100% |
| 函数覆盖率 | AST 推导脚本 | 17/17 = 100% |
| 覆盖率门禁 | `--cov-fail-under=90` | 通过（实际 100%） |
| 协议门禁 | `python tests/check_trace.py test_trace.jsonl` | ✅ PASS |

新增的 3 个用例分别锁定 2.1 / 2.2 / 2.3 三条修复路径：

| 用例 | 断言要点 |
| :--- | :--- |
| `test_execute_tool_invalid_json_arguments` | 返回以 `Error: 工具参数不是合法 JSON` 开头，且**不会**调用 `session.call_tool` |
| `test_execute_tool_empty_content` | 返回 `Error: 工具返回内容为空` |
| `test_ask_llm_empty_choices_returns_none` | 返回 `None` |

---

## 6. 风险与回滚

| 风险项 | 评估 | 缓解措施 |
| :--- | :--- | :--- |
| 异常路径行为变更影响上游调用方 | 低。`run_agent` 的返回值契约未变（仍是 `str \| None`），仅错误文案与退出方式变化 | 3 个新增用例固化；如有依赖具体错误文本的外部脚本，需同步调整 |
| `openai.types.chat` 导入路径随版本变动 | 低。当前 openai 3.68.0 已验证可导入；`requirements.txt` 约束 `openai>=1.0.0` | 如遇升级异常，退回 `Any \| None` 注解即可，不影响运行时 |
| `_find_note` 返回列表内引用，删除后仍持有该对象 | 无风险。`delete_note` 拿到引用后仅用于 `remove`，不再访问字段 | — |
| 覆盖率 100% 掩盖断言不足 | 中。属测试质量问题，非本次改动引入 | 已在覆盖率报告中列为 P1 建议（报文结构快照断言） |

回滚方式：三个文件均为工作区未提交改动，可用 `git checkout -- src/agent_client.py src/flomo.py tests/test_agent.py` 恢复到 `4455d13` 状态（会同时丢弃本会话的更早改动，需谨慎）。

---

## 7. 结论

1. 本次共修复 **3 处会导致 Agent 会话中断的边界缺陷**，全部集中在「大模型输出不可信」这一真实风险点上。
2. 完成 **1 处代码去重**（`_find_note`）与 **2 处类型收紧**，业务逻辑与正常路径行为保持不变。
3. 注释体系补齐到「函数意图 + 参数 + 返回值 + 边界处理」四要素。
4. 静态检查、46 个用例、语句/分支/函数三项 100% 覆盖率、L4 协议门禁全部通过，无新增缺陷。
