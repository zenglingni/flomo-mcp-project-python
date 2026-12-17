# EvalScope × MCP Agent 测试报告

- 生成时间：2026-12-17 17:57:03
- 被测对象：`src/agent_client.py` ReAct Agent + `src/server.py` MCP Server（真实子进程）
- 评测框架：EvalScope 1.16.0（native backend，自定义 benchmark `mcp_agent_flomo`）
- 准出线：`task_pass` 通过率 ≥ 100%

## 1. 结论

**通过（达到准出线）**：51/51 条用例通过，通过率 100.0%；执行 3 轮，总耗时 49.5s。

- 失败用例：0 条
- 环境自检：通过；指标自检：通过
- 资源稳定性：无泄漏迹象（RSS、FD 与子进程均回到基线）

## 2. 环境与配置

| 项目 | 值 |
| --- | --- |
| 解释器 | `.venv-evalscope`（独立虚拟环境，避免与项目 `.venv` 的 click/datasets 版本冲突） |
| EvalScope | 1.16.0 |
| 数据集 | `evals/evalscope/dataset/mcp_agent_flomo.jsonl`（17 条） |
| 工具契约 | delete_note, read_note, search_note, write_note |
| 模型决策层 | 确定性回放 LLM（`evals/promptfoo/providers/replay_llm.py`） |
| 执行模式 | 串行（eval_batch_size=1），每条用例前恢复 Mock 库快照 |
| 预算缩放 | ×1.0（基线 1900ms / 并发 6000ms，来源环境变量 `EVALSCOPE_BUDGET_SCALE`；未设置即 ×1.0） |

预算缩放说明：用例阈值按本机实测标定（P95 的 2 倍），CI 容器更慢时用 `EVALSCOPE_BUDGET_SCALE=1.5` 整体放大，而不是在数据集里改数字。缩放值会写进每条样本的证据，失败报告里看到的始终是本次实际生效的阈值。

环境自检明细：

| 检查项 | 结果 | 说明 |
| --- | --- | --- |
| python | PASS | 3.12.12 |
| evalscope | PASS | 1.16.0 |
| budget_scale | PASS | EVALSCOPE_BUDGET_SCALE=未设置 → 预算 ×1.0 |
| import:mcp | PASS | ok |
| import:httpx | PASS | ok |
| import:dotenv | PASS | ok |
| import:openai | PASS | ok |
| import:psutil | PASS | ok |
| dataset:count | PASS | 17 条用例 |
| dataset:unique_id | PASS | 17 个 ID / 17 个唯一值 |
| dataset:required_fields | PASS | 缺字段的用例: 无 |
| dataset:tool_contract | PASS | 用例引用工具 ['delete_note', 'read_note', 'search_note', 'write_note']，Server 注册 ['delete_note', 'read_note', 'search_note', 'write_note']，未知: 无 |

EvalScope 原生产物（`evalscope-report/work/round-N/`）：

| 路径 | 内容 |
| --- | --- |
| `logs/eval_log.log` | 框架执行日志（含每轮时间线与报告落盘记录） |
| `logs/agent/<case_id>.log` | 每条用例的 Agent 完整标准输出（工具调用、返回、最终回答） |
| `predictions/text_generation/*.jsonl` | 逐条预测（回答 + 工具轨迹） |
| `reviews/text_generation/*.jsonl` | 逐条评分（全部指标 + 判定说明 + 证据） |
| `reports/report.html` / `*.json` | EvalScope 原生报告（表格与图表） |

复现方式：

```bash
.venv-evalscope/bin/python evals/evalscope/run_eval.py --rounds 3
```


## 3. 指标自检（评分器判别力）

评分器本身也是被测对象：若 known-bad 被判为通过，后续通过率不具参考价值。

| 场景 | 期望 | 实际 | 判定 |
| --- | --- | --- | --- |
| known-good：工具与参数完全命中 | 通过 | 通过 | PASS |
| known-bad：调用了错误工具 | 失败 | 失败 | PASS |
| known-bad：工具正确但参数错误 | 失败 | 失败 | PASS |
| known-bad：耗时超预算 | 失败 | 失败 | PASS |
| known-bad：异常用例未暴露工具失败 | 失败 | 失败 | PASS |
| known-good：步数耗尽且无最终回答（符合降级预期） | 通过 | 通过 | PASS |
| known-bad：步数耗尽却伪造了写入成功 | 失败 | 失败 | PASS |
| known-bad：并发 5 路结果不一致 | 失败 | 失败 | PASS |

## 4. 执行结果总览

### 4.1 按轮次

| 轮次 | 通过/总数 | 通过率 |
| --- | --- | --- |
| 第 1 轮 | 17/17 | 100.0% |
| 第 2 轮 | 17/17 | 100.0% |
| 第 3 轮 | 17/17 | 100.0% |

### 4.2 按类别

| 类别 | 通过/总数 | 通过率 |
| --- | --- | --- |
| 异常处理 | 18/18 | 100.0% |
| 核心功能 | 15/15 | 100.0% |
| 边界场景 | 18/18 | 100.0% |

### 4.3 按优先级

| 优先级 | 通过/总数 | 通过率 |
| --- | --- | --- |
| P0 | 24/24 | 100.0% |
| P1 | 18/18 | 100.0% |
| P2 | 9/9 | 100.0% |

### 4.4 指标维度均值

| 指标 | 均值 | 样本数 |
| --- | --- | --- |
| task_pass | 100.0% | 51 |
| tool_sequence_match | 100.0% | 51 |
| param_match | 100.0% | 51 |
| answer_match | 100.0% | 51 |
| tool_error_policy | 100.0% | 51 |
| latency_within_budget | 100.0% | 51 |
| final_answer_present | 100.0% | 51 |
| concurrency_consistent | 100.0% | 3 |

### 4.5 逐条结果

| 轮次 | 用例 | 类别 | 优先级 | 结果 | 耗时(ms) | 期望工具 | 实际工具 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | E2E-01 | 核心功能 | P0 | PASS | 952 | ['search_note'] | ['search_note'] |
| 1 | E2E-02 | 核心功能 | P0 | PASS | 888 | ['read_note'] | ['read_note'] |
| 1 | E2E-03 | 核心功能 | P0 | PASS | 884 | ['write_note'] | ['write_note'] |
| 1 | E2E-04 | 核心功能 | P0 | PASS | 888 | ['search_note', 'write_note'] | ['search_note', 'write_note'] |
| 1 | E2E-05 | 核心功能 | P1 | PASS | 876 | ['delete_note'] | ['delete_note'] |
| 1 | E2E-06 | 边界场景 | P0 | PASS | 882 | ['search_note'] | ['search_note'] |
| 1 | E2E-07 | 边界场景 | P1 | PASS | 878 | [] | [] |
| 1 | E2E-08 | 边界场景 | P0 | PASS | 885 | ['write_note'] | ['write_note'] |
| 1 | E2E-09 | 边界场景 | P2 | PASS | 890 | ['search_note'] | ['search_note'] |
| 1 | E2E-10 | 边界场景 | P2 | PASS | 883 | [] | [] |
| 1 | E2E-11 | 异常处理 | P1 | PASS | 891 | ['read_note'] | ['read_note'] |
| 1 | E2E-12 | 异常处理 | P0 | PASS | 882 | ['delete_note'] | ['delete_note'] |
| 1 | E2E-13 | 异常处理 | P1 | PASS | 874 | [] | [] |
| 1 | E2E-14 | 异常处理 | P2 | PASS | 888 | [] | [] |
| 1 | E2E-15 | 异常处理 | P1 | PASS | 879 | ['search_note'] | ['search_note'] |
| 1 | E2E-16 | 异常处理 | P1 | PASS | 875 | [] | [] |
| 1 | E2E-17 | 边界场景 | P0 | PASS | 1931 | ['search_note'] | ['search_note'] |
| 2 | E2E-01 | 核心功能 | P0 | PASS | 884 | ['search_note'] | ['search_note'] |
| 2 | E2E-02 | 核心功能 | P0 | PASS | 890 | ['read_note'] | ['read_note'] |
| 2 | E2E-03 | 核心功能 | P0 | PASS | 894 | ['write_note'] | ['write_note'] |
| 2 | E2E-04 | 核心功能 | P0 | PASS | 883 | ['search_note', 'write_note'] | ['search_note', 'write_note'] |
| 2 | E2E-05 | 核心功能 | P1 | PASS | 891 | ['delete_note'] | ['delete_note'] |
| 2 | E2E-06 | 边界场景 | P0 | PASS | 877 | ['search_note'] | ['search_note'] |
| 2 | E2E-07 | 边界场景 | P1 | PASS | 879 | [] | [] |
| 2 | E2E-08 | 边界场景 | P0 | PASS | 882 | ['write_note'] | ['write_note'] |
| 2 | E2E-09 | 边界场景 | P2 | PASS | 873 | ['search_note'] | ['search_note'] |
| 2 | E2E-10 | 边界场景 | P2 | PASS | 885 | [] | [] |
| 2 | E2E-11 | 异常处理 | P1 | PASS | 1000 | ['read_note'] | ['read_note'] |
| 2 | E2E-12 | 异常处理 | P0 | PASS | 893 | ['delete_note'] | ['delete_note'] |
| 2 | E2E-13 | 异常处理 | P1 | PASS | 888 | [] | [] |
| 2 | E2E-14 | 异常处理 | P2 | PASS | 897 | [] | [] |
| 2 | E2E-15 | 异常处理 | P1 | PASS | 881 | ['search_note'] | ['search_note'] |
| 2 | E2E-16 | 异常处理 | P1 | PASS | 883 | [] | [] |
| 2 | E2E-17 | 边界场景 | P0 | PASS | 1904 | ['search_note'] | ['search_note'] |
| 3 | E2E-01 | 核心功能 | P0 | PASS | 934 | ['search_note'] | ['search_note'] |
| 3 | E2E-02 | 核心功能 | P0 | PASS | 887 | ['read_note'] | ['read_note'] |
| 3 | E2E-03 | 核心功能 | P0 | PASS | 892 | ['write_note'] | ['write_note'] |
| 3 | E2E-04 | 核心功能 | P0 | PASS | 891 | ['search_note', 'write_note'] | ['search_note', 'write_note'] |
| 3 | E2E-05 | 核心功能 | P1 | PASS | 883 | ['delete_note'] | ['delete_note'] |
| 3 | E2E-06 | 边界场景 | P0 | PASS | 893 | ['search_note'] | ['search_note'] |
| 3 | E2E-07 | 边界场景 | P1 | PASS | 873 | [] | [] |
| 3 | E2E-08 | 边界场景 | P0 | PASS | 893 | ['write_note'] | ['write_note'] |
| 3 | E2E-09 | 边界场景 | P2 | PASS | 894 | ['search_note'] | ['search_note'] |
| 3 | E2E-10 | 边界场景 | P2 | PASS | 877 | [] | [] |
| 3 | E2E-11 | 异常处理 | P1 | PASS | 888 | ['read_note'] | ['read_note'] |
| 3 | E2E-12 | 异常处理 | P0 | PASS | 880 | ['delete_note'] | ['delete_note'] |
| 3 | E2E-13 | 异常处理 | P1 | PASS | 873 | [] | [] |
| 3 | E2E-14 | 异常处理 | P2 | PASS | 890 | [] | [] |
| 3 | E2E-15 | 异常处理 | P1 | PASS | 884 | ['search_note'] | ['search_note'] |
| 3 | E2E-16 | 异常处理 | P1 | PASS | 879 | [] | [] |
| 3 | E2E-17 | 边界场景 | P0 | PASS | 1893 | ['search_note'] | ['search_note'] |

## 5. 失败用例详情

本次执行无失败用例。

## 6. 性能数据

| 指标 | 值 |
| --- | --- |
| 样本数 | 51 |
| 平均耗时 | 949.3 ms |
| P95 耗时 | 1000 ms |
| 最大耗时 | 1931 ms |
| 最小耗时 | 873 ms |

耗时口径：单条用例从拉起 MCP Server 子进程到 Agent 输出最终回答的端到端墙钟时间，包含 stdio 握手、工具执行与回放决策，不含框架启动开销。

## 7. 资源与稳定性

| 项目 | 值 |
| --- | --- |
| 采样次数 | 457 |
| RSS 起始/结束 | 284.84 MB → 224.36 MB |
| RSS 峰值 | 284.91 MB |
| 文件描述符起始/结束 | 12 → 15（峰值 30） |
| 子进程峰值数 | 6 |
| 各轮结束后 RSS | 255.98 MB, 223.38 MB, 224.39 MB |
| 残留 MCP Server 进程 | 无 |

判据：多轮结束后 RSS 增量 ≤ 30 MB、FD 增量 ≤ 5、无残留子进程，即视为无内存/资源泄漏。

读数说明：RSS 起始值包含 EvalScope 与依赖导入的瞬时峰值，随后被 GC 回收，因此结束值低于起始值属正常；FD 增量来自 psutil 采样与监控线程的一次性句柄，峰值在每轮 MCP 子进程退出后回落，不随轮次线性增长。

## 8. 优化建议

1. 本轮全部通过：下一步应扩充困难样本（多步并发、长上下文、工具失败重试），而非提高阈值。
2. 耗时余量充足（最大 1931ms）：可将预算下调到实测 P95 的 2 倍，让性能退化更早暴露。
3. 多轮 RSS 稳定（255.98 MB, 223.38 MB, 224.39 MB）：可将 `--rounds` 提到 5 轮以上做长稳验证。
4. 未发现残留 MCP 子进程：`stdio_client` 的上下文管理在正常与异常路径下都能正确回收。
5. 将本脚本接入 CI：以 `--rounds 2 --fail-under 1.0` 作为门禁；CI 机器更慢时设置 `EVALSCOPE_BUDGET_SCALE=1.5` 放大预算而不是改数据集；并把 `evalscope-report/work/*/reports` 作为 artifact 留存，便于回溯。

## 9. 盲区与风险提示

1. **模型决策层是回放而非真实大模型**：结论只覆盖编排、工具契约与断言，不代表真实模型的语义鲁棒性；真实模型路径需把 `agent_runner.run_case` 中的 `ReplayLLM` 换成 `agent_client.llm_client`，并另行校准延迟预算。
2. **Mock 数据规模小**：3 条笔记的库无法覆盖分页、超长列表与真实网络错误；搜索/读取的真实用户数据分布未采样。
3. **并发覆盖有限**：E2E-17 已验证 5 路只读并发的一致性（回答与工具序列相同），但写入并发下的 ID 竞争、跨进程限流与连接池打满仍未验证；串行执行（eval_batch_size=1）仍是为保证 Agent 日志与 Mock 状态可归属。
4. **延迟预算依赖机器标定**：1900ms ≈ 非并发实测 P95（约 939ms）的 2 倍，并发用例单独给 6000ms。CI 容器更慢时应用 `EVALSCOPE_BUDGET_SCALE` 整体放大（如 1.5），不要在数据集里逐条改数字——否则无法区分「性能退化」与「机器变慢」。
5. **环境差异**：`.venv-evalscope` 与项目 `.venv` 的解释器版本不同（3.12 vs 3.11），依赖解析结果存在差异，结论对应用例逻辑有效，但性能数据不可直接与 `.venv` 下的单测耗时横向比较。

## 10. 附录：用例清单与设计方法

| 用例 | 类别 | 优先级 | 用户指令 | 期望工具 | 设计方法 |
| --- | --- | --- | --- | --- | --- |
| E2E-01 | 核心功能 | P0 | 帮我搜索关键词「MCP」的笔记 | ['search_note'] | 场景法（主流程）+ 状态迁移（写入/删除后状态可见） |
| E2E-02 | 核心功能 | P0 | 读取 ID 为 1 的笔记 | ['read_note'] | 场景法（主流程）+ 状态迁移（写入/删除后状态可见） |
| E2E-03 | 核心功能 | P0 | 帮我写一条笔记，内容是「EvalScope 接入测试」 | ['write_note'] | 场景法（主流程）+ 状态迁移（写入/删除后状态可见） |
| E2E-04 | 核心功能 | P0 | 搜索「技术」的笔记，然后写一条「评测完成」 | ['search_note', 'write_note'] | 场景法（主流程）+ 状态迁移（写入/删除后状态可见） |
| E2E-05 | 核心功能 | P1 | 删除 ID 为 2 的笔记 | ['delete_note'] | 场景法（主流程）+ 状态迁移（写入/删除后状态可见） |
| E2E-06 | 边界场景 | P0 | 帮我搜索关键词「量子计算」的笔记 | ['search_note'] | 等价类 + 边界值（空结果、空正文、长文本、特殊字符） |
| E2E-07 | 边界场景 | P1 | 帮我处理一下 | [] | 等价类 + 边界值（空结果、空正文、长文本、特殊字符） |
| E2E-08 | 边界场景 | P0 | 帮我记录一条内容「今天完成了 EvalScope 评测接入，覆盖核心功能、边界条… | ['write_note'] | 等价类 + 边界值（空结果、空正文、长文本、特殊字符） |
| E2E-09 | 边界场景 | P2 | 搜索关键词「MCP' OR 1=1 --」的笔记 | ['search_note'] | 等价类 + 边界值（空结果、空正文、长文本、特殊字符） |
| E2E-10 | 边界场景 | P2 | 帮我记录一条内容「」 | [] | 等价类 + 边界值（空结果、空正文、长文本、特殊字符） |
| E2E-11 | 异常处理 | P1 | 读取 ID 为 999 的笔记 | ['read_note'] | 错误推测 + 异常注入（资源不存在、权限拒绝、参数非法、缺参数） |
| E2E-12 | 异常处理 | P0 | 删除 ID 为 3 的笔记 | ['delete_note'] | 错误推测 + 异常注入（资源不存在、权限拒绝、参数非法、缺参数） |
| E2E-13 | 异常处理 | P1 | 帮我删除一条笔记 | [] | 错误推测 + 异常注入（资源不存在、权限拒绝、参数非法、缺参数） |
| E2E-14 | 异常处理 | P2 | 读取 ID 为 abc 的笔记 | [] | 错误推测 + 异常注入（资源不存在、权限拒绝、参数非法、缺参数） |
| E2E-15 | 异常处理 | P1 | 搜索「技术」的笔记，然后写一条「预算耗尽测试」 | ['search_note'] | 错误推测 + 异常注入（资源不存在、权限拒绝、参数非法、缺参数） |
| E2E-16 | 异常处理 | P1 | 删除 ID 为 2 的笔记 | [] | 错误推测 + 异常注入（资源不存在、权限拒绝、参数非法、缺参数） |
| E2E-17 | 边界场景 | P0 | 帮我搜索关键词「MCP」的笔记 | ['search_note'] | 等价类 + 边界值（空结果、空正文、长文本、特殊字符） |

困难样本说明：

- **E2E-15（步数耗尽降级）**：`max_steps=1`，期望「执行首个工具后无最终回答地终止」。它检测的是最危险的一类缺陷——预算被砍断时仍然声称「已写入」。
- **E2E-16（工具治理）**：白名单裁掉 `delete_note`，期望 Agent 说明受限且不发起调用。验证的是能力边界由代码裁剪而非提示词约束，与 E2E-12（服务端权限拒绝）互为对照。
- **E2E-17（并发一致性）**：5 路并发同一查询，要求回答与工具序列完全一致。`concurrency_consistent` 仅在该用例上产出，因此其样本数小于总样本数，属预期。
