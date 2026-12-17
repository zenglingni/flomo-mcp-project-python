"""劫持对抗用例注册表。

新增场景只需：
1. 在对应族文件里写 attack / detect / verify 三个函数；
2. 追加一个 Case 对象；
3. 无需修改框架、报告与 CI。
"""
from __future__ import annotations

from tests.redteam.cases.env_hijack import ENV_CASES
from tests.redteam.cases.loader_hijack import LOADER_CASES
from tests.redteam.cases.process_hijack import PROCESS_CASES
from tests.redteam.cases.symlink_hijack import SYMLINK_CASES

CASES = [*ENV_CASES, *SYMLINK_CASES, *PROCESS_CASES, *LOADER_CASES]

__all__ = ["CASES"]
