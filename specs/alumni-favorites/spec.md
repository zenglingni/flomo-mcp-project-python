---
id: alumni-favorites
status: done            # draft | ready | doing | done | dropped
owner: 待指派
updated: 2026-12-24
sources:
  - alumni-miniapp/PRD.md §4（功能范围与优先级）
  - alumni-miniapp/DEV-PLAN.md §5（数据模型）、§6（API 契约）、§15（收藏功能说明）
  - alumni-miniapp/ui-prototype/index.html（设计令牌 B1 / 组件 B2，新功能复用既有令牌，不新增色值）
---

# 收藏功能规格

## 1. 目标

已认证校友能在信息流、帖子详情、岗位详情三处对任意已发布内容做「收藏 / 取消收藏」，并在「我的 → 我的收藏」看到自己收藏的全部内容、一键回到对应详情；点赞的数量与交互与改造前完全一致（同一份测试与页面结构不变）。

## 2. 范围

**做**

- 新增 `favorites` 表（`post_id + user_id` 联合主键 + `created_at`），不改 `likes` 表与点赞任何代码路径；
- 新增接口：`POST /api/posts/{id}/favorite`（收藏 / 取消，重复点击反选）、`GET /api/favorites`（我的收藏列表）；
- 信息流与详情响应**新增** `favorites`（收藏总数）与 `favorited`（我是否已收藏）两个字段，既有字段不改；
- 小程序端：信息流列表、帖子详情、岗位详情的交互区新增收藏按钮；「我的」新增「我的收藏」入口；新增 `pages/favorites/index` 收藏列表页，可跳转对应详情；
- 账号注销时物理删除该用户收藏记录（与点赞、拉黑、私信同一口径）；
- 补充 `alumni-miniapp/DEV-PLAN.md` 收藏功能章节与后端测试 `tests/test_favorites.py`。

**不做**（必须写，否则等于没定范围）

- 不改点赞的表结构、接口、字段、按钮位置与文案；
- 不做收藏夹分组、收藏搜索、收藏排序自定义、批量取消收藏；
- 不做收藏数展示在信息流卡片（仅详情/收藏页可看自己的收藏态，避免与点赞视觉混淆）；
- 不改 `src/` `tests/` `test_platform/` `ios-client/` `android-client/` 与既有 CI；
- 不做收藏的推送、提醒、他人可见（收藏仅本人可见，不改变内容热度）。

## 3. 验收

| # | 验收项 | 判定方式（可直接执行的命令 / URL / 断言） |
|---|---|---|
| A1 | 收藏 / 取消收藏可用 | `.venv/bin/pytest alumni-miniapp/alumni_miniapp/tests -q -k favorites` 全绿；重复调用同接口 `favorited` 在 true/false 间切换 |
| A2 | 收藏仅对已发布内容生效 | 对不存在 / 已删除帖子调用返回 404 `not_found` |
| A3 | 收藏态随内容返回 | `GET /api/feed` 与 `GET /api/posts/{id}` 返回 `favorites` 与 `favorited`，收藏后再取为 `true` |
| A4 | 我的收藏列表正确 | `GET /api/favorites` 仅返回本人收藏且 `status='published'` 的内容，按收藏时间倒序；他人收藏不出现 |
| A5 | 点赞零影响 | 既有 `-k "feed or moderation"` 与全量用例全绿；`likes` 表结构与 `/api/posts/{id}/like` 响应不变 |
| A6 | 注销清理 | 注销后 `favorites` 中该用户记录为 0 |
| A7 | 质量门禁 | `.venv/bin/ruff check alumni-miniapp` 零告警；全量 `pytest --cov=alumni_miniapp --cov-fail-under=80` 通过 |
| A8 | 小程序静态正确 | 全部 JS `node --check` 通过、JSON 可解析、新页面注册进 `app.json`、交互元素带 `aria-label` |

## 4. 任务

| T | 任务 | 改动文件 | 依赖 | 验收命令 |
|---|---|---|---|---|
| T1 | 收藏数据表与信息流收藏态 | `alumni_miniapp/db.py`、`alumni_miniapp/feed.py` | — | `pytest -q -k "favorites or feed"` |
| T2 | 收藏接口与列表接口 | `alumni_miniapp/favorites.py`（新增）、`alumni_miniapp/app.py`、`alumni_miniapp/account.py` | T1 | `pytest -q -k favorites` |
| T3 | 小程序收藏交互与收藏列表页 | `miniprogram/utils/api.js`、`pages/feed/*`、`pages/detail/*`、`pages/job/*`、`pages/mine/*`、`pages/favorites/*`（新增）、`app.json` | T2 | `node --check` + JSON 解析 + 绑定方法自检 |
| T4 | 文档与全量回归 | `alumni-miniapp/DEV-PLAN.md`、`alumni-miniapp/PRD.md`、本文件证据表 | T1–T3 | A7 + A8 |

## 5. 证据

| 日期 | T | 命令 | 结果摘要 | 结论 |
|---|---|---|---|---|
| 2026-12-24 | T1 | `.venv/bin/pytest alumni-miniapp/alumni_miniapp/tests -q -k "favorites or feed"`；`.venv/bin/ruff check alumni-miniapp` | 39 passed。`favorites` 表与索引随 `ensure_schema()` 幂等建表；`GET /api/feed`、`GET /api/posts/{id}` 新增 `favorites`/`favorited`，点赞字段与行为未变；ruff 零告警（修了一次 import 排序） | 通过 |
| 2026-12-24 | T2 | `.venv/bin/pytest alumni-miniapp/alumni_miniapp/tests -q -k favorites`；全量 `--cov=alumni_miniapp --cov-fail-under=80`；`ruff check alumni-miniapp`；真实服务冒烟 `python -m alumni_miniapp --port 8098 --db /tmp/fav-smoke.db` + curl | 9 passed；全量 171 passed、覆盖率 98%（`favorites.py` 100%）。A1–A6 全部成立：收藏/取消反选、未发布 404、未登录 401、信息流与详情返回收藏态、列表仅本人+仅已发布+收藏时间倒序（含岗位字段）、拉黑过滤、注销清空收藏、点赞与收藏计数独立。真实 HTTP 冒烟：`POST /api/posts/1/favorite` 返回 `{"favorited":true,"favorites":1}`，详情带 `favorites/favorited`，`GET /api/favorites` 仅 bob 有 1 条、alice 为空，再次点击回到 `{"favorited":false,"favorites":0}` 且列表清空，收藏不存在内容返回 404 | 通过 |
| 2026-12-24 | T3 | 小程序静态检查：`node --check`（全部 JS）、JSON 解析、WXML 标签配平、`bind*/catch*` 方法存在性 | 零错误。`utils/api.js` 新增 `toggleFavorite`/`favorites`；信息流（帖子 + 岗位卡片）、帖子详情、岗位详情均有收藏动作；「我的」新增「我的收藏」入口；新增 `pages/favorites/index` 四件套并注册进 `app.json`；交互元素均带 `aria-label` | 通过（开发者工具人工勾验待执行） |
| 2026-12-24 | T4 | `.venv/bin/ruff check alumni-miniapp`；`.venv/bin/pytest alumni-miniapp/alumni_miniapp/tests -q --cov=alumni_miniapp --cov-fail-under=80`；`.venv/bin/pytest tests/ deepeval_test/tests -q --cov=src --cov-fail-under=90`；`git status --porcelain` | A7 通过：ruff 零告警，171 passed、覆盖 98%。旧链路 113 passed、1 skipped、`src` 覆盖达标。A8 通过：静态检查零错误。`git status` 中本功能改动仅限 `alumni-miniapp/` 与 `specs/alumni-favorites/`（`.trae/rules/project_rules.md`、`README.md` 为本次之前已存在的改动） | 通过 |

## 6. 偏差与决策

| 日期 | 原规格 | 实际做法 | 原因 |
|---|---|---|---|
| 2026-12-24 | 收藏列表分页 | 一次返回最多 200 条，不分页 | 单校 MVP 个人收藏量级远小于 200，加分页只增加前后端复杂度；超限时按收藏时间保留最近的 200 条 |
| 2026-12-24 | 收藏按钮出现在岗位卡片交互区 | 岗位卡片底部新增独立「收藏」动作，不改动原有作者/时间行 | 岗位卡原本没有操作条，把收藏塞进已有文本行会挤压排版 |
