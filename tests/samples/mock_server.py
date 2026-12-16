"""
@file tests/samples/mock_server.py
@desc 样本生成专用 MCP Server 启动器：真实 server 代码 + 注入数据集。

一、为什么需要它
    本项目 search/read/delete 走 src/flomo.py 的内存数据，默认只有 3 条笔记。
    无论跑多少次 trace，去重后的独立样本上限约 18 条，撑不起 100+ 样本的评估。
    本启动器不修改 src/ 任何代码，只在 import server 之前替换
    FlomoClient._mock_database，从而用真实 MCP stdio 协议链路产出足够多样的返回文本。

二、为什么放在 tests/samples 而不是 src/
    它只服务于"生成评估样本"，不属于产品能力。放在 src/ 会让生产代码背上测试后门；
    放在 tests/ 下即使用错也影响不到线上。

三、用法
    FIXTURE=tests/samples/fixture-60-notes.json \
    FLOMO_API_URL=https://mock.test \
    python tests/samples/mock_server.py

    FIXTURE 未设置时回落到同目录的 fixture-60-notes.json。

四、注意
    文件名不以 test_ 开头，pytest 不会收集它；
    它只负责"起一个带数据集的 Server"，驱动会话、落盘 trace 由调用方（测试或脚本）完成。
"""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC_DIR = HERE.parent.parent / "src"

# 💡 必须先让 src 在 sys.path 上，否则下面 `from flomo import ...` 在非 pytest 环境会失败
sys.path.insert(0, str(SRC_DIR))

from flomo import FlomoClient  # noqa: E402  # 依赖上面的 sys.path 注入，顺序不能提前

fixture_path = Path(os.getenv("FIXTURE") or HERE / "fixture-60-notes.json")
if not fixture_path.is_file():
    raise SystemExit(f"数据集文件不存在: {fixture_path}")

# 💡 关键的一步：import server 之前替换类级数据。
# server.py 里的工具通过 get_client() 新建 FlomoClient，而 _mock_database 是类属性，
# 因此这里赋值后所有工具调用都会读这份注入数据。
FlomoClient._mock_database = json.loads(fixture_path.read_text(encoding="utf-8"))

import server  # noqa: E402  # 必须在数据注入之后 import，否则工具注册时就绑定了旧数据

if __name__ == "__main__":
    server.mcp.run(transport="stdio")
