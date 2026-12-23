"""校友圈全局配置：路径、枚举、时间工具与安全开关。

设计边界：本模块只放常量与纯函数，不读写数据库、不感知 Web 框架，
因此 app / 任务 / 测试三方共用，避免"三处各写一份路径"。
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from pathlib import Path

# 产品根目录：alumni_miniapp 包的上一级，即 alumni-miniapp/
ROOT = Path(__file__).resolve().parents[1]
# 默认库固定在产品根下：spec A4 的验收命令依赖 alumni-miniapp/alumni_miniapp.db 这个路径
DEFAULT_DB = ROOT / "alumni_miniapp.db"
MEDIA_DIR = Path(__file__).resolve().parent / "data" / "media"
# 证件原图目录：不挂载 StaticFiles，只能走带 token 的接口读
PRIVATE_DIR = Path(__file__).resolve().parent / "data" / "private"
TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"

SCHOOL = "湖南大学"
# 与 PRD §2 一致：只服务 2013–2015 毕业届
GRAD_YEARS = (2013, 2014, 2015)

USER_STATUSES = ("unverified", "pending", "verified", "rejected", "deleted")
VERIFY_STATUSES = ("pending", "approved", "rejected")
POST_STATUSES = ("pending", "published", "rejected", "deleted")
POST_KINDS = ("post", "job")
REPORT_LEVELS = ("spam", "abuse", "privacy")
REPORT_ACTIONS = ("warn", "remove", "ban")
REPORT_TARGETS = ("post", "comment", "user")

CERT_RETENTION_HOURS = 24  # 证件原图最长留存，超时物理删除
REPORT_DISPOSE_HOURS = 24  # 举报处置时限
POST_RETENTION_DAYS = 180  # 逻辑删除后保留 6 个月，供举报追溯
FIRST_POSTS_NEED_REVIEW = 3  # 新用户前 3 条内容先审后发

MAX_BODY_CHARS = 1000  # 帖子正文上限
MAX_DM_CHARS = 200  # 私信上限
MAX_DEPT_CHARS = 30  # 院系名称上限
MAX_NICKNAME_CHARS = 20  # 昵称上限（展示在信息流，太长会挤掉身份徽标）
MAX_CERT_BYTES = 5 * 1024 * 1024  # 证件原图上限 5MB
CERT_SUFFIXES = (".jpg", ".jpeg", ".png")  # 只收图片，压缩后上传
CONSENT_DOC_VERSION = "v1"  # 《认证信息处理说明》文案版本，改文案必须同步改这里

TS_FORMAT = "%Y-%m-%d %H:%M:%S"


def now() -> str:
    """当前时间字符串（本地时区，秒级）。全库时间统一用这个格式，便于字符串比较与平移 PostgreSQL。"""
    return datetime.now().strftime(TS_FORMAT)


def parse_ts(value: str) -> datetime:
    """把库里的时间字符串解析回 ``datetime``，用于注入时间做时间加减与过期判断。"""
    return datetime.strptime(value, TS_FORMAT)


def ts_after(value: str | None = None, *, hours: float = 0, days: float = 0) -> str:
    """以 ``value``（默认现在）为基准偏移后返回时间字符串。

    :param value: 基准时间字符串，``None`` 表示以当前时间为基准
    :param hours: 小时偏移量，可为小数
    :param days: 天偏移量，可为小数
    """
    base = parse_ts(value) if value else datetime.now()
    return (base + timedelta(hours=hours, days=days)).strftime(TS_FORMAT)


def is_loopback(host: str) -> bool:
    """判断绑定地址是否为回环，非回环启动需要显式开关。"""
    return host in {"127.0.0.1", "localhost", "::1"}


def moderation_provider() -> str:
    """内容安全实现：开发/测试 ``mock``，资质到位后切 ``wechat``。"""
    return (os.environ.get("ALUMNI_MODERATION") or "").strip().lower() or "mock"


def admin_token() -> str:
    """审核页令牌；为空表示审核页整体关闭（未显式设置就不该暴露审核入口）。"""
    return (os.environ.get("ALUMNI_ADMIN_TOKEN") or "").strip()


def resolve_db(db_path: str | Path | None = None) -> Path:
    """确定数据库文件路径：显式入参 > 环境变量 ``ALUMNI_DB`` > 产品根默认库。"""
    if db_path:
        return Path(db_path)
    env_path = (os.environ.get("ALUMNI_DB") or "").strip()
    return Path(env_path) if env_path else DEFAULT_DB
