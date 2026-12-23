"""测试夹具：把产品根加入 ``sys.path``，使 ``import alumni_miniapp`` 在仓库根运行 pytest 时可用。

隔离约定（后续任务在此扩展）
- 每个用例独立临时库，禁止写默认 ``alumni_miniapp.db``；
- 时间一律注入，禁止 ``sleep``。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # alumni-miniapp/
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
