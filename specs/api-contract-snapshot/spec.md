---
id: api-contract-snapshot
status: done           # 2026-12-22 完成；范围：仅进度+结果两接口，CI 只卡服务端 pytest
owner: zengzini
updated: 2026-12-22
sources:
  - PRD-test-platform.md §15.3（JSON 接口字段表）
  - specs/api-json/spec.md §2（接口范围）、§4（T2/T4 契约测试）
  - specs/android-client/spec.md §6（`current` 类型错配缺陷，2026-12-22）
---

# 接口契约快照（移动端依赖面）规格

## 1. 目标

移动端依赖的 **8 个 JSON 接口**（进度、结果、创建执行、执行记录、用例列表、用例详情、余额、健康检查除外）的响应**形状**（键路径集合 + 关键字段类型）被固定成可执行断言；服务端改动导致字段改名、增删或类型漂移时，`pytest` 必红，不再靠客户端撞线上才发现。

## 2. 范围

**做**

- 新增快照目录 `specs/api-json/samples/`，存 **8 份**可解码的真实样本（值固定，供两端测试直接读取）
  - `run_progress_running.json`：执行中，`current` 为对象、`pass_rate` 为 `null`
  - `run_progress_finished.json`：终态，`pass_rate` 为整数、`current` 为 `null`
  - `run_results.json`：结果详情（summary + 一条结果）
  - `run_create.json`：`POST /api/runs` 的 201 响应
  - `runs_list.json`：执行记录列表
  - `cases_list.json`：用例列表（只含 `input_preview`，不含完整 `input`）
  - `case_detail.json`：用例详情（含 `input` / `expected_output` / `max_steps`）
  - `balance.json`：模型余额
- 新增服务端契约测试 `test_platform/tests/test_contract_snapshot.py`
  - 用现有 `client` fixture 造出「有 running 行」的批次，断言 `current` 是 **object**、`pass_rate` 是 `null`
  - 终态批次断言 `pass_rate` 是 int、`current` 是 `null`
  - 8 个接口的实测响应**结构树**与 `samples/*.json` 的结构树逐层相等（忽略具体数值/字符串，只比键集合与类型）
- Android 单测与 iOS 单测改为**从同一份 samples 解码**，不再各写一份手抄 JSON

**不做**

- 不改 `python-ci.yml`：新测试放在 `test_platform/tests`，被既有 pytest 步骤自动带上；不新增 Android/iOS CI job
- 不改服务端任何返回逻辑（`test_platform/api.py`、`services/runs.py`、`app.py` 零改动）
- 不做自动更新快照（`--snapshot-update` 之类）：快照变了必须是人先确认服务端改动是有意的，再手改样本
- 不引入 `pytest-snapshot` / `syrupy` 等依赖（结构比对用 20 行纯函数即可，避免为一次性需求加依赖）
- 不覆盖 HTML 路由（`/`、`/runs/{id}` 等）与 `/api/runs/{id}/export`：不是移动端依赖面

## 3. 验收

| # | 验收项 | 判定方式（可直接执行） |
|---|---|---|
| A1 | 执行中批次 `current` 被断言为对象 | `.venv/bin/pytest test_platform/tests/test_contract_snapshot.py -q` 全绿；把 `services/runs.py` 的 `current` 改成字符串后该测试必红 |
| A2 | 未结束 `pass_rate` 必须是 `null` | 同上文件内断言 `body["pass_rate"] is None` |
| A3 | 8 个接口形状与快照一致 | 实测响应与 `samples/*.json` 的键路径集合完全相等；人为把 `input_preview` 改名后测试必红 |
| A4 | Android 从样本解码 | `cd android-client && bash Scripts/test.sh unit` → 63 passed，`ApiClientTest` 里不再有手抄的接口 JSON |
| A5 | iOS 从样本解码 | `cd ios-client && bash Scripts/test.sh unit` → `ContractSampleTests` 7 条全绿（`case_detail` 无对应模型，见偏差） |
| A6 | 服务端零改动 | `git status --porcelain` 中 `test_platform/api.py`、`test_platform/services/runs.py`、`test_platform/app.py` 不出现 |
| A7 | CI 无需改配置 | `python-ci.yml` 的 pytest 步骤会在 checkout 后读到 `specs/api-json/samples/`（路径在仓库内，天然可用） |

## 4. 任务

| T | 任务 | 改动文件 | 依赖 | 验收命令 |
|---|---|---|---|---|
| T1 | 建立 3 份样本（由真实服务端响应生成，值固定） | `specs/api-json/samples/run_progress_running.json`、`run_progress_finished.json`、`run_results.json` | — | `python3 -c "import json;[json.load(open(p)) for p in ...]"` 全部可解析 |
| T2 | 服务端契约快照测试 | `test_platform/tests/test_contract_snapshot.py` | T1 | `.venv/bin/pytest test_platform/tests/test_contract_snapshot.py -q` |
| T3 | Android 单测改读样本 | `android-client/app/build.gradle.kts`（test resources 指向 samples）、`app/src/test/.../core/ApiClientTest.kt` | T1 | `cd android-client && bash Scripts/test.sh unit` |
| T4 | iOS 单测改读样本 | `ios-client/Tests/ModelsTests.swift`（按 `#filePath` 上溯仓库根读样本） | T1 | `cd ios-client && bash Scripts/test.sh` |
| T5 | 补 5 份样本（列表/详情/创建/记录/余额） | `specs/api-json/samples/` 下 5 个新 json | T1 | 5 份文件均可用 `json.load` 解析 |
| T6 | 服务端结构断言扩到 8 接口 | `test_platform/tests/test_contract_snapshot.py` | T5 | `.venv/bin/pytest test_platform/tests/test_contract_snapshot.py -q` |
| T7 | 两端补 5 个接口的解码测试 | `android-client/app/src/test/.../ApiClientTest.kt`、`ios-client/Tests/ContractSampleTests.swift` | T5 | `bash Scripts/test.sh unit`（两端各一次） |

## 5. 证据

| 日期 | T | 命令 | 结果摘要 | 结论 |
|---|---|---|---|---|
| 2026-12-22 | T1 | `python3 /tmp/gen_samples.py`（对 `127.0.0.1:8090` 真实服务端） | run 58 执行中抓到 `current={'case_id': 'DE-02', 'name': '搜索未命中'}`；写出 3 份样本（325 / 255 / 1940 字节） | 通过 |
| 2026-12-22 | T2 | `.venv/bin/pytest test_platform/tests/test_contract_snapshot.py -q` | 7 passed（执行中 current 为对象 / 执行中结构比对 / 终态结构比对 / 结果结构比对 / 3 份样本合法且无重复 key） | 通过 |
| 2026-12-22 | T2 | 负向验证：样本加一个字段 | `test_progress_running_matches_snapshot` FAILED，diff 直接列出多余键 | 有效（证明快照真在比对） |
| 2026-12-22 | T2 | 负向验证：`services/runs.py` 把 `current` 改成字符串 | 2 条 FAILED，报错 `current 应为对象，实际 str`；随后已还原 | 有效（证明能挡住本次缺陷同类改动） |
| 2026-12-22 | T2 | `.venv/bin/pytest test_platform/tests -q --cov=test_platform --cov-fail-under=80` | 123 passed，覆盖率 90.99% | 通过 |
| 2026-12-22 | T3 | `cd android-client && bash Scripts/test.sh unit` | 58 passed（原 57 + 结果样本解码 1 条）；`current` 与终态两条改为读 samples | 通过 |
| 2026-12-22 | T3 | 负向验证：把样本里 `current` 改成字符串 | `执行中进度 current 是对象 能正常解析` FAILED；随后已还原 | 有效（证明 Android 读的确实是这份样本，不是缓存的副本） |
| 2026-12-22 | T4 | `cd ios-client && bash Scripts/test.sh unit` | 64 tests / 0 failures / 2 skipped，其中 `ContractSampleTests` 3 条全绿 | 通过 |
| 2026-12-22 | 门禁 | `.venv/bin/pytest tests/ deepeval_test/tests -q --cov=src --cov-fail-under=90` + `tests/check_trace.py test_trace.jsonl` | 旧套件 113 passed / 1 skipped；协议校验 `PASS` | 通过 |
| 2026-12-22 | A6 | `git diff --stat test_platform/` | 无输出（`api.py` / `services/runs.py` / `app.py` 零改动） | 通过 |
| 2026-12-22 | T5 | `python3 /tmp/gen_samples_more.py`（对真实服务端） | 新增 5 份样本：cases_list 680B / case_detail 371B / run_create 57B / runs_list 570B / balance 127B；`balance.state=ok` | 通过 |
| 2026-12-22 | T6 | `.venv/bin/pytest test_platform/tests/test_contract_snapshot.py -q` | 17 passed（8 接口各一条 + 关键类型断言 + 8 份样本合法性） | 通过 |
| 2026-12-22 | T6 | 失败记录：`test_runs_list_matches_snapshot` 首跑红 | `started_at` 在未开始时是 `null`、样本里是字符串，按"类型树"比对把正常数据判成漂移 | 结构比对改为**键路径集合**（不怕 nullable / 空列表），类型交给关键字段显式断言；详见偏差表 |
| 2026-12-22 | T6 | 负向验证：把样本 `input_preview` 改名 | `test_cases_list_matches_snapshot` FAILED，diff 直接列出多/少的键路径；随后已还原 | 有效 |
| 2026-12-22 | T7 | `cd android-client && bash Scripts/test.sh unit` | 63 passed（新增 5：列表 / 详情 / 记录 / 余额 / 创建执行） | 通过 |
| 2026-12-22 | T7 | `cd ios-client && bash Scripts/test.sh unit` | 68 tests / 0 failures / 2 skipped，`ContractSampleTests` 7 条全绿（新增 4） | 通过 |
| 2026-12-22 | 门禁 | `pytest test_platform/tests -q --cov=test_platform --cov-fail-under=80`、`check_trace.py`、旧套件 | 133 passed，覆盖率 91.19%；协议 `PASS`；旧套件 113 passed / 1 skipped | 通过 |---|
|  |  |  |  |  |

## 6. 偏差与决策

| 日期 | 原规格 | 实际做法 | 原因 |
|---|---|---|---|
| 2026-12-22 | 方案原话是"CI 里对运行中的服务端抓一次真实响应" | 用 `client` fixture（TestClient，走同一 FastAPI app 与同一 JSON 序列化路径）构造响应 | CI 里起 uvicorn 要额外管理端口与生命周期，失败模式更多；这里不涉及流式响应，TestClient 覆盖等价。真正跑着的服务端只用于 T1 生成样本 |
| 2026-12-22 | — | 样本只固定"结构"，不固定数值（`elapsed_ms`、`started_at` 会变） | 直接比全文会让快照随每次执行漂移，维护成本高且报警无意义；契约的本质是键与类型 |
| 2026-12-22 | T3 计划只改 `ApiClientTest.kt` | 另加 `app/build.gradle.kts` 的 `sourceSets.getByName("test").resources.srcDir("../../specs/api-json/samples")` | 样本在 JVM 单测的 classpath 外，必须挂成 test resources 才能 `getResource` 读取；否则只能在上游路径或手抄 JSON 之间二选一 |
| 2026-12-22 | T4 计划改 `ModelsTests.swift` | 新增 `Tests/ContractSampleTests.swift`，并改 `project.yml` 把 `../specs/api-json/samples` 打进测试 bundle | `ModelsTests` 已有 550 行、职责是列表模型；契约样本是独立关注点，混进去会让"哪条测试在验契约"变模糊。资源走 bundle 而非 `#filePath` 找宿主路径，换机器/换 CI 都不失效 |
| 2026-12-22 | — | 样本里的长字符串（`stdout` / `answer`）被截断到 80 字 | 原始 `stdout` 一条可上千字，全部入库会让样本变成大文件且无信息增量；截断只改长度不改类型，结构比对与两端解码都不受影响 |
| 2026-12-22 | 结构比对用"键集合 + 每个字段 JSON 类型" | 改为"键路径集合"，类型只在关键字段上显式断言 | 首跑就被现实打回：`started_at` 未开始时是 `null`、终态是字符串；`p0_failed_cases` 常态是空列表，无法从空列表得知元素类型。硬比类型会把正常数据判成漂移，久而久之没人信这个门禁。键路径集合能抓"字段改名/删除/嵌套变化"，关键类型（`current` 是 object、`pass_rate` 终态为 int、`blocks_execution` 是 bool）用显式断言兜住——两者叠加既稳又准 |
| 2026-12-22 | T7 计划两端各补 5 个接口解码 | iOS 只补 4 个：`case_detail` 无对应模型 | iOS 端 T1.4「用例详情页」已按用户决定放弃，`Models.swift` 里没有 `CaseDetail`。为了凑数新增一个没人用的模型属于反向工程，`case_detail` 的契约由服务端断言 + Android 解码覆盖 |
