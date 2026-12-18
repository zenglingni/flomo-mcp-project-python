# 工作日报 · 2026-12-18

**项目**：flomo-mcp-project-python
**成员**：zini
**主题**：Streamable HTTP 原生实现收敛、LangChain 版 SSE、LangSmith / Langfuse 两套可观测性工程落地

---

## 一、今日完成

### 1. Streamable HTTP 实现收敛为三文件（无状态 + 按工具分流）

- `streamable_http/` 仅保留 `server.py` / `client.py` / `flomo.py`（`flomo.py` 与 `src/flomo.py` 逐字节一致，测试守卫）。
- 服务端改为官方 `FastMCP(stateless_http=True)`，`@mcp.tool()` 直出 4 个工具，不保存会话、不下发 `mcp-session-id`。
- 按工具分流响应形态（因 SDK `json_response` 是 server 级配置，用两个无状态实例组合）：
  - `POST /mcp/stream`：`write_note` / `search_note` → SSE，`ctx.report_progress` 按需推送进度；
  - `POST /mcp/json`：`read_note` / `delete_note` → 一次性 `application/json`。
- 删除此前自定义的协议层、registry/bridge 与对应旧测试，避免两套实现并存。

### 2. LangChain 版独立实现（`langchain-implementation/`）

- 三文件：`server.py`（FastAPI + SSE，消费 `chain.astream_events(v2)` 映射进度/结果/错误）、`flomo.py`（`RunnableSequence` 写/搜链、`with_retry`、`StructuredTool`）、`client.py`（SSE 逐帧解析、聚合、截断流识别）。
- 新增 13 条功能用例，全部通过；不改动 `src/` 与 `streamable_http/`。

### 3. LangSmith 可观测性与 A/B 实验（`langsmith-observability/`）

- 接入层（配置/标签规范/本地 JSONL 兜底）、11 条 Dataset、4 项自定义评估器、A/B 执行器（local/cloud/auto）。
- 云端真实跑通两组 Experiment：
  - `flomo-A_direct-6b6326ae`：correctness / error_semantics / latency_budget 全 1.0；
  - `flomo-B_langchain_chain-00abd892`：前两项 1.0，latency_budget 0.9091（写链冷启动超 50ms 预算，本地同源尖峰 204ms）。
- 修复两个问题：`evaluate` 不支持 async 目标（改 `aevaluate`）、不同 SDK 版本 `evaluation_results` 结构差异。

### 4. Langfuse 可观测性工程（`langfuse-observability/`，Node/TS）

- 独立工程：`package.json` / `tsconfig` / `.env.example` / `.gitignore` + `src` / `examples` / `tests` 分层。
- 关键背景：该实例为 **Langfuse v4**，旧 `/api/public/ingestion` 观测写入已于 2026-11-16 下线（仅保留 score），因此迁移到 **`@langfuse/*` 6.2.0 + OpenTelemetry 0.208**，走 `POST /api/public/otel/v1/traces`（gzip + Basic Auth）。
- 能力：`runTrace / span / event / score / flush / shutdown / verifyConnection`；4 个业务场景（basic/nested/custom/error）；3 个可运行示例；CLI 退出码 0/1/2。
- 真实 Cloud 验证（US 区 `us.cloud.langfuse.com`）：
  - `verify` 返回 200；4 条 trace 的 span/event 树与 ERROR 状态、`response_quality` 评分均已入库；
  - 遇到并解决：密钥为 US 区但用 EU 地址导致 401（改 host 后恢复）。
- 测试 12 条（配置 7 + Mock OTLP 5），覆盖 `parentSpanId` 嵌套、自定义属性、ERROR 链路、评分请求体。

### 5. README 与提交

- 根 README 新增「LangChain 实现」「LangSmith 可观测性」「Langfuse 可观测性（Node/TS）」章节、功能特性与项目结构。
- 新工程 README 提供 8 步可复制测试步骤、区域/版本排查表、已知限制。

---

## 二、验证结果

| 项目 | 结果 |
| :--- | :--- |
| 原 Python 套件 | 113 passed / 1 skipped（skip 为 Windows DLL 平台限制） |
| `streamable_http` 用例 | 8 passed（工具契约与 stdio 一致、媒体类型、无状态、按需进度、错误分层） |
| `langchain-implementation` 用例 | 13 passed |
| `langsmith-observability` 用例 | 8 passed（离线） |
| `langfuse-observability` 用例 | 12 passed；typecheck 0 错误；build 成功 |
| 真实外部服务 | LangSmith 云端 Experiment 两组；Langfuse Cloud trace/score 复核通过 |
| 静态检查 | `ruff` 全绿（Python）；`tsc --noEmit` 通过（TS） |

---

## 三、提交记录

```
768e317 docs(readme): 补充 Langfuse 可观测性章节与目录结构
a719dc8 feat(langfuse-observability): 基于 Langfuse v6 + OTel 的可观测性工程与真实云端验证
cac9a25 docs(readme): 补充 LangChain 实现与 LangSmith 可观测性章节
3397a00 feat(langsmith-observability): 接入 LangSmith 可观测性与 A/B 实验平台
88a579f feat(langchain-implementation): 新增 LangChain 版 SSE 服务端/客户端/业务层
f0f03fd refactor(streamable-http): 无状态双端点原生实现，按工具分流 SSE/JSON
```

全部已推送 `origin/main`，工作区干净。

---

## 四、风险与遗留

1. **CI 覆盖缺口**：两个新目录的用例（13 + 12 条）不在 `pytest tests/` 收集范围，需单独加 Node/job 才能纳管门禁。
2. **密钥管理**：`langfuse-observability/.env` 含真实密钥（已 gitignore），建议后续统一走 CI Secret，必要时在控制台轮换。
3. **流量与容量结论缺失**：LangSmith 与 Langfuse 验证均为单轮小样本，不能作为容量/性能结论。
4. **协议侧盲区**：`v2/observations` 分页不稳定（翻页重复）；真实 flomo Webhook 链路仍未实测。
5. **依赖版本锁定**：Langfuse 6.2.0 + OTel 0.208 受 peer 区间限制，升级需回归。

---

## 五、明日建议

1. 为 `langchain-implementation` 与 `langfuse-observability` 增加独立 CI job（Node 22 + Python 子目录），纳入 lint/test 门禁。
2. 用真实 flomo Webhook 做一次端到端写入验证，补齐当前最大的未验证面。
3. LangSmith 增加多轮重复（`num_repetitions`）或扩大数据集，形成可用的性能基线。
4. 梳理两套观测工程（LangSmith / Langfuse）的定位边界，避免后续重复接入。
