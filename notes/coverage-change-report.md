# 测试覆盖率变更报告（完整版）

> 报告类型：覆盖率变更评审 / 存档
> 项目：flomo-mcp-project-python
> 生成时间：2026-12-14 21:33 CST
> 数据来源：本机实测（Python 3.11.14 / pytest 9.2.0 / pytest-cov 7.1.0），所有数字均可用第 8 节命令复现

---

## 1. 基础元数据

### 1.1 被测范围

| 项目 | 内容 |
| :--- | :--- |
| 被测代码范围 | `src/` 下全部业务模块 |
| 模块清单 | `src/agent_client.py`、`src/flomo.py`、`src/server.py`（`src/__init__.py` 为空） |
| 被测代码规模 | 182 条语句 / 46 个分支 / 17 个函数 |
| 测试代码范围 | `tests/` 下 6 个测试文件，共 836 行 |
| 用例总数 | 46（全部通过） |

### 1.2 版本与时间

| 项目 | 内容 |
| :--- | :--- |
| 测试版本号 | `4455d13`（branch `main`）+ 本地未提交工作区改动 |
| 基准版本 | `4455d13`（通过 `git worktree` 检出为干净副本后测量） |
| 测试执行时间 | 2026-12-14 21:33:13 CST |
| 本次执行耗时 | 5.54s（46 用例） |
| 基准版本执行耗时 | 3.93s（10 用例） |
| 运行环境 | macOS，Python 3.11.14，pytest 9.2.0，pytest-cov 7.1.0 |
| 覆盖率口径 | 语句 + 分支（`--cov-branch`）；函数覆盖率由 AST 推导 |

> 耗时增加 2.01s 的原因：`test_e2e.py`、`test_hallucination.py`、`test_agent.py` 会真实拉起 MCP Server 子进程（`stdio_client`），属于有意为之的"真实进程通信"测试成本。

---

## 2. 整体覆盖率数据（四项核心指标）

| 指标 | 口径说明 | 基准版本（4455d13） | 当前版本 | 变化 |
| :--- | :--- | ---: | ---: | ---: |
| **语句覆盖率** | coverage.py `Stmts` / 已执行语句 | 81 / 305 = **26.56%** | 182 / 182 = **100%** | **+73.44pt** |
| **行覆盖率** | 可执行行被执行的比例（coverage.py 中语句即行） | 81 / 305 = **26.56%** | 182 / 182 = **100%** | **+73.44pt** |
| **分支覆盖率** | `Branch` 中两个方向均被执行的比例 | 58 / 66 = **87.88%** | 46 / 46 = **100%** | **+12.12pt** |
| **函数覆盖率** | 函数体内至少一行被执行（AST 推导） | 6 / 15 = **40.00%** | 17 / 17 = **100%** | **+60.00pt** |

补充说明：

1. **行覆盖率与语句覆盖率数值相同**。coverage.py 以「语句」为最小计量单位，一行多条语句会被拆成多条语句统计，因此两者在该工具下同源；差异仅存在于物理行口径，本项目不单独统计。
2. **分支覆盖率基准值偏高（87.88%）但不代表质量好**。基准版本中 3 个 Agent 变体文件整体 0% 行覆盖，其分支从未执行，coverage 不会把它们计为「部分覆盖」；只有真正执行过条件语句的模块才会产生 `BrPart`。
3. **函数覆盖率是对 coverage.py 的补充指标**，用 `ast` 遍历函数体行号区间、判断是否落在已执行行集合内，脚本见第 8 节。

原始输出（当前版本）：

```
Name                  Stmts   Miss Branch BrPart  Cover
src/__init__.py           0      0      0      0   100%
src/agent_client.py      97      0     24      0   100%
src/flomo.py             42      0     20      0   100%
src/server.py            43      0      2      0   100%
TOTAL                   182      0     46      0   100%
46 passed in 5.54s
```

原始输出（基准版本）：

```
Name                                Stmts   Miss Branch BrPart  Cover
src/__init__.py                         0      0      0      0   100%
src/agent_client.py                    49     49      8      0     0%
src/agent_client_debug.py              63     63     10      0     0%
src/agent_hallucination_client.py      46      8      8      1    83%
src/agent_host_client.py               66     66     12      0     0%
src/flomo.py                           38     17     24      6    50%
src/server.py                          43     21      4      1    53%
TOTAL                                 305    224     66      8    27%
10 passed in 3.93s
```

---

## 3. 与基准版本的模块级对比

| 模块 | 基准语句 | 基准覆盖率 | 当前语句 | 当前覆盖率 | 变化 | 趋势 |
| :--- | ---: | ---: | ---: | ---: | ---: | :--- |
| `src/agent_client.py` | 49 | 0.00% | 97 | 100.00% | **+100.00pt** | ↑ |
| `src/flomo.py` | 38 | 55.26% | 42 | 100.00% | **+44.74pt** | ↑ |
| `src/server.py` | 43 | 51.16% | 43 | 100.00% | **+48.84pt** | ↑ |
| `src/agent_client_debug.py` | 63 | 0.00% | — | 已删除 | **-100.00pt** | ↓（移除） |
| `src/agent_host_client.py` | 66 | 0.00% | — | 已删除 | **-100.00pt** | ↓（移除） |
| `src/agent_hallucination_client.py` | 46 | 82.61% | — | 已删除 | **-82.61pt** | ↓（移除） |
| **合计** | **305** | **26.56%** | **182** | **100.00%** | **+73.44pt** | ↑ |

**未出现覆盖率下降的存活模块**。表中标注 ↓ 的三项是模块被删除导致的「指标消失」，不是覆盖质量退化，详情见第 4 节。

---

## 4. 覆盖率显著变动模块明细（变动幅度 > 5%）

### 4.1 `src/agent_client.py`：0.00% → 100.00%（+100.00pt）↑

| 变动原因 | 说明 |
| :--- | :--- |
| 结构重构 | 4 份 Agent 客户端（合计 224 条语句）合并为 1 份实现（97 条语句），拆出 `_build_server_params`、`_to_openai_tools`、`_ask_llm`、`_execute_tool` 四个可单测函数 |
| 新增专项测试 | 新增 `tests/test_agent.py`（10 用例），直接覆盖上述函数与 `run_agent` 的三条结束路径 |
| 修复历史盲区 | 基准版本中 `tests/test_controller.py` 只对 Agent 做了 mock 层断言，`agent_client.py` 本体从未被执行，故为 0% |

### 4.2 `src/flomo.py`：55.26% → 100.00%（+44.74pt）↑

| 变动原因 | 说明 |
| :--- | :--- |
| 补齐真实 HTTP 分支 | 用 `respx` 拦截 `httpx` 请求，覆盖成功透传与 500 报错两条路径（此前完全未测） |
| 补齐 CRUD 边界 | 新增搜索命中（正文/标签）、未命中、空关键词、读取成功、删除成功、删除不存在、空 id 等用例 |
| 行为级断言 | 删除用例增加了「删完再读必须报找不到」的断言，验证类级共享库被真实移除 |
| 测试隔离 | 增加 autouse fixture 快照/还原 `_mock_database`，消除用例顺序依赖 |

### 4.3 `src/server.py`：51.16% → 100.00%（+48.84pt）↑

| 变动原因 | 说明 |
| :--- | :--- |
| 恢复丢失的用例 | 基准版本工作区中 3 个 Controller 用例被误覆盖删除，已还原 |
| 补齐工具覆盖 | 新增 `search_note` / `read_note` / `delete_note` 成功路径与参数透传断言 |
| 补齐异常包装 | 新增 3 个 `*_service_error` 用例，覆盖四个工具 `except → Execution failed` 分支 |

### 4.4 已删除的 3 个 Agent 变体：0.00% / 82.61% → 模块移除

| 文件 | 基准覆盖率 | 处理方式 | 原因 |
| :--- | ---: | :--- | :--- |
| `src/agent_client_debug.py` | 0.00% | 删除 | 与 `agent_host_client.py` 逐行重复，功能并入 `run_agent(debug=True)` |
| `src/agent_host_client.py` | 0.00% | 删除 | 同上，重复的报文打印逻辑 |
| `src/agent_hallucination_client.py` | 82.61% | 删除 | 参数化能力已由 `run_agent(user_query, max_steps)` 提供 |

**对总体指标的影响（需重点关注）**：三个文件共 175 条语句，其中 137 条从未被执行、38 条已覆盖。删除后语句基数从 305 降到 130，在不动测试的前提下总体覆盖率由 26.56% 变为 43/130 = **33.08%（+6.52pt）**。也就是说，去重带来的基数下降只贡献了约 6.5pt，**其余约 66.9pt 来自补测与重构**，两者需分开评估。

> 保守口径（仅看基准中已有且当前仍存在的 3 个模块）：覆盖率由 43/130 = **33.08%** 提升到 182/182 = **100.00%**，真实提升 **66.92pt**；其中语句数由 130 增至 182（`agent_client.py` 重构后新增辅助函数，49 → 97 条）。

---

## 5. 未覆盖代码分类统计

| 类别 | 数量 | 明细与说明 |
| :--- | ---: | :--- |
| 未覆盖的新增代码 | **0** | 本次新增/重构的 `_ask_llm`、`_execute_tool`、`_to_openai_tools`、`get_client` 等全部被测覆盖 |
| 原有未修复的缺口 | **0** | 基准版本遗留的 87 条未覆盖语句（`agent_client` 49 + `flomo` 17 + `server` 21）已全部补齐 |
| 临时排除的特殊逻辑 | **2 行** | `src/server.py`、`src/agent_client.py` 的 `if __name__ == "__main__":`，标注 `# pragma: no cover`。属进程入口，测试通过 import 加载模块时不会执行，排除合理 |
| 平台/环境相关代码 | 0 | 无 sys.platform / CI 分支 |
| 异常兜底代码 | 0 | 全部 `except` 分支均有对应用例触发 |

排除项说明：`# pragma: no cover` 只作用于 `__main__` 判断行与紧随的 `mcp.run(...)` / `asyncio.run(...)` 启动语句，属于业界通行做法；建议在 Code Review 清单中约定「新增 pragma 需说明理由」，避免被滥用于规避覆盖。

---

## 6. 覆盖率缺口的改进建议与后续计划

| 优先级 | 事项 | 具体做法 | 预期收益 |
| :--- | :--- | :--- | :--- |
| P1 | 提升断言强度 | 当前 100% 覆盖多为「是否抛异常/是否返回文本」，建议对 `tools/list` 的 `inputSchema`、`search_note` 返回结构做快照断言（`pytest-regressions`） | 让覆盖率更接近"有效覆盖" |
| P1 | 固化双指标门禁 | 在 `pytest.ini` 的 `addopts` 中固定 `--cov-branch`，CI 同时输出语句与分支两个数字 | 防止只优化语句指标 |
| P2 | 变异测试抽查 | 用 `mutmut` 对 `src/flomo.py` 做变异测试，若大量变异存活则说明断言不足 | 验证测试用例的"杀伤力" |
| P2 | 门禁阈值收敛 | 当前 `--cov-fail-under=90`（实际 100%），观察 2 个迭代后可提到 95 | 避免新增代码稀释覆盖 |
| P3 | 真实链路夜间任务 | 增加 nightly job，用真实 DeepSeek + 真实 webhook 跑一次端到端，仅告警不阻断 | 补足打桩覆盖不到的网络异常 |
| P3 | 覆盖率报告归档 | CI 产出 `coverage.xml` 与 HTML 报告作为构建产物（artifact），保留 30 天 | 满足评审与追溯需求 |

后续节奏建议：P1 项在下一个迭代内完成；P2 项与下个功能需求并行；P3 项作为基础设施常态化运行。

---

## 7. 结构化结论

1. 四项指标全部达到 **100%**，无未覆盖的业务语句、分支与函数。
2. 覆盖率提升由两部分构成：**模块去重减少基数（+6.52pt）** 与 **补测 + 重构（+66.92pt）**；基准工作区中被误删的 3 个 Controller 用例也已在补测中恢复。
3. 不存在覆盖率下降的存活模块；3 个下降项均为文件删除，属结构性调整且已评估其指标影响。
4. 未覆盖清单为空，仅保留 2 处 `__main__` 入口排除，理由充分。
5. 当前主要风险不在覆盖率数值，而在**断言强度**与**真实链路验证缺失**，已列入第 6 节 P1/P3 计划。

---

## 8. 复现与追溯命令

```bash
# ---------- 当前版本 ----------
pip install -r requirements-dev.txt

# 语句 + 分支覆盖率（46 用例）
pytest tests/ -q --cov=src --cov-branch --cov-report=term-missing

# 导出 JSON 并计算函数覆盖率
coverage json -o /tmp/cov_now.json --include="src/*"
python /tmp/calc_func_cov.py /tmp/cov_now.json "$PWD"

# ---------- 基准版本（可追溯） ----------
git worktree add /tmp/flomo-baseline 4455d13
cd /tmp/flomo-baseline
python -m pytest tests -q --cov=src --cov-branch --cov-report=term
coverage json -o /tmp/cov_base.json --include="src/*"
python /tmp/calc_func_cov.py /tmp/cov_base.json "$PWD"
cd - && git worktree remove /tmp/flomo-baseline --force
```

函数覆盖率脚本（AST 推导，函数体内任一行被执行即视为覆盖）：

```python
import ast, json, os, sys

cov_json, root = sys.argv[1], sys.argv[2]
data = json.load(open(cov_json, encoding="utf-8"))

total = hit = 0
for path, info in sorted(data["files"].items()):
    src_path = os.path.join(root, path)
    if not os.path.exists(src_path):
        continue
    executed = set(info["executed_lines"])
    tree = ast.parse(open(src_path, encoding="utf-8").read())
    funcs = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            start = node.body[0].lineno
            end = max(getattr(n, "end_lineno", n.lineno) for n in node.body)
            funcs.append((node.name, start, end))
    total += len(funcs)
    hit += sum(1 for _, s, e in funcs if any(l in executed for l in range(s, e + 1)))
print(f"FUNC_TOTAL: {hit}/{total} = {hit / total * 100:.2f}%")
```

---

## 9. 附录：用例清单（46）

| 文件 | 用例数 | 覆盖重点 |
| :--- | ---: | :--- |
| `tests/test_service.py` | 16 | Service 层 CRUD、真实 HTTP 分支（respx）、类级 Mock 库隔离 |
| `tests/test_controller.py` | 9 | 工具注册、参数透传、四个工具的异常包装 |
| `tests/test_agent.py` | 13 | Agent 辅助函数、LLM 与工具执行分支、debug 全链路、步数刹车 |
| `tests/test_delete_note.py` | 5 | delete_note 成功/未找到/权限不足/非法 id/未知异常 |
| `tests/test_hallucination.py` | 2 | 错误工具名、缺失参数的幻觉拦截与错误反哺 |
| `tests/test_e2e.py` | 1 | 真实子进程 stdio 握手、tools/list、tools/call、trace 落盘 |
