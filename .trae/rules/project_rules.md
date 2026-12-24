# 项目规则：轻量 SDD（规范 → 编码 → 留痕）

本规则是本仓库**唯一常驻的开发流程约束**。它与项目既有硬约束（见 §6）叠加生效，冲突时以更严格者为准。

---

## 0. 唯一事实源（先消灭文档冗余）

**按内容类型定位**（一个产品一套，路径见下方产品清单）

| 内容 | 唯一位置 | 说明 |
|---|---|---|
| 需求范围 | `<product>/PRD.md` 或 `PRD-<product>.md` | 只写"做什么、验收口径" |
| 技术方案与任务 | `<product>/DEV-PLAN.md` 或 `DEV-PLAN-<product>.md` | 只写"怎么做、命令级验收" |
| 视觉与交互 | `<product>/ui-prototype/` 或 `ui-prototype/` | 视觉冲突以它为准 |
| 本次要做什么 | `specs/<feature>/spec.md` | 一功能一文件，**执行入口** |
| 设计推导过程 | `notes/` | 只增不改，不作验收依据 |

**当前产品清单**（新产品一律建 `<product>/` 目录，三件套放同目录；已存在产品保持原位不迁移，避免为统一制造无意义 diff）

| 产品 | PRD | DEV-PLAN | 视觉 | spec |
|---|---|---|---|---|
| MCP 主链路 | — | — | — | `specs/real-agent-mode/`、`specs/api-json/`、`specs/api-contract-snapshot/` |
| test-platform | `PRD-test-platform.md` | `DEV-PLAN-test-platform.md` | `ui-prototype/index.html` | `specs/test-platform/` |
| ios-client | `PRD-ios-client.md` | `DEV-PLAN-ios-client.md` | `ui-prototype/ios/` | `specs/ios-client/` |
| android-client | `android-client/PRD-android-client.md` | `android-client/DEV-PLAN-android-client.md` | `android-client/UI-DESIGN-android-client.md` | `specs/android-client/` |
| alumni-miniapp | `alumni-miniapp/PRD.md` | `alumni-miniapp/DEV-PLAN.md` | `alumni-miniapp/ui-prototype/index.html` | `specs/alumni-miniapp/` |

禁止：新建第二份 PRD、第二份开发计划、功能级"设计文档"、会议纪要式 MD。需要补充说明时，**改已有文件**，不新建。新产品上线文档时，必须同步补上表的"产品清单"一行。

---

## 1. 何时必须先写 spec

**触发（满足任一条即必须写）**

- 新增目录、模块、服务、脚本入口
- 一次改动跨 ≥ 2 个文件，或 ≥ 20 行有效代码
- 引入或升级依赖
- 改数据模型、协议格式、路由、CI 配置
- 改动会影响他人使用方式（命令、接口、页面）

**豁免（可直接改，无需 spec）**

- 错别字、注释、格式化
- 单文件 < 20 行且不改变行为的修复
- 回滚上一次提交

**一句话判据**：如果做完之后需要向别人解释"这东西是什么"，就先写 spec。

---

## 2. 三阶段流程与出口条件

| 阶段 | 做什么 | 出口条件（不满足不进入下一阶段） |
|---|---|---|
| **S1 SPEC** | 复制 `specs/_template/spec.md`，填 §1–§4 | 用户确认范围与验收；`status: ready` |
| **S2 BUILD** | 按任务表逐条实现，**一次只做一个 T** | 该 T 的验收命令在本机跑通；证据表追加一行 |
| **S3 PROVE** | 跑回归 + 可用性检查 | 证据齐全；`status: done`；提交 |

`status` 取值：`draft`（在写）→ `ready`（待开工）→ `doing` → `done` / `dropped`。状态变化必须改 front-matter，不允许只在聊天里说。

---

## 3. spec 最小结构（6 块，缺一不可）

1. **front-matter**：`id`、`status`、`owner`、`sources`（引用 PRD/DEV-PLAN 的章节号，不复制内容）
2. **目标**：一句话，可判定真假
3. **范围**：包含项 + **不做项**（不做项必须有，否则范围等于没定）
4. **验收**：必须可执行——命令、URL、页面路径、断言值
5. **任务**：`T` 编号 + 改动文件 + 依赖 + 该任务的验收命令
6. **证据**：命令、结果摘要、日期；**偏差**：与规格不一致处及原因

超过一页纸就说明范围没切干净，回去砍。

---

## 4. 留痕规则

1. 每完成一个 T，**立即**在证据表追加一行；禁止事后批量补写（补写等于伪造）。
2. 失败也算痕迹：写"失败 + 原因 + 处理"，不要只留成功记录。
3. 提交信息格式：`spec(test-platform): T2.1 执行器子进程 NDJSON`。
4. 一次提交对应一个 T，提交正文附 `specs/test-platform/spec.md` 路径。
5. 需求变了：先改 spec（含更新范围与验收），再改代码；不接受"代码已改，spec 补一下"。

---

## 5. 硬门禁（违反即回退，无例外）

| # | 门禁 | 判定方式 |
|---|---|---|
| G1 | 触发条件内无 spec 不动代码 | 看 `specs/` 是否存在且 `status ≥ ready` |
| G2 | 不做 spec 范围外的事 | 提交 diff 与 spec 任务表逐条对照 |
| G3 | 不改既有代码与配置 | `git status --porcelain` 只应出现 `??`/`A` |
| G4 | 不引入 spec 未列明的依赖 | 对照 `test_platform/requirements.txt` 与 spec |
| G5 | 证据表为空不得标 `done` | 人查 |
| G6 | 测试未绿不得提交 | 见 §7 命令 |

---

## 6. 与既有硬约束的关系（引用，不复制）

以下约束已写在仓库既有文件中，本规则**不复述内容**，只在冲突时优先：

- 工具统一走 `get_client()` 地址校验、异常必须 `raise ... from e`、L1–L5 五层测试、覆盖率 90%、新增模块零改动 → 见 `.trae-cn` 项目记忆与 `PRD-test-platform.md` §9–§10
- 任务粒度与命令级验收 → 见 `DEV-PLAN-test-platform.md` §3、§13
- 视觉令牌与组件 → 见 `ui-prototype/index.html` 的"标注"画板

---

## 7. 每阶段必跑的命令（门禁的自动化部分）

```bash
# 1) 只动了新文件？（G3）
git status --porcelain | grep -v '^?? ' && echo "❌ 有已跟踪文件被改" || echo "✅"

# 2) 静态检查
.venv/bin/ruff check test_platform

# 3) 新模块测试
.venv/bin/pytest test_platform/tests -q --cov=test_platform --cov-fail-under=80

# 4) 旧套件回归（必须与 CI 同款）
.venv/bin/pytest tests/ deepeval_test/tests -q --cov=src --cov-fail-under=90

# 5) 协议 trace 校验
.venv/bin/python tests/check_trace.py test_trace.jsonl
```

以上任一条失败：**不提交、不标 done**，把失败写进证据表再修。

---

## 8. 评审五问（提交前自答，不写进文档）

1. 这次改动能对应到 spec 里的哪个 T？对不上就是范围外。
2. 验收命令我跑过几次？换台机器能不能复现？
3. 失败路径有没有验证（空输入、超时、并发）？
4. 有没有为了"以后可能用到"而加的抽象？去掉它会不会更简单？
5. 如果明天换人接手，他只看 spec + git log 能不能继续？

---

## 9. 目录约定

```text
specs/
├── _template/spec.md          # 模板，不要改它的结构
└── <feature>/spec.md          # 一个功能一个文件，不建子任务文件
```

- feature 名用小写连字符，与分支名一致（`test-platform` ↔ `feat/test-platform`）。
- 一个 spec 只覆盖一个可独立验收的功能。跨功能的用台账式清单管理，不塞进同一个 spec。
- spec 完成后**不删除**，作为该功能的验收证据长期保留。
