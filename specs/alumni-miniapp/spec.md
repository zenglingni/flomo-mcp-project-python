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
| T11 | 内容审核后台（补 T5「先审后发」缺的处置入口） | `alumni-miniapp/alumni_miniapp/admin.py` `templates/review_posts.html` `templates/review.html` `tests/test_review_content.py` | T4 T5 | `pytest -q -k "review_content"`；浏览器 `/admin/posts?token=` 能看到待审帖子/评论并放行 |
| T12 | 头像上传与昵称修改（仅本产品内，不动其他模块） | `db.py`（users.avatar + 老库迁移）`schemas.py` `auth.py` `app.py`（挂载 /media）`feed.py`（作者头像）`tests/test_profile.py` `miniprogram/pages/mine` `miniprogram/pages/feed` `miniprogram/pages/detail` `miniprogram/utils/api.js` | T3 | `pytest -q -k profile`；小程序「我的」点头像换图、点昵称改名后信息流同步显示 |
| T13 | 全站换肤（4 套预设主题色，全站统一） | `miniprogram/app.wxss`（主题类）`utils/theme.js` `app.js` `pages/**（根节点加主题类）` `pages/mine`（皮肤选择入口） | T9 | 小程序「我的 → 皮肤」切换 4 套主题后，信息流/发布/岗位/详情按钮与徽标颜色同步变化，重启小程序仍保留 |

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
| 2026-12-23 | T9 | 静态：`node --check`（全部 10 个 JS）＋ JSON 解析＋页面四件套完整性＋绑定方法/`aria-label` 脚本自检；后端：`.venv/bin/pytest -q -k e2e`；全量 `--cov=alumni_miniapp` | 小程序 9 个页面全部落文件，JS 语法与 JSON 校验零错误，`bindtap/catchtap` 方法全部存在且交互元素均带 `aria-label`；E2E（真实 uvicorn 随机端口 + httpx）跑通「认证 → 发帖（前 3 条待审） → 看岗位 → 私信一次（二次 429） → 举报/拉黑 → 注销」，全量 137 passed、覆盖 98%。**微信开发者工具内的人工勾验（P1–P8 视觉与交互）尚未执行**，B3 十条已按代码逐条自检（见 §6） | 部分完成，待人工勾验 |
| 2026-12-23 | T10 | `ruff check alumni-miniapp`；`pytest alumni-miniapp/alumni_miniapp/tests -q --cov=alumni_miniapp --cov-fail-under=80`；`pytest tests/ deepeval_test/tests -q --cov=src --cov-fail-under=90`；`git status --porcelain` | A9 通过：ruff 零告警，137 passed、覆盖 98%（门禁 80%）。A10 通过：旧链路 113 passed、1 skipped、`src` 覆盖 100%（门禁 90%）。A1 在端口 8090 仍被既有 `test_platform` 进程占用（`curl localhost:8090/healthz` 返回 `{"status":"ok","db":"ok","cases":12}`，非本应用响应），本应用改用随机空闲端口 + E2E 验证同一启动路径；`git status` 中已跟踪文件仅 `.trae/rules/project_rules.md`、`README.md` 两处**本功能之前**就存在的改动，本功能未触碰 | 通过（A1 端口偏差见 §6） |
| 2026-12-23 | T11 | `.venv/bin/pytest alumni-miniapp/alumni_miniapp/tests -q -k review_content`；全量 `--cov=alumni_miniapp`；`ruff check alumni-miniapp` | 10 passed；全量 147 passed、总覆盖 98%，`admin.py` 97%。通过即进信息流、驳回不再展示；评论审核同样生效；无 token 403 `admin_forbidden`、重复处理 409、非法类型/决策 422、内容不存在 404。补上了 T5「前 3 条先审后发」缺失的处置入口 | 通过 |
| 2026-12-23 | T12 | `.venv/bin/pytest alumni-miniapp/alumni_miniapp/tests -q -k profile`；全量 `--cov=alumni_miniapp`；`ruff check alumni-miniapp`；小程序 `node --check` + JSON + 绑定/`aria-label` 自检 | 19 passed（含老库补列迁移）；全量 162 passed、总覆盖 98%。头像落 `data/media` 并可经 `/media` 读取，换头像会删旧图，注销清头像文件与字段；昵称过机审 + 全局唯一（重名 409、超长/空 422）；信息流作者带头像与最新昵称；小程序静态检查零问题。开发者工具内视觉勾验仍待人工执行 | 通过（后端） |
| 2026-12-23 | T13 | 小程序静态校验：`node --check`（全部 JS）＋ JSON 解析 ＋ WXML 标签配平 ＋ 绑定方法/`aria-label`/根节点主题类脚本自检；后端 `pytest alumni-miniapp/alumni_miniapp/tests -q` | 静态检查零问题：9 个页面根节点均为 `theme-root {{themeClass}}`、JS 全部声明 `themeClass`、标签配平、交互元素均有 `aria-label`；4 套主题（校园红/墨绿/靛蓝/沉橙）只覆盖品牌色与页面底色，白字对比度均 ≥ 4.5:1；选择落 storage，重启保留；切换时同步 tabBar 选中色。后端未改动，162 passed 维持不变。开发者工具内的视觉勾验仍待人工执行 | 通过（静态+后端） |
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
| 2026-12-23 | `/api/me` 增加 `latest_verification`（status/reason/submitted_at/reviewed_at），`/api/posts/{id}` 增加 `my_dm_thread_id` | P3 要求驳回必须展示具体原因、P6 要求「已发起」按钮在点击前就呈禁用态；两处均为新增字段，不改既有字段与错误码，不新增端点数 |
| 2026-12-23 | 小程序端在 P1–P8 之外增加 `pages/detail/index`（普通帖详情 + 评论） | tabBar 的「发布」页不能承载详情路由（`navigateTo` 不能带参进 tab 页），详情必须独立页面；P4 列表点击普通帖进入该页，岗位仍走 P6 |
| 2026-12-23 | 小程序不实现「我发布的 / 我申请的岗位 / 黑名单」三个列表入口 | 后端没有对应查询端点，先做入口等于给用户假页面；注销、举报、拉黑、认证状态四个入口均已可用（B3「禁用态」要求不可用动作不得假装可点） |
| 2026-12-23 | E2E 层落在 `tests/test_e2e.py`：用 `sys.executable -c` 起真实 uvicorn（随机端口、tmp 库与 tmp 证件目录）＋httpx 串完整链路 | 满足 §10 E2E 要求，同时避免把证件写进产品 `data/private`；子进程用 `sys.executable` 保证与当前环境一致 |
| 2026-12-23 | B3 十条自检结论：触控统一 ≥88rpx（筛选徽标外层补 88rpx 热区，相邻间距 16rpx）；底部操作条留 48rpx + `env(safe-area-inset-bottom)`；正文 30rpx、脚注 24rpx、徽标 22rpx；状态均以文字表达（待审核/已驳回/已发送/已拉黑）；表单错误紧贴字段且草稿不清空；列表页四态齐全；不可用动作一律 `disabled` + 原因文案；页面不展示姓名/学号/手机号/微信；文案无感叹号且错误含「发生了什么 + 怎么办」 | 与 `ui-prototype/index.html` B3 表格逐条对照 |
| 2026-12-23 | A1 的 8090 端口仍被既有 `test_platform` 进程占用（本次复核 `curl localhost:8090/healthz` 返回 `{"status":"ok","db":"ok","cases":12}`，是测试平台响应），不擅自杀他人进程；本应用改在随机空闲端口验证同一启动路径（E2E 与临时进程复核均返回 `{"status":"ok","db":"...","moderation":"mock"}`） | 与 T1 记录一致，阻塞来自仓库遗留进程，不属本功能缺陷 |
| 2026-12-23 | 新增管理端路由 `GET /admin/posts`（内容待审页）与 `POST /admin/posts/{kind}/{id}`（通过/驳回），未列入 §6 的 18 条 API 表 | T5 只写了「前 3 条进 pending」，没有任何处置入口，导致内容永久卡在待审；该缺口在人工联调时暴露，补为 T11。驳回原因仅进日志（`posts/comments` 表无原因字段，作者端不展示原因） |
| 2026-12-23 | 新增 `POST /api/me/profile`（改昵称）、`POST /api/me/avatar`（传头像）与 `/media` 静态挂载；`users` 增加 `avatar` 列并用 `ALTER TABLE` 给老库补列 | 头像/昵称不在 §6 的 18 条 API 表与 §5 DDL 内，属 T12 新增能力；`CREATE TABLE IF NOT EXISTS` 不会给已有表加字段，必须显式迁移，否则开发机老库启动即报错 |
| 2026-12-23 | 昵称唯一性在 service 层判（`SELECT ... WHERE nickname=? AND id!=?` → 409 `nickname_taken`），不加 DB `UNIQUE` 约束 | 老库可能已有自动生成的重名昵称（`校友`+openid 尾号），直接加唯一索引会导致迁移失败；与 DEV-PLAN「模型只做字段级校验，唯一性在 service 层判」一致 |
| 2026-12-23 | 换肤只覆盖品牌色与页面底色（`.theme-*` 覆盖 `--primary/--primary-2/--primary-weak/--primary-line/--bg`），**不改**布局、字阶、语义色；导航栏保持浅色中性，不逐页调 `wx.setNavigationBarColor`；tabBar 选中色用 `wx.setTabBarStyle` 同步 | 逐页设置导航栏底色会在切页时闪色；布局与状态色（待审/驳回）必须保持稳定，否则会破坏 B3 的状态可读性 |
| 2026-12-23 | `apiBase` 改为 `wx.getStorageSync('api_base') \|\| 'http://127.0.0.1:8090'` | 联调时端口在 8090/8091 之间反复切换（8090 被遗留进程占用），不该产生代码 diff；仓库默认仍是 8090，A1 口径不变 |
