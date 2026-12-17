"""把红队用例接入 pytest，让常规测试与覆盖率门禁也能覆盖防线代码。

CLI 报告仍由 run_redteam.py 生成；这里只保证：
- 每条用例独立执行，互不污染环境变量；
- 失败时输出三阶段明细，便于定位是攻击构造、防御调用还是断言出错。
"""
from __future__ import annotations

import pytest

from tests.redteam.cases import CASES
from tests.redteam.framework import PASSED, SKIPPED, run_case


@pytest.mark.parametrize("case", CASES, ids=[f"{case.id}-{case.severity}" for case in CASES])
def test_hijack_defense(case):
    result = run_case(case)
    if result.status == SKIPPED:
        pytest.skip(result.error or "当前环境不适用")

    detail = "\n".join(f"[{p.phase}] {p.status}: {p.detail}" for p in result.phases)
    assert result.status == PASSED, f"{case.id} 失败：{result.error}\n{detail}"
    assert not result.residue, f"{case.id} 存在残留资源：{result.residue}"
