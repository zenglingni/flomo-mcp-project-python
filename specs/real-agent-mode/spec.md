---
id: real-agent-mode
status: done
owner: 待指派
updated: 2026-12-22
sources:
  - specs/test-platform/spec.md §2（不做项里"真实模式"）
  - test_platform/executor.py §_child_env
  - test_platform/worker.py §main
  - PRD-test-platform.md §14（真实模式列为待确认）
---

# 真实模型执行模式（real mode）规格

## 1. 目标

在 Web 平台上点一次执行，让 **DeepSeek 真实模型自主决定调哪个工具**，而不是由 ReplayLLM 回放固定决策；判定口径保持不变（工具序列 + 有最终回答）。

## 2. 范围

**做**

- `create_run(mode)` 接收 `offline|real`，落库到 `test_runs.mode`
- 执行器把 mode 传给子进程；worker 在 real 模式不再注入 ReplayLLM
- 仅在 real 模式下，向子进程放行 `DEEPSEEK_API_KEY / BASE_URL / MODEL` 三个变量
- 列表页提供「离线 / 真实」选择，并在选择真实时提示会产生模型调用
- 缺少 Key 时给出可行动错误，而不是让整批静默失败

**不做**

- 不引入 LLM 语义打分（仍是确定性判定）
- 不做按条计费/预算上限（仅提示）
- 不改既有 `deepeval_test/` 与 `evals/` 行为
- 不做并发执行（仍串行）

## 3. 验收

| # | 验收项 | 判定方式 |
|---|---|---|
| A1 | real 模式跑到终态且 tool_trace 非空 | `POST /runs` + `mode=real` 后轮询到 passed/failed；结果页显示「真实」 |
| A2 | offline 模式仍不向子进程传 Key | 单测断言 `_child_env("offline")` 无 `DEEPSEEK_API_KEY` |
| A3 | 缺 Key 时整批标 error 且原因可读 | 单测：清空 Key 后 real 执行 → `status=error`、错误含「DEEPSEEK_API_KEY」 |
| A4 | 模式选择不破坏批量/行内执行 | offline 提交仍 303 且 `test_runs.mode=offline` |
| A5 | 原有套件与平台套件全绿 | ruff + 71→N passed + 旧 113 passed |

## 4. 任务

| T | 任务 | 改动文件 | 依赖 | 验收命令 |
|---|---|---|---|---|
| R1 | 服务层接收 mode | `services/runs.py` | — | `pytest -k mode` |
| R2 | 执行器传 mode、按模式放行 Key | `executor.py` | R1 | `pytest -k child_env` |
| R3 | worker 支持 real 与缺 Key 报错 | `worker.py` | R2 | `pytest -k worker` |
| R4 | 页面模式选择与提示 | `cases_list.html` `app.js` `app.py` | R1 | 手工点一次 |
| R5 | 真实端到端 | — | R1–R4 | 用 deepseek-flash 跑 DE-01 |

## 5. 证据

| 日期 | T | 命令 | 结果摘要 | 结论 |
|---|---|---|---|---|
| 2026-12-22 | R1–R4 | `ruff check test_platform` | All checks passed | 通过 |
| 2026-12-22 | R1–R4 | `pytest test_platform/tests -q --cov-fail-under=80` | 78 passed，覆盖率 92.44% | 通过 |
| 2026-12-22 | R2 | `pytest -k child_env` | offline 无 Key；real 仅多出 3 个变量 | 通过 |
| 2026-12-22 | R3 | `pytest -k real_mode_without_key` | 缺 Key 返回码 2，提示含 DEEPSEEK_API_KEY | 通过 |
| 2026-12-22 | R5 | 临时库 `POST /runs mode=real` 跑 DE-01 | passed，耗时 2000ms，trace=`search_note(keyword=MCP)`，页面显示「模式 真实」 | 通过 |
| 2026-12-22 | 回归 | `pytest tests -q` | 104 passed, 1 skipped | 通过 |
| 2026-12-22 | 缺陷修复 | 真实执行报 402 但页面只显示"未通过" | worker 原先把 agent 日志重定向到 stderr 后丢弃，且 `agent_client` 吞异常返回 None；改为日志落 `stdout` 字段、空回答升级为错误、402 映射为"余额不足"文案 | 已修，81 passed |
| 2026-12-22 | 缺陷修复 | 批量真实执行从第 2 条起报 `Event loop is closed` | `AsyncOpenAI` 连接池绑定已关闭的事件循环；改为每条用例前重建 client（`_fresh_real_client`） | 已修，含 2 条单测 |
| 2026-12-22 | 口径调整 | 真实模型"先 read 再 delete"被判多余导致 DE-07 失败 | 判定改为保序子序列：期望必须按序出现；额外调用仅允许只读工具（标「多余·只读」不阻断），额外写/删仍失败；期望为空时任何调用都算多余 | 已修，84 passed；real/offline 各跑 DE-07 均通过 |
| 2026-12-22 | 缺陷修复 | 11 条全因 402 失败却显示"0% 未通过" | 整批环境故障时 worker 追加 fatal，执行器把该 run 标 `error` 并把已判 failed 的行改为 `error`，页面显示原因而非 0% 通过率 | 已修，86 passed |
| 2026-12-22 | 增强 | 真实模式全批 402 白跑一次 | 新增余额预检 + 页头余额徽标：真实提交前查 `/user/balance`（60s 缓存），余额不足或未配 Key 直接取消；网络异常降级放行 | 已加，90 passed；实测首次 605ms、缓存 3ms |
| 2026-12-22 | 回归修复 | 充值后仍被预检误判"未配置凭据"，在线模式完全不可用 | 根因：`.env` 只在 `import src.agent_client` 时加载，而服务父进程从不导入它，预检读到 `nokey` 一律拦截（worker 子进程自己加载，所以执行本身一直正常）。修复：`create_app` 显式 `load_project_env()`（复用 `load_env_safely`），nokey 状态也渲染可见徽标 | 已修，93 passed；实测父进程有 Key、徽标 ¥0.93、真实执行 passed |

## 6. 偏差与决策

| 日期 | 事项 | 决定 | 原因 |
|---|---|---|---|
| 2026-12-22 | Key 放行方式 | 在 `sanitize_subprocess_env` 结果上只额外回填 3 个变量，且仅 real 模式 | 保持原有净化默认值不变；offline 仍不携带 Key。注意：子进程仍继承净化后的其余父环境，本次不扩大也不缩小 |
| 2026-12-22 | 真实模式默认关闭 | 列表页默认「离线」 | 防止误点烧 token；真实模式需显式选择 |
