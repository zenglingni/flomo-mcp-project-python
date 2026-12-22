"""表单校验模型：把用户输入收敛成可入库的用例对象。

设计边界
--------
- 只做字段级校验与规范化（去空格、大写编号、工具去重保序），不查库；
- 错误信息为中文，且键名与表单字段同名，模板据此把错误贴到对应字段下方；
- 唯一性（编号重复）属于业务约束，由 services/cases.py 判定。
"""
from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field, ValidationError, field_validator

from test_platform.config import CATEGORIES, SEVERITIES, TOOLS

ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{2,20}$")


class CaseIn(BaseModel):
    """新建/编辑用例的输入模型。

    字段与 ``EvalCase`` 保持同名同义，种子导入可直接映射；
    只暴露测试人员看得懂的 7 个字段，内部字段（task/latency 预算等）不给默认值以外的手填入口。
    """

    id: str
    name: str
    category: str
    severity: str = "P1"
    input: str
    expected_output: str
    expected_tools: list[str] = Field(default_factory=list)
    max_steps: int = 5
    enabled: bool = True

    @field_validator("id")
    @classmethod
    def _check_id(cls, value: str) -> str:
        """统一大写并限制字符集：编号会出现在 URL 与导出文件名里，不能有空格或中文。"""
        value = (value or "").strip().upper()
        if not ID_PATTERN.match(value):
            raise ValueError("用例编号需为 2–20 位字母、数字、下划线或短横线")
        return value

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        """场景名称限 60 字：列表列宽固定，过长会挤掉后面的状态与操作列。"""
        value = (value or "").strip()
        if not value:
            raise ValueError("场景名称不能为空")
        if len(value) > 60:
            raise ValueError("场景名称不能超过 60 个字符")
        return value

    @field_validator("category")
    @classmethod
    def _check_category(cls, value: str) -> str:
        """类别必须是固定枚举：它是筛选维度的唯一来源，自由文本会让筛选器失效。"""
        if value not in CATEGORIES:
            raise ValueError(f"类别只能是：{' / '.join(CATEGORIES)}")
        return value

    @field_validator("severity")
    @classmethod
    def _check_severity(cls, value: str) -> str:
        """级别只有 P0/P1：P0 参与"整体不通过"门禁，多一级就得多一条判定分支。"""
        if value not in SEVERITIES:
            raise ValueError("级别只能是 P0 或 P1")
        return value

    @field_validator("input")
    @classmethod
    def _check_input(cls, value: str) -> str:
        """输入指令是执行输入本身：空的直接拦，避免跑出"Agent 反问"这类假失败。"""
        value = (value or "").strip()
        if not value:
            raise ValueError("输入指令不能为空：这里要写清楚让 Agent 做什么")
        if len(value) > 2000:
            # 2000 字足够覆盖长文本写入场景；再长会超出模型单轮上下文预算
            raise ValueError("输入指令不能超过 2000 个字符")
        return value

    @field_validator("expected_output")
    @classmethod
    def _check_expected(cls, value: str) -> str:
        """期望结果必须非空：它虽不参与机器判定，但失败时是人工复核的唯一依据。"""
        value = (value or "").strip()
        if not value:
            raise ValueError("期望结果不能为空：写出可判定的期望回答要点")
        if len(value) > 2000:
            raise ValueError("期望结果不能超过 2000 个字符")
        return value

    @field_validator("expected_tools")
    @classmethod
    def _check_tools(cls, value: list[str]) -> list[str]:
        """校验工具名并去重保序。

        去重但不排序的原因：工具调用顺序是判定语义的一部分
        （``search → write`` 与 ``write → search`` 不等价）。
        """
        unknown = [tool for tool in value if tool not in TOOLS]
        if unknown:
            raise ValueError(f"未知工具：{', '.join(unknown)}")
        # 去重但保序：工具调用是有顺序的语义，排序会改变判定结果
        seen: list[str] = []
        for tool in value:
            if tool not in seen:
                seen.append(tool)
        return seen


def parse_form(data: dict[str, Any]) -> tuple[CaseIn | None, dict[str, str]]:
    """把表单字典转成模型。

    :param data: 形如 ``{"id": ..., "tools": [...]}`` 的原始表单值
    :return: (模型或 None, 字段错误字典)。错误字典只保留每个字段的第一条，避免刷屏。
    """
    payload = {
        "id": data.get("id", ""),
        "name": data.get("name", ""),
        "category": data.get("category", ""),
        "severity": data.get("severity", "P1"),
        "input": data.get("input", ""),
        "expected_output": data.get("expected_output", ""),
        "expected_tools": data.get("expected_tools", []),
        "max_steps": data.get("max_steps", 5),
        "enabled": data.get("enabled", True),
    }
    try:
        return CaseIn(**payload), {}
    except ValidationError as exc:
        errors: dict[str, str] = {}
        for item in exc.errors():
            field = str(item["loc"][0]) if item["loc"] else "__all__"
            errors.setdefault(field, str(item["msg"]).replace("Value error, ", ""))
        return None, errors


__all__ = ["CaseIn", "ID_PATTERN", "parse_form"]
