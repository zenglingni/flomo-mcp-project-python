# 交付总结：flomo-MCP 用例测试平台（Web 端 MVP）

- 日期：2026-12-22
- 状态：MVP 全部完成并验证，代码已提交（推送状态见 §7）
- 关联文档：[PRD](../PRD-test-platform.md) · [开发计划](../DEV-PLAN-test-platform.md) · [执行入口 spec](../specs/test-platform/spec.md) · [真实模式 spec](../specs/real-agent-mode/spec.md) · [UI 初稿](../ui-prototype/index.html)

> 本文是交付总结与使用索引，**不作验收依据**；验收以 specs/ 中的证据表为准。

---

## 1. 交付范围

只做 3 个核心模块 + 1 个后续追加的真实模式增强：

| 模块 | 页面 | 能力 |
|---|---|---|
| 用例管理 | `/cases` `/cases/new` `/cases/{id}/edit` | 搜索、筛选、分页、新建、编辑、删除（历史留存）、复制、启停 |
| 用例执行 | `/runs` + 行内/批量执行按钮 | 离线回放与真实模型双模式、串行队列、并发拦截、余额预检 |
| 结果查看 | `/runs/{id}` | 通过率、P0 门禁、逐条轨迹、期望/实际差异、失败建议、原始日志、MD/JSON 导出 |
| 辅助 | `/help` | 三步上手、FAQ、判定口径说明 |

明确不做：登录权限、定时调度、趋势图、语义打分（仍走仓库既有 DeepEval 链路）、移动端。

## 2. 架构

新增 `test_platform/`，**仓库既有代码零改动**，业务全部复用：

```text
浏览器 ──HTTP──▶ FastAPI (app.py)
                   ├─ services/cases.py   → SQLite(test_cases)
                   ├─ services/runs.py    → SQLite(test_runs / run_results)
                   ├─ services/balance.py → DeepSeek /user/balance（60s 缓存）
                   └─ executor.Runner（串行队列）
                        └─ 子进程 python -m test_platform.worker（NDJSON 协议）
                             ├─ offline：ReplayLLM 固定决策（可复现）
                             └─ real   ：DeepSeek 自主决策（逐条重建 client）
                                  └─ src/agent_client → MCP stdio → src/server → src/flomo
```

关键取舍：

- **子进程而非线程**执行用例：`run_agent` 改全局 `llm_client`、往 stdout `print`、内部 `asyncio.run`，线程方案会污染服务日志且并发串台。
- **串行队列**：单实例单用户，用串行换零竞态；并发提交返回 409。
- **Jinja2 服务端渲染 + 原生 JS**：无 npm、无构建，测试人员零环境成本。
- **详情页实时重算差异**：判定口径调整后历史详情自动按新口径展示，无需数据迁移。

## 3. 判定口径（当前版本）

1. 期望工具为空 → 实际必须一次工具都不调（严格，DE-08 类用例靠它兜底）。
2. 期望工具非空 → 期望序列必须是实际序列的**保序子序列**，且有最终回答。
3. 实际多出的调用：只读工具（`search_note` / `read_note`）记「多余·只读」**不判失败**；写/删（`write_note` / `delete_note`）仍判失败（安全底线）。
4. 不做参数级语义比对；语义质量请用 DeepEval 评测链路。

环境故障与用例失败严格区分：单条失败=未通过；**整批因环境问题没跑成=异常**（如 402），页面显示原因而非 0% 通过率。

## 4. 缺陷与修复清单（全部为开发联调中真实发现）

| # | 现象 | 根因 | 修复 |
|---|---|---|---|
| 1 | 404 走不到自定义页 | 只注册了 FastAPI 异常处理器，Starlette 抛的是自己的类型 | 注册基类 `StarletteHTTPException` |
| 2 | 执行超时后 run 永远 running | 异常只在队列线程外层捕获 | `run_once` 内兜底并把未完成行标 error |
| 3 | 列表页空白 | 服务层返回 `items`，模板遍历 `cases` | 视图显式映射，并加断言 |
| 4 | 失败原因露出 `missing` 英文代号 | 模板直接渲染内部 kind | 中文标签映射，导出仍保留机器字段 |
| 5 | 真实模式 0 步无回答，页面只说未通过 | agent 日志被重定向到 stderr 后丢弃；`agent_client` 吞异常返回 None | 日志落 `stdout` 字段；空回答升级为错误；402 映射为可行动文案 |
| 6 | 批量真实执行第 2 条起必失败 | `AsyncOpenAI` 连接池绑定已关闭的事件循环（`Event loop is closed`） | 每条用例前重建 client |
| 7 | 真实模型"先 read 再 delete"被判多余 | 判定要求工具序列完全相等 | 改为保序子序列 + 只读宽容（见 §3） |
| 8 | 有用例执行记录就删不掉 | 当初设计成"有引用禁止删除" | 允许删除，历史行保留，详情页左连接兜底「用例已删除」 |
| 9 | 11 条全 402 却显示 0% 未通过 | 环境故障与用例失败未分层 | 整批环境故障发 `fatal`，run 与行标「异常」 |
| 10 | **充值后仍被预检拦截，在线模式不可用** | `.env` 只在 `import src.agent_client` 时加载；服务父进程从不导入它 → 预检读到 `nokey` 一律拦截（worker 子进程自行加载，所以执行本身一直正常） | `create_app` 显式 `load_project_env()`（复用 `load_env_safely`）；`nokey` 也渲染可见徽标 |

## 5. 测试证据（最后一次提交前）

| 检查 | 命令 | 结果 |
|---|---|---|
| 静态检查 | `.venv/bin/python -m ruff check test_platform` | All checks passed |
| 平台套件 | `.venv/bin/python -m pytest test_platform/tests -q --cov=test_platform --cov-fail-under=80` | 93 passed，覆盖率 90.67% |
| 旧套件回归 | `.venv/bin/python -m pytest tests -q` | 104 passed, 1 skipped |
| 真实模式 E2E | 临时库跑 DE-01 / DE-07 / DE-10 | 3/3 passed（搜索、先读后删、自主重试各覆盖一种路径） |
| 注释覆盖 | AST 扫描 `test_platform` 生产代码 | 函数 docstring **86/86**，关键分支均有"为什么"注释 |

分层覆盖：模型/服务/判定为纯函数单测；执行器用假事件驱动状态机；`worker` 子进程覆盖率无法被父进程采集，用父进程单测 + 真实子进程 E2E 双覆盖，未使用任何豁免注释美化数字。

## 6. 使用手册

```bash
# 启动（默认仅本机回环；对外暴露需显式 --allow-public）
.venv/bin/python -m test_platform --port 8080

# 只跑平台测试 / 慢速真实子进程 E2E
.venv/bin/python -m pytest test_platform/tests -q
.venv/bin/python -m pytest test_platform/tests -q -m slow
```

- **离线（回放）**：默认模式，结果可复现、零 token 成本，适合回归与功能验证。
- **真实模型**：列表页下拉切换；页头显示余额徽标，余额不足/未配 Key 会被预检直接取消；模型自主决策，只读探索不判失败。
- **用例写法**：内容与关键词用「」包裹，ID 用数字。示例：`搜索「MCP」的笔记`、`写入「今天完成了评测接入」`、`删除 ID 为 2 的笔记`。不带「」时 Agent 会反问而不是执行。
- **导出**：结果页右上「导出报告」，JSON 面向机器对比，Markdown 面向人读。

## 7. 遗留事项与建议

| 事项 | 状态 | 建议 |
|---|---|---|
| 远程推送 | 本地 5 个提交；SSH `ssh.github.com:443` 不通，HTTPS 推送曾后台超时 | 确认本机 GitHub 凭据/代理后重推，必要时改用 HTTPS remote |
| CI 接入 | 未接入 | 新增独立 workflow，仅装 `test_platform/requirements.txt` + 主依赖即可跑平台套件 |
| 根目录 `pytest` 收集冲突 | 既有问题（`tests/` 与 `langchain-implementation/tests/` 的 `flomo` 模块互相遮蔽） | 独立改动：为子项目测试加包隔离或调整 pytest 配置 |
| 参数级/语义判定 | 不在 MVP | 需要时接 DeepEval，不建议在平台内自造 LLM 评分 |
| 余额预检超时 | 2s 超时、60s 缓存 | 若页面感知明显，可改为后台周期刷新 |
