---
id: alumni-miniapp
status: doing          # draft | ready | doing | done | dropped
owner: 待指派
updated: 2026-12-23
sources:
  - alumni-miniapp/PRD.md §4（功能范围与优先级）、§8（指标口径）、§9（里程碑）、§10（风险）
  - alumni-miniapp/ui-prototype/index.html（设计令牌 B1 / 组件 B2 / 页面 P1–P8 / 标注 B3，视觉冲突以它为准）
  - 2026-12-23 grilling 共识三轮盘问结论（见 §6 决策记录）
  - 微信开放文档：小程序服务类目 / msgSecCheck 内容安全（合规依据见 §6）
---

# 湖南大学同校职业圈小程序（MVP）规格

## 1. 目标

湖南大学 2013–2015 毕业届的实名校友，能在小程序内完成「认证身份 → 浏览同校职业信息 → 联系发帖人拿内推」闭环；上线 3 个月时，单校次留 ≥ 30%、周活 ≥ 120、认证用户 ≥ 200。

## 2. 范围

**做**

- 新增产品根目录 `alumni-miniapp/`：`PRD.md`（需求范围）+ `ui-prototype/index.html`（视觉唯一事实源，先于代码定稿）+ `alumni_miniapp/`（FastAPI 后端，包名 alumni_miniapp，SQLite/PostgreSQL 双支持，MVP 先用 SQLite）+ `miniprogram/`（小程序端）
- 认证：邀请码校验 → 毕业证/学位证照片上传 → 人工审核（管理页）→ 落库「学校 / 院系 / 毕业届 / 核验时间」结论，**原图 24 小时内物理删除**
- 内容流：单一时间序「学校圈」（发帖 / 评论 / 点赞），不分区
- 内容安全：发帖与评论同步调用 `msgSecCheck`（开发期 mock，上线切真实接口），命中即 422 且不入库；新用户**前 3 条内容先审后发**
- 内推：认证用户可发岗位卡片；联系方式不进正文，只允许「岗位维度一次性私信」，同岗位二次私信 429
- 举报与拉黑：举报分级（垃圾广告 / 人身攻击 / 泄露隐私）、拉黑后双向不可见、24h 处置时限字段
- 敏感信息合规：认证页单独同意留痕、账号注销与数据删除接口、帖子逻辑删除后服务端保留 6 个月
- 新增 `alumni-miniapp/alumni_miniapp/tests/`：单元 + 接口测试，覆盖率 ≥ 80%
- 小程序端源码 `alumni-miniapp/miniprogram/`（页面：认证、信息流、发帖、岗位、举报）

**不做**

- 跨校信息流、开放私信（仅岗位维度一次性私信）、投递系统与简历解析、多板块分区、算法推荐（时间序）、图片视频以外富媒体、付费会员与企业付费岗位（仅预留字段）、原生 App、iOS/Android 客户端
- 接入学信网官方核验 API（无对第三方公开接口，见 §6）
- 改动任何既有文件：`src/` `tests/` `deepeval_test/` `evals/` `test_platform/` `ios-client/` `android-client/` 及现有 CI workflow 均零改动
- 二期内容：微信学生身份验证、扩池到 1500 的运营动作（运营侧并行，不进本 spec 验收）

## 3. 验收

| # | 验收项 | 判定方式（可直接执行） |
|---|---|---|
| A1 | 空壳可启动 | `cd alumni-miniapp && ../.venv/bin/python -m alumni_miniapp --port 8090 &`；`curl -s localhost:8090/healthz` 返回 `{"status":"ok"}` |
| A2 | 认证闭环 | `.venv/bin/pytest alumni-miniapp/alumni_miniapp/tests -q -k auth` 全绿；未审核用户 `POST /api/posts` 返回 403 |
| A3 | 原图 24h 删除 | 单测注入 `now+25h` 调清理任务，断言证件文件不存在、认证结论行仍在 |
| A4 | 内容安全拦截 | 命中 mock 违规词发帖返回 422，`sqlite3 alumni-miniapp/alumni_miniapp.db "select count(*) from posts"` 计数不变 |
| A5 | 新用户前 3 条先审后发 | 单测：第 1–3 条 `status=pending`，第 4 条 `status=published` |
| A6 | 内推私信限一次 | 同岗位第 2 次 `POST /api/referrals/{id}/dm` 返回 429；非岗位维度私信返回 403 |
| A7 | 举报与拉黑生效 | 举报落库含 `level` 与 `dispose_due_at`；拉黑后双方 `GET /api/feed` 互不出现 |
| A8 | 注销与删除 | `POST /api/account/delete` 后该用户 `GET /api/feed` 返回 401，其帖子对他人不可见 |
| A9 | 质量门禁 | `.venv/bin/ruff check alumni-miniapp` 零告警；`.venv/bin/pytest alumni-miniapp/alumni_miniapp/tests -q --cov=alumni_miniapp --cov-fail-under=80` 通过 |
| A10 | 旧链路零影响 | `.venv/bin/pytest tests/ deepeval_test/tests -q --cov=src --cov-fail-under=90` 通过；`git status --porcelain` 中已跟踪文件无改动 |

## 4. 任务

| T | 任务 | 改动文件 | 依赖 | 验收命令 |
|---|---|---|---|---|
| T0 | 主体与资质（非代码，人工） | — | — | 营业执照 + ICP 备案号 + 小程序类目审核通过截图（人查） |
| T1 | 后端骨架与配置 | `alumni-miniapp/alumni_miniapp/__init__.py` `__main__.py` `app.py` `config.py` | T0 可并行 | `curl -s localhost:8090/healthz` |
| T2 | 数据模型与建表 | `alumni-miniapp/alumni_miniapp/models.py` `db.py` | T1 | `pytest -q -k models` |
| T3 | 邀请码与认证上传 | `alumni-miniapp/alumni_miniapp/auth.py` `storage.py` | T2 | `pytest -q -k auth` |
| T4 | 人工审核与 24h 清理 | `alumni-miniapp/alumni_miniapp/admin.py` `tasks.py` | T3 | `pytest -q -k "review or purge"` |
| T5 | 信息流与内容安全 | `alumni-miniapp/alumni_miniapp/feed.py` `moderation.py` | T2 | `pytest -q -k "feed or moderation"` |
| T6 | 内推岗位与一次性私信 | `alumni-miniapp/alumni_miniapp/referral.py` | T5 | `pytest -q -k referral` |
| T7 | 举报拉黑与处置时限 | `alumni-miniapp/alumni_miniapp/report.py` | T5 | `pytest -q -k report` |
| T8 | 注销与数据删除 | `alumni-miniapp/alumni_miniapp/account.py` | T3 | `pytest -q -k account` |
| T9 | 小程序端页面与联调 | `alumni-miniapp/miniprogram/**` | T5 T6 | 真机走通「认证 → 发帖 → 看岗位 → 发一次私信」；逐条对照 `ui-prototype/index.html` B3 标注 |
| T10 | 全量回归与证据归档 | — | T1–T9 | A9 + A10 两条命令 |

## 5. 证据

| 日期 | T | 命令 | 结果摘要 | 结论 |
|---|---|---|---|---|
| 2026-12-23 | T1 | `.venv/bin/pytest alumni-miniapp/alumni_miniapp/tests -q -k health`；`cd alumni-miniapp && ../.venv/bin/python -m alumni_miniapp --port 8091` + `curl -s localhost:8091/healthz` | 7 passed；返回 `{"status":"ok","db":".../alumni_miniapp/alumni_miniapp.db","moderation":"mock"}`；`ruff check alumni-miniapp` 零告警。端口改 8091 见 §6 偏差 | 通过 |
| 2026-12-23 | T2 | `.venv/bin/pytest alumni-miniapp/alumni_miniapp/tests -q -k "models or health"`；`ruff check alumni-miniapp` | 22 passed（建表幂等、WAL/busy_timeout、种子幂等、grad_year/正文/私信长度越界被拒）；ruff 零告警 | 通过 |
| 2026-12-23 | T3 | `.venv/bin/pytest alumni-miniapp/alumni_miniapp/tests -q -k auth --cov=alumni_miniapp` | 24 passed；auth.py 覆盖 96%、storage.py 100%，全局 96%。`POST /api/posts` 的 403 断言由 T5 路由落地后补，本阶段以 `require_verified` 单测覆盖同一规则 | 通过 |
| 2026-12-23 | T4 | `.venv/bin/pytest alumni-miniapp/alumni_miniapp/tests -q -k "review or purge"`；全量 `--cov=alumni_miniapp` | 19 passed；全量 65 passed、总覆盖 97%。A3 断言成立：注入 now+25h 后原图文件不存在、`verifications` 行仍在且 `cert_path` 置空 | 通过 |
| 2026-12-23 | T5 | `.venv/bin/pytest alumni-miniapp/alumni_miniapp/tests -q -k "feed or moderation"`；全量 `--cov=alumni_miniapp` | 25 passed；全量 89 passed、总覆盖 97%。A4 成立（违规词 422 且 `posts` 计数不变）、A5 成立（第 1–3 条 pending、第 4 条 published）、A2 的 403 断言补齐 | 通过 |
| 2026-12-23 | T6 | `.venv/bin/pytest alumni-miniapp/alumni_miniapp/tests -q -k referral`；全量 `--cov=alumni_miniapp`；`ruff check alumni-miniapp` | 14 passed；全量 103 passed、总覆盖 98%，`referral.py` 99%。A6 成立：同岗位第二次 `POST /api/jobs/{id}/dm` 返回 429 `dm_already_sent`，普通帖子私信返回 403 `dm_not_allowed`；非参与方读会话 403 `dm_forbidden` | 通过 |
| 2026-12-23 | T7 | `.venv/bin/pytest alumni-miniapp/alumni_miniapp/tests -q -k report`；全量 `--cov=alumni_miniapp`；`ruff check alumni-miniapp` | 21 passed；全量 122 passed、总覆盖 98%，`report.py` 99%。A7 成立：举报落库含 `level` 且 `dispose_due_at=created_at+24h`、重复举报 409 `report_duplicate`；拉黑后双方 `GET /api/feed` 互不出现，解除后恢复；`warn/remove/ban` 三种处置各写一次 `logger.info` | 通过 |
| 2026-12-23 | T8 | `.venv/bin/pytest alumni-miniapp/alumni_miniapp/tests -q -k account`；全量 `--cov=alumni_miniapp`；`ruff check alumni-miniapp` | 10 passed；全量 132 passed、总覆盖 98%，`account.py` 95%。A8 成立：注销后该用户 `GET /api/feed` 401 `unauthenticated`、其帖子详情 404 且不出现在他人信息流；身份字段清空、点赞/拉黑/私信物理删除、证件原图立即删除而 `verifications` 行保留、`consents` 保留 | 通过 |
|  |  |  |  |  |

## 6. 偏差与决策

| 日期 | 决策 | 依据 |
|---|---|---|
| 2026-12-23 | 只做同校（湖南大学 2013–2015 毕业届），不做跨校泛职场 | 脉脉同事圈的单位是公司，校友圈唯一可信单位是学校；跨校将直面脉脉/LinkedIn |
| 2026-12-23 | 主线定为职业信息圈 + 内推，交友排二期 | 纯线上交友的核心难点是双向意愿；校园社交历史产品（梨喔喔、Summer）靠身份标签拉新后昙花一现 |
| 2026-12-23 | 认证走「邀请码 + 证件照人工审核」，不接学信网 API | 学信网无对第三方公开的学历核验接口，个人核验须本人实名 + 人脸 |
| 2026-12-23 | 指标按 500 人种子池重标定：注册 300 / 认证 200 / 周活 120，次留 30% 不变 | 500 可触达按 60% 注册、70% 认证折算约 210 认证，原「500 认证、周活 300」不成立 |
| 2026-12-23 | 必须企业主体 + ICP 备案 + 社交类目 | 微信官方答复：个人主体小程序暂不支持申请社交类目；社交-笔记类目需主体一致的《非经营性互联网信息服务备案核准》 |
| 2026-12-23 | 敏感个人信息按单独同意处理，原图 24h 删除 | 《个人信息保护法》§28–29、《网络数据安全管理条例》§22：学历/校友身份属特定身份类敏感个人信息，须单独同意、明示目的与保存期限 |
| 2026-12-23 | 首批 100 条内容按社招 / 行业内推 / 职业发展准备，不写校园情怀 | 2013–2015 届已毕业 10 年以上，无在校生活内容供给 |
| 2026-12-23 | 产品根目录定为 `alumni-miniapp/`，PRD 与代码同目录 | 满足「一产品一目录」；PRD 为需求唯一事实源，spec 为执行入口，二者不重复内容 |
| 2026-12-23 | A1 的端口 8090 被昨日本仓库遗留的两个 `test_platform` 开发进程占用（PID 58255 / 70708），T1 验证改用 8091，应用行为与默认参数均未变 | 非本功能引入的占用，不擅自 kill 他人进程；默认端口仍为 8090，A1 命令在端口释放后可直接复现 |
| 2026-12-23 | 邀请码名额在「提交认证」时消耗，`POST /api/invites/check` 只校验不消耗；被驳回后重新提交会再消耗一次名额 | 避免用户点开校验页就白扣名额；与 PRD F1「无效邀请码不可进入认证流程、同一邀请码可限量使用」一致 |
| 2026-12-23 | 内容安全 `wechat` provider 在资质/access_token 未接通前**失败关闭**（503 `moderation_unavailable`），不放行未审内容 | 合规优先：宁可暂时不能发帖，也不能把未经 msgSecCheck 的内容发出去；M0 资质到位后只替换 `moderation.check_wechat` 实现，接口形状不变 |
| 2026-12-23 | T2 的 `models.py` 拆为 `schemas.py`（pydantic 入参/出参）与 `db.py`（DDL + 连接），职责与 DEV-PLAN 目录一致 | 字段级校验与建表访问分层，避免单文件混合 Web 契约与 SQL；路由与测试均按新拆分落地 |
