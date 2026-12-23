"""接口契约：统一响应封装、业务异常与 pydantic 入参模型。

字段级校验全部放这里（长度、枚举、年份区间），唯一性/状态跃迁在 service 层判。
"""
from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator

from alumni_miniapp.config import (
    GRAD_YEARS,
    MAX_BODY_CHARS,
    MAX_DEPT_CHARS,
    MAX_DM_CHARS,
)

Name30 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]
Body1000 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_BODY_CHARS)]
Dm200 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_DM_CHARS)]
Dept30 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_DEPT_CHARS)]


class ApiError(Exception):
    """业务异常：由 app 的异常处理器统一转成 ``{"ok":false,"code","message"}``。

    ``message`` 必须写清「发生了什么 + 怎么办」，前端直接展示给用户。
    """

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def ok(data: Any = None) -> dict[str, Any]:
    """成功响应体。"""
    return {"ok": True, "data": data}


class InviteCheckIn(BaseModel):
    code: Name30


class ConsentIn(BaseModel):
    doc_version: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class ProfileIn(BaseModel):
    """认证资料：只收院系与毕业届，姓名/证件号一律不收集。"""

    dept: Dept30
    grad_year: int

    @field_validator("grad_year")
    @classmethod
    def _check_grad_year(cls, value: int) -> int:
        if value not in GRAD_YEARS:
            raise ValueError(f"毕业年份只接受 {'/'.join(str(y) for y in GRAD_YEARS)} 届")
        return value


class PostIn(BaseModel):
    body: Body1000
    kind: Literal["post", "job"] = "post"


class JobIn(BaseModel):
    body: Body1000
    company: Name30
    title: Name30
    city: Name30
    years: Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)] = ""


class CommentIn(BaseModel):
    body: Body1000


class DmIn(BaseModel):
    body: Dm200


class ReportIn(BaseModel):
    target_type: Literal["post", "comment", "user"]
    target_id: int = Field(ge=1)
    level: Literal["spam", "abuse", "privacy"]
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ""


class BlockIn(BaseModel):
    blocked_id: int = Field(ge=1)


class AdminReviewIn(BaseModel):
    decision: Literal["approve", "reject"]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ""
