"""内容安全：可注入的 provider 封装。

- 开发/测试默认 ``mock``：词表命中即判违规，不打外网；
- 上线切 ``wechat``（``msgSecCheck``）：资质未接通前**失败关闭**（拒绝发布），不做放行兜底。
"""
from __future__ import annotations

import re
import unicodedata

from alumni_miniapp.config import moderation_provider
from alumni_miniapp.schemas import ApiError

# 机审词表：只做最小可用集合，命中即拦；调词表不改调用方
RULES: dict[str, tuple[str, ...]] = {
    "广告与违规代办": ("刷单", "代考", "代写论文", "代开发票", "办证", "加微信领"),
    "涉赌": ("赌博", "博彩", "六合彩", "时时彩"),
    "涉黄": ("裸聊", "约炮", "一夜情"),
}

REJECT_MESSAGE = "内容包含违规信息（广告代办 / 涉赌 / 涉黄色情），已拦截未发布；请修改后重新提交"


def normalize(text: str) -> str:
    """归一化：全角转半角、去空白、转小写，避免「赌 博」「ＢＣ」这类绕过。"""
    folded = unicodedata.normalize("NFKC", text or "").lower()
    return re.sub(r"\s+", "", folded)


def hit_categories(text: str) -> list[str]:
    """返回命中的规则类别（去重、保序），空列表表示通过。"""
    folded = normalize(text)
    return [name for name, words in RULES.items() if any(word.lower() in folded for word in words)]


def check_mock(text: str) -> None:
    """开发期机审：命中词表即 422。

    :raises ApiError: 422 ``content_rejected``
    """
    if hit_categories(text):
        raise ApiError(422, "content_rejected", REJECT_MESSAGE)


def check_wechat(text: str, openid: str = "") -> None:
    """线上机审（``msgSecCheck``）。

    资质与 access_token 未接通时**失败关闭**：宁可拒绝发布，也不把未审内容放出去。

    :raises ApiError: 503 ``moderation_unavailable``
    """
    raise ApiError(
        503,
        "moderation_unavailable",
        f"内容安全服务尚未接通（openid={openid or '未知'}），暂时无法发布；请稍后重试或联系管理员",
    )


def check_text(text: str, *, provider: str | None = None, openid: str = "") -> None:
    """统一入口：按 provider 分派，调用方无需感知实现。

    :raises ApiError: 422 命中违规；503 provider 不可用
    """
    name = (provider or moderation_provider()).strip().lower()
    if name == "wechat":
        check_wechat(text, openid)
    else:
        check_mock(text)
