# 湖南大学同校职业圈 · 开发计划（DEV-PLAN）

- 版本：v1.0（对应 `specs/alumni-miniapp/spec.md` status=ready）
- 最后更新：2026-12-23
- 本文件只写「怎么做、命令级验收」；「做什么」见 `PRD.md`，「本轮做什么」见 spec 任务表。三者冲突时：范围以 PRD 为准，任务以 spec 为准，技术细节以本文件为准。
- 视觉以 `ui-prototype/index.html` 为准，本文件不重复色值与字号。

---

## 1. 前置与硬约束

| 项 | 结论 |
|---|---|
| 复用现有环境 | 复用仓库根 `.venv`（Python 3.11.14），不新建虚拟环境；依赖单独声明在 `alumni-miniapp/requirements.txt`，**不改根 `requirements.txt`** |
| 零改动 | 不改 `src/` `tests/` `test_platform/` `ios-client/` `android-client/` 与既有 CI workflow |
| 已完成依赖（本机已装） | fastapi 0.168.3、uvicorn 0.56.0、jinja2、python-multipart |
| M0 阻塞项 | 主体 / ICP 备案 / 类目审核与开发并行；`msgSecCheck` 在资质到位前一律走 mock，接口形状不变 |

## 2. 技术选型

| 选择 | 方案 | 理由 |
|---|---|---|
| Web 框架 | FastAPI + uvicorn | 与 `test_platform/` 同栈，零学习成本；自带 pydantic 校验 |
| 数据访问 | 标准库 `sqlite3` + 手写 SQL | 沿用 `test_platform/db.py` 的建表方式（`CREATE TABLE IF NOT EXISTS` + WAL + busy_timeout），不引 ORM、不引迁移框架 |
| 数据校验 | pydantic v2 BaseModel | 与 `test_platform/models.py` 一致：模型只做字段级校验，唯一性在 service 层判 |
| 图片处理 | 不引 Pillow | 小程序端 `wx.compressImage` 压缩后上传，服务端只存不处理；省一个依赖 |
| 内容安全 | 自建 `moderation.py`，provider 可注入 | 开发期 `mock`（词表命中即违规），上线切 `wechat`（`msgSecCheck`）；测试只测封装层，不打外网 |
| 定时清理 | 启动时执行一次 + `asyncio` 每小时循环 | 单人项目不引 APScheduler/Celery |
| 管理端 | 服务端渲染的极简审核页 + Bearer token | 只有一个人审核，不做权限体系 |
| 数据库文件 | 默认 `alumni-miniapp/alumni_miniapp.db` | 与 spec A4 的验收命令一致；测试用 `tmp_path` 注入 |

## 3. 目录与文件

```text
alumni-miniapp/
├── PRD.md
├── DEV-PLAN.md                 # 本文件
├── requirements.txt            # 独立依赖声明
├── ui-prototype/index.html
└── alumni_miniapp/
    ├── __init__.py             # 版本号、包导出
    ├── __main__.py             # python -m alumni_miniapp，argparse + 安全绑定校验
    ├── app.py                  # create_app()：路由装配、统一异常、健康检查
    ├── config.py               # 路径常量、DB 路径、枚举、now()、环境变量读取
    ├── db.py                   # SCHEMA、connect()、ensure_schema()、seed_invites()
    ├── schemas.py              # pydantic 入参/出参模型（字段级校验）
    ├── auth.py                 # 邀请码校验、单独同意、证件上传、身份查询
    ├── storage.py              # 证件落盘/删除、静态媒体目录隔离
    ├── moderation.py           # 内容安全 provider（mock / wechat）
    ├── feed.py                 # 信息流、发帖、评论、点赞、前 3 条先审后发
    ├── favorites.py            # 收藏 / 取消收藏、我的收藏列表（与点赞完全独立）
    ├── referral.py             # 岗位卡片、一次性私信
    ├── report.py               # 举报、拉黑、处置
    ├── account.py              # 注销与数据删除
    ├── admin.py                # 审核页与审核动作（Bearer token）
    ├── tasks.py                # 24h 证件清理、帖子 6 个月保留清理
    ├── templates/              # 审核页（Jinja2）
    ├── data/
    │   ├── media/              # 公开媒体（小程序展示用）
    │   └── private/            # 证件原图，禁止被静态目录暴露
    └── tests/
        ├── conftest.py         # tmp 库 + 已认证用户 fixture
        ├── test_health.py
        ├── test_models.py
        ├── test_auth.py
        ├── test_review_purge.py
        ├── test_feed_moderation.py
        ├── test_referral.py
        ├── test_report.py
        └── test_account.py
```

## 4. 依赖（`alumni-miniapp/requirements.txt`）

```text
fastapi>=0.115
uvicorn>=0.30
jinja2>=3.1
python-multipart>=0.0.9
pydantic>=2.0
```

开发/测试沿用根 `requirements-dev.txt` 已有的 `pytest` `pytest-cov` `ruff` `httpx`，不重复声明。

## 5. 数据模型（DDL）

```sql
-- 邀请码：限量、可过期
CREATE TABLE IF NOT EXISTS invites (
  code        TEXT PRIMARY KEY,
  max_uses    INTEGER NOT NULL DEFAULT 3,
  used        INTEGER NOT NULL DEFAULT 0,
  issuer_id   INTEGER,
  expires_at  TEXT,
  created_at  TEXT NOT NULL
);

-- 用户：昵称唯一，真名不入库
CREATE TABLE IF NOT EXISTS users (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  openid      TEXT NOT NULL UNIQUE,
  nickname    TEXT NOT NULL,
  school      TEXT NOT NULL DEFAULT '湖南大学',
  dept        TEXT,
  grad_year   INTEGER,
  status      TEXT NOT NULL DEFAULT 'unverified',  -- unverified|pending|verified|rejected|deleted
  created_at  TEXT NOT NULL,
  deleted_at  TEXT
);

-- 单独同意留痕（合规证据，不随用户删除）
CREATE TABLE IF NOT EXISTS consents (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id     INTEGER NOT NULL,
  doc_version TEXT NOT NULL,
  agreed_at   TEXT NOT NULL
);

-- 认证申请：证件路径只在审核期存在
CREATE TABLE IF NOT EXISTS verifications (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id      INTEGER NOT NULL,
  status       TEXT NOT NULL DEFAULT 'pending',   -- pending|approved|rejected
  dept         TEXT NOT NULL,
  grad_year    INTEGER NOT NULL,
  cert_path    TEXT,
  cert_deleted_at TEXT,
  reason       TEXT,
  submitted_at TEXT NOT NULL,
  reviewed_at  TEXT,
  reviewer     TEXT
);
CREATE INDEX IF NOT EXISTS idx_veri_status ON verifications(status, submitted_at);

-- 内容：帖子与岗位共用一张表，kind 区分
CREATE TABLE IF NOT EXISTS posts (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id     INTEGER NOT NULL,
  kind        TEXT NOT NULL DEFAULT 'post',        -- post|job
  body        TEXT NOT NULL,
  status      TEXT NOT NULL DEFAULT 'published',   -- pending|published|rejected|deleted
  created_at  TEXT NOT NULL,
  deleted_at  TEXT,
  purge_after TEXT                                 -- 逻辑删除后 6 个月
);
CREATE INDEX IF NOT EXISTS idx_posts_feed ON posts(status, created_at DESC);

-- 岗位扩展信息；owner_type/paid 为二期预留
CREATE TABLE IF NOT EXISTS jobs (
  post_id     INTEGER PRIMARY KEY,
  company     TEXT NOT NULL,
  title       TEXT NOT NULL,
  city        TEXT NOT NULL,
  years       TEXT,
  owner_type  TEXT NOT NULL DEFAULT 'personal',    -- personal|org（预留）
  paid        INTEGER NOT NULL DEFAULT 0,          -- 预留
  status      TEXT NOT NULL DEFAULT 'open'         -- open|closed
);

CREATE TABLE IF NOT EXISTS comments (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  post_id    INTEGER NOT NULL,
  user_id    INTEGER NOT NULL,
  body       TEXT NOT NULL,
  status     TEXT NOT NULL DEFAULT 'published',
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS likes (
  post_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  PRIMARY KEY (post_id, user_id)
);

-- 收藏：本人可见的个人标记，与点赞独立；注销时物理删除
CREATE TABLE IF NOT EXISTS favorites (
  post_id    INTEGER NOT NULL,
  user_id    INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (post_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_favorites_user ON favorites(user_id, created_at DESC);

-- 一次性私信：唯一约束即产品规则
CREATE TABLE IF NOT EXISTS dm_threads (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  job_post_id INTEGER NOT NULL,
  from_user  INTEGER NOT NULL,
  to_user    INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE (job_post_id, from_user)
);

CREATE TABLE IF NOT EXISTS dm_messages (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  thread_id  INTEGER NOT NULL,
  sender_id  INTEGER NOT NULL,
  body       TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reports (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  target_type   TEXT NOT NULL,                    -- post|comment|user
  target_id     INTEGER NOT NULL,
  reporter_id   INTEGER NOT NULL,
  level         TEXT NOT NULL,                    -- spam|abuse|privacy
  note          TEXT,
  status        TEXT NOT NULL DEFAULT 'open',     -- open|disposed
  action        TEXT,                             -- warn|remove|ban
  dispose_due_at TEXT NOT NULL,                   -- created_at + 24h
  created_at    TEXT NOT NULL,
  disposed_at   TEXT
);

CREATE TABLE IF NOT EXISTS blocks (
  user_id    INTEGER NOT NULL,
  blocked_id INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (user_id, blocked_id)
);
```

约束说明：

- 不使用 SQLite 专有语法（除 `AUTOINCREMENT`），时间统一 ISO8601 字符串，保证可平移到 PostgreSQL；
- 布尔一律 `INTEGER 0/1`；
- 用户注销 = `users.status='deleted'` + 清空 `nickname/dept/grad_year` + 帖子转 `deleted`，**`consents` 保留**（合规留痕），`verifications.cert_path` 立即置空并删文件。

## 6. API 契约

统一约定：所有响应 `{"ok":true,"data":...}` 或 `{"ok":false,"code":"...","message":"中文"}`；鉴权用 `X-Openid` 头（开发期模拟微信登录，上线换成 `code2session` 后写入 session）。

| # | 方法 | 路径 | 作用 | 关键错误码 |
|---|---|---|---|---|
| 1 | GET | `/healthz` | 健康检查，返回 `{"status":"ok","db":"...","moderation":"mock"}` | — |
| 2 | POST | `/api/invites/check` | 校验邀请码可用 | 403 `invite_invalid` / `invite_exhausted` |
| 3 | POST | `/api/consent` | 记录单独同意（doc_version 必填） | 422 `consent_required` |
| 4 | POST | `/api/verify` | multipart 上传证件 + 院系 + 毕业年份 | 422 `bad_year` / 409 `verify_pending` |
| 5 | GET | `/api/me` | 当前身份、认证状态 | 401 `unauthenticated` |
| 6 | GET | `/api/feed?filter=all\|job&cursor=` | 信息流（时间序，屏蔽黑名单） | — |
| 7 | POST | `/api/posts` | 发帖 / 发岗位 | 403 `not_verified` / 422 `content_rejected` |
| 8 | GET | `/api/posts/{id}` | 详情（岗位返回 jobs 字段） | 404 `not_found` |
| 9 | POST | `/api/posts/{id}/comments` | 评论（同样过机审） | 403 `not_verified` / 422 `content_rejected` |
| 10 | POST | `/api/posts/{id}/like` | 点赞 / 取消 | 404 `not_found` |
| 11 | POST | `/api/jobs/{id}/dm` | 发起一次性私信 | 403 `dm_not_allowed` / 429 `dm_already_sent` |
| 12 | GET | `/api/dm/{thread_id}` | 会话内容（仅参与双方） | 403 `dm_forbidden` |
| 13 | POST | `/api/dm/{thread_id}/messages` | 回复 | 403 `dm_forbidden` |
| 14 | POST | `/api/reports` | 举报（level 必填） | 409 `report_duplicate` |
| 15 | POST | `/api/blocks` | 拉黑 / 解除 | 404 `not_found` |
| 16 | POST | `/api/account/delete` | 注销并删除数据 | 401 `unauthenticated` |
| 17 | GET | `/admin/review?token=` | 待审列表（证件缩略图） | 403 `admin_forbidden` |
| 18 | POST | `/admin/review/{id}` | 通过 / 驳回（reason 必填） | 403 `admin_forbidden` |
| 19 | POST | `/api/posts/{id}/favorite` | 收藏 / 取消收藏（重复调用反选） | 401 `unauthenticated` / 404 `not_found` |
| 20 | GET | `/api/favorites?limit=` | 我的收藏列表（仅本人、仅已发布、按收藏时间倒序） | 401 `unauthenticated` |

实现要点：

- 第 7/9 条：先 `moderation.check_text()`，命中直接 422 且**不写库**；通过后若该用户已发布内容 < 3，则 `status='pending'`；
- 第 11 条：用 `UNIQUE(job_post_id, from_user)` 兜底，捕获 `sqlite3.IntegrityError` 转 429，不靠先查后写；
- 第 6 条：一次性过滤掉 `blocks` 双向关系与 `status!='published'`；
- 第 16 条：注销后 `X-Openid` 对应 `users.status='deleted'`，第 5/7/9 条统一返回 401。

## 7. 状态机

```text
认证：unverified --提交--> pending --通过--> verified
                              └--驳回--> rejected --重新提交--> pending
任何状态 --注销--> deleted

帖子：pending --审核通过--> published --逻辑删除--> deleted
      pending --审核驳回--> rejected
      （仅前 3 条会进 pending，其余直接 published）

举报：open（dispose_due_at = created_at+24h） --处置--> disposed(action=warn|remove|ban)
```

## 8. 关键实现规则

1. **证件隔离**：原图写入 `data/private/`，该目录**不挂载 StaticFiles**；审核页通过带 token 的接口读文件，禁止直接 URL 访问；
2. **24h 清理**：`tasks.purge_certs(now)` 删除 `cert_path` 非空且 `submitted_at <= now-24h` 的文件，置 `cert_deleted_at`；由启动钩子与每小时循环调用，测试直接注入时间调用；
3. **单独同意**：`POST /api/consent` 未调用前，`POST /api/verify` 返回 422 `consent_required`；`consents.doc_version` 与前端文案版本号一起改；
4. **内容安全可注入**：`moderation.check_text(text, provider)`，`provider` 由 `config.MODERATION_PROVIDER` 决定，测试默认 `mock`，mock 词表放 `moderation.py` 常量；
5. **入参校验**：`grad_year` 只允许 2013–2015（与 PRD §2 一致），院系非空 ≤ 30 字，正文 ≤ 1000 字，私信 ≤ 200 字；
6. **错误码中文**：`message` 必须包含「发生了什么 + 怎么办」，例如「邀请码已失效，请向邀请人重新获取」；
7. **日志留痕**：审核、处置、注销、清理四个动作各写一行 `logger.info`，含主体 id 与时间，便于监管追溯；
8. **不加的东西**：不加 Redis、不加 ORM、不加后台权限体系、不加消息推送、不加搜索、不加富媒体。

## 9. 任务分解（与 spec §4 一一对应）

### T1 后端骨架与配置

- 文件：`__init__.py`、`__main__.py`、`app.py`、`config.py`
- 内容：`create_app(db_path=None)` 装配 `/healthz`；`__main__.py` 提供 `--host/--port/--db`，默认只绑回环，绑非回环须 `--allow-public`（沿用 `test_platform/__main__.py` 的安全校验写法）；`config.py` 给 `ROOT`、`DEFAULT_DB`、`MEDIA_DIR`、`PRIVATE_DIR`、`now()`、枚举常量
- 验收：`cd alumni-miniapp && ../.venv/bin/python -m alumni_miniapp --port 8090 &`，`curl -s localhost:8090/healthz` 返回 `{"status":"ok",...}`；`pytest alumni-miniapp/alumni_miniapp/tests -q -k health` 绿

### T2 数据模型与建表

- 文件：`db.py`、`schemas.py`、`tests/conftest.py`、`tests/test_models.py`
- 内容：第 5 节全部 DDL + `connect()`（WAL、`busy_timeout`、`row_factory`）+ `ensure_schema()` + `seed_invites()`（幂等写入 3 个测试邀请码）；`schemas.py` 放 pydantic 模型
- 验收：`pytest -q -k models` 覆盖「建表幂等」「grad_year 越界被拒」「正文超长被拒」

### T3 邀请码与认证上传

- 文件：`auth.py`、`storage.py`、`tests/test_auth.py`
- 内容：`check_invite`、`record_consent`、`submit_verification`（存 private、写 verifications、users.status=pending）；未认证用户访问受限接口返回 403
- 验收：`pytest -q -k auth`；`curl -X POST localhost:8090/api/posts -H 'X-Openid: u1'` 返回 403 `not_verified`

### T4 人工审核与 24h 清理

- 文件：`admin.py`、`tasks.py`、`templates/review.html`、`tests/test_review_purge.py`
- 内容：审核页列出 pending（缩略图走带 token 的图片接口）；通过写 `verified` + 身份字段，驳回写 `reason`；`purge_certs` 按注入时间跑
- 验收：`pytest -q -k "review or purge"`；重点断言「25h 后文件不存在、verifications 行仍在」

### T5 信息流与内容安全

- 文件：`feed.py`、`moderation.py`、`tests/test_feed_moderation.py`
- 内容：`list_feed`（时间序 + 黑名单过滤）、`create_post`（机审 → 前 3 条待审）、`add_comment`、`toggle_like`
- 验收：`pytest -q -k "feed or moderation"`；断言违规词 → 422 且 `posts` 计数不变；第 1–3 条 `pending`、第 4 条 `published`

### T6 内推岗位与一次性私信

- 文件：`referral.py`、`tests/test_referral.py`
- 内容：`create_job`（写 posts + jobs）、`start_dm`（唯一约束兜底 429）、`get_thread`、`reply`
- 验收：`pytest -q -k referral`；断言第二次 `start_dm` 返回 429、非本岗位发起返回 403

### T7 举报拉黑与处置时限

- 文件：`report.py`、`tests/test_report.py`
- 内容：`create_report`（level 必填、`dispose_due_at` 落库、重复举报 409）、`block/unblock`、`dispose`（warn/remove/ban）
- 验收：`pytest -q -k report`；断言拉黑后双方 `GET /api/feed` 互不出现

### T8 注销与数据删除

- 文件：`account.py`、`tests/test_account.py`
- 内容：`delete_account`（清空身份字段、删证件、帖子转 deleted、会话关闭、`consents` 保留）
- 验收：`pytest -q -k account`；断言注销后 `/api/feed` 401、其帖子对他人不可见

### T9 小程序端

- 文件：`miniprogram/app.json`、`pages/{auth,feed,post,job,mine}/**`、`utils/api.js`
- 内容：按 `ui-prototype/index.html` P1–P8 实现 8 个页面与 4 个状态（加载/空/错误/正常）；`utils/api.js` 统一注入 `X-Openid`（开发期）与错误提示
- 验收：开发者工具走通「认证 → 发帖 → 看岗位 → 发一次私信」；对照 B3 十条标注逐条勾

### T10 全量回归

- 命令：`.venv/bin/ruff check alumni-miniapp` + 两个 pytest（新模块 80%、旧链路 90%）+ `git status --porcelain` 检查
- 验收：spec A9、A10 两条全绿，证据表补齐

### T14 收藏功能

- 规格：`specs/alumni-favorites/spec.md`（本任务唯一验收口径），说明见本文 §15
- 文件：`alumni_miniapp/favorites.py`（新增）、`db.py`、`feed.py`、`app.py`、`account.py`、`tests/test_favorites.py`、`miniprogram/pages/favorites/**`（新增）、`miniprogram/pages/{feed,detail,job,mine}/**`、`miniprogram/utils/api.js`、`miniprogram/app.json`
- 验收：`.venv/bin/pytest alumni-miniapp/alumni_miniapp/tests -q -k favorites`；小程序 `node --check` + JSON 解析 + 绑定方法自检

## 10. 测试策略

| 层 | 范围 | 工具 |
|---|---|---|
| 单元 | pydantic 校验、moderation 封装、purge 时间计算、状态机跃迁 | pytest 直调函数 |
| 接口 | 18 个端点的主路径 + 错误码 | `fastapi.testclient.TestClient` |
| E2E | 起真实 uvicorn（随机端口）跑「认证 → 发帖 → 拉黑 → 注销」 | `httpx` + `subprocess` |
| 门禁 | 覆盖率 ≥ 80%、`ruff check` 零告警、旧链路 90% 覆盖率 | pytest-cov / ruff |

测试数据一律 `tmp_path` 建库，禁止写默认 `alumni_miniapp.db`；时间一律注入，禁止 `sleep`。

## 11. 命令清单

```bash
# 安装依赖（只在首次或依赖变更时）
cd alumni-miniapp && ../.venv/bin/python -m pip install -r requirements.txt

# 静态检查
cd .. && .venv/bin/ruff check alumni-miniapp

# 单元 + 接口测试
.venv/bin/pytest alumni-miniapp/alumni_miniapp/tests -q --cov=alumni_miniapp --cov-fail-under=80

# 旧链路回归
.venv/bin/pytest tests/ deepeval_test/tests -q --cov=src --cov-fail-under=90

# 启动（开发）
cd alumni-miniapp && ../.venv/bin/python -m alumni_miniapp --port 8090

# 健康检查
curl -s localhost:8090/healthz
```

## 12. 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `ALUMNI_DB` | `alumni-miniapp/alumni_miniapp.db` | 数据库文件 |
| `ALUMNI_MODERATION` | `mock` | `mock` / `wechat`，上线切后者 |
| `ALUMNI_ADMIN_TOKEN` | 空（必须显式设置才启用审核页） | 审核页 Bearer token |
| `WX_APPID` / `WX_SECRET` | 空 | 仅 `wechat` provider 与正式登录需要，不入库、不进仓库 |

## 13. 风险与回滚

| 风险 | 触发信号 | 处置 |
|---|---|---|
| 审核产能不足 | 待审 > 20 条且积压 > 24h | 降级为「抽检 + 举报兜底」，按 spec §4 记偏差 |
| 机审误杀 | 正常帖被 422 | `ALUMNI_MODERATION=mock` 回滚验证，保留被拒原文（脱敏）用于调词表 |
| 私信规则被绕 | 出现非岗位来源的会话 | 检查 `dm_threads` 是否有 `job_post_id` 为空的记录，属实现缺陷立即修 |
| 资质未下来 | M0 滞后 | 小程序端先跑真机调试版，不提交审核；后端不受影响 |

回滚方式：每个 T 一次提交，出问题 `git revert` 对应提交即可，不需要数据回滚（尚无生产数据）。

## 14. 交付留痕

- 每个 T 完成即：① 在 `specs/alumni-miniapp/spec.md` §5 证据表追加一行（命令 + 结果摘要 + 日期）；② 一次提交，格式 `spec(alumni-miniapp): T3 邀请码与认证上传`；
- 代码与规格不一致时，先在 spec §6 写偏差（原规格 / 实际 / 原因），再继续；
- 全部 T 完成后把 spec 的 `status` 改为 `done` 并提交。
- 本文件新增的 T14（收藏功能）以 `specs/alumni-favorites/spec.md` 为验收口径，证据写在该文件的 §5。

---

## 15. 收藏功能（T14）

规格与验收口径以 `specs/alumni-favorites/spec.md` 为准，本节只写实现说明与使用注意。

### 15.1 功能说明

| 项 | 说明 |
|---|---|
| 定位 | 收藏是「个人书签」：仅本人可见，不参与内容热度与排序；与点赞（公开认同、进入热度）是两套独立数据 |
| 可收藏对象 | 帖子、动态、内推岗位（同属 `posts` 表，`kind` 区分），只要求内容当前可读 |
| 展示位置 | 信息流卡片交互区、帖子详情操作行、岗位详情操作行；「我的 → 我的收藏」集中查看 |
| 与点赞关系 | 表、接口、字段、按钮位置与文案完全独立，互不读写；点赞计数不变 |
| 可见性 | 收藏总数仅作为按钮旁展示值，不进入信息流卡片；他人的收藏行为不可见 |

### 15.2 操作流程

```text
收藏：列表/详情点「收藏」→ POST /api/posts/{id}/favorite → 返回 favorited=true → 按钮变「已收藏」并 toast
取消：再点「已收藏」     → 同一接口反选           → 返回 favorited=false → 按钮变「收藏」并 toast
回看：「我的」→「我的收藏」→ GET /api/favorites → 按收藏时间倒序 → 点卡片进详情（job→岗位页，其余→帖子详情）
```

用户视角的判定点：

1. 点击后按钮文案立即切换为「已收藏 / 收藏」，并有 toast 提示，不依赖颜色区分状态；
2. 退出重进信息流或详情，收藏态由服务端字段还原，不靠本地缓存；
3. 收藏页每次 `onShow` 重新拉取，取消收藏后返回即可看到条目消失。

### 15.3 接口定义

统一响应 `{"ok":true,"data":...}` / `{"ok":false,"code","message"}`，鉴权用 `X-Openid` 头（与既有接口一致）。

**POST `/api/posts/{post_id}/favorite`** — 收藏 / 取消收藏（重复调用反选）

| 项 | 内容 |
|---|---|
| 路径参数 | `post_id`：内容 id（帖子、动态、岗位通用） |
| 请求体 | 无 |
| 成功响应 | `{"ok":true,"data":{"post_id":12,"favorited":true,"favorites":3}}` |
| 错误 | 401 `unauthenticated`（未登录）；404 `not_found`（内容不存在或未发布） |

**GET `/api/favorites?limit=200`** — 我的收藏列表

| 项 | 内容 |
|---|---|
| 查询参数 | `limit`：1–200，默认 200 |
| 成功响应 | `{"ok":true,"data":{"items":[<与信息流同形状的内容条目 + favorited_at>],"total":2}}` |
| 条目字段 | `id` `kind` `body` `created_at` `author{nickname,avatar,school,dept,grad_year}` `likes` `liked` `favorites` `favorited` `comments` `job`（岗位才有）`favorited_at` |
| 过滤规则 | 仅本人收藏、仅 `posts.status='published'`、拉黑双向不可见（与信息流同口径） |
| 排序 | `favorites.created_at DESC, post_id DESC`（收藏越新越靠前） |
| 错误 | 401 `unauthenticated` |

### 15.4 数据结构变更

新增表（`db.py` 的 `SCHEMA`，`CREATE TABLE IF NOT EXISTS` 幂等建表，老库启动自动补表、无需迁移脚本）：

```sql
CREATE TABLE IF NOT EXISTS favorites (
  post_id    INTEGER NOT NULL,
  user_id    INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (post_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_favorites_user ON favorites(user_id, created_at DESC);
```

接口字段变更（**只增不改**）：

| 接口 | 新增字段 | 含义 |
|---|---|---|
| `GET /api/feed` | `favorites` / `favorited` | 该内容被收藏总数 / 当前查看者是否已收藏 |
| `GET /api/posts/{id}` | `favorites` / `favorited` | 同上 |
| `GET /api/favorites` | `favorited_at`（条目级） | 收藏时间，用于列表展示「收藏于 X」 |

注销口径补充：`POST /api/account/delete` 在原有「点赞、拉黑、私信物理删除」之外，同步 `DELETE FROM favorites WHERE user_id = ?`。

### 15.5 使用注意事项

1. **只收藏已发布内容**：待审 / 驳回 / 已删除内容返回 404；内容下架后收藏记录保留但不展示，人工恢复发布后自动回到列表。
2. **收藏随注销删除**：与点赞同属个人数据，注销即物理删除且不可恢复。
3. **拉黑优先**：拉黑后双向不可见同样作用于收藏列表，避免被拉黑者的内容从收藏页绕过屏蔽。
4. **不做分页**：单次最多 200 条，超出按收藏时间保留最近 200 条；单校 MVP 量级下不引入游标。
5. **不改点赞**：`likes` 表、`/api/posts/{id}/like`、点赞按钮的位置与文案均未改动；两端计数各自独立。
6. **状态文案必须写出来**：按钮用「收藏 / 已收藏」表达状态，不依赖颜色或图标，符合 B3「状态以文字表达」的硬约束。
7. **新增页面需注册**：`pages/favorites/index` 已加入 `app.json` 的 `pages`，未注册会在跳转时报页面不存在。

