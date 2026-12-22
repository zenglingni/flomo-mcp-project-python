"""平台全局配置：路径、令牌常量、执行超时与本地化文案。

设计边界：本模块只持有常量与纯函数，不读写数据库、不感知 Web 框架，
因此可被 app / worker / 测试三方共用，避免"三处各写一份路径"。
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

# 仓库根：test_platform 的上一级。
# 注入 sys.path 是为了让 src / deepeval_test / evals 在子进程与测试中都可导入，
# 无需依赖 pytest.ini 的 pythonpath 配置（不改动既有配置）。
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def load_project_env(env_path: str | Path | None = None) -> None:
    """显式加载项目根目录 `.env`（不覆盖已有环境变量）。

    平台不能依赖 `src.agent_client` 的 import 副作用来拿配置：服务进程从不导入它，
    而余额预检、`_child_env("real")` 都直接读 `os.environ`——不在这里加载，
    真实模式就会被误判成"未配置 Key"。复用 `load_env_safely` 以保持仓库统一的
    环境加载安全口径（拒绝符号链接形式的 `.env`）。
    """
    from src.security import load_env_safely

    load_env_safely(Path(env_path) if env_path else ROOT / ".env")


DEFAULT_DB = ROOT / "test_platform" / "data" / "app.db"
TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
STATIC_DIR = Path(__file__).resolve().parent / "static"

# 工具中文名：界面只显示中文，等宽标识符保留英文原名（与 UI 初稿一致）
TOOL_LABELS = {
    "write_note": "写入笔记",
    "search_note": "搜索笔记",
    "read_note": "读取笔记",
    "delete_note": "删除笔记",
}
TOOLS = tuple(TOOL_LABELS)
CATEGORIES = ("核心功能", "边界场景", "异常处理")
SEVERITIES = ("P0", "P1")

# 执行超时（秒）：单条用例兜底 60s，整批兜底 600s。
# 实测单条约 1s，留足余量避免 CI 抖动误杀。
CASE_TIMEOUT = 60.0
RUN_TIMEOUT = 600.0
WATCHDOG_INTERVAL = 0.2
MODE = "offline"

# 失败建议：三段式（为什么 → 可能原因 → 你可以做什么）。
# 放常量表而不是散落在模板里，便于测试逐条断言"每条都含下一步动作"。
SUGGESTIONS = {
    "missing": (
        "实际少调了工具。可能原因：输入指令里的关键词与「」写法不匹配，或回放规则未覆盖该说法。"
        "你可以：① 对照已有用例改写指令；② 检查期望工具是否勾选正确；③ 重跑一次确认是否稳定复现。"
    ),
    "extra": (
        "实际多调了工具。可能原因：期望工具漏勾，或指令里出现了额外动作。"
        "你可以：① 在期望工具里补勾对应工具；② 把一条指令拆成两条用例。"
    ),
    "no_answer": (
        "没有产生最终回答。可能原因：服务启动失败、执行超时，或模型循环耗尽步数。"
        "你可以：① 看下方原始日志定位失败阶段；② 重跑一次；③ 仍失败请把日志发给开发。"
    ),
    "mismatch": (
        "工具轨迹与期望不一致。可能原因：用例写法与回放规则不符，或期望工具顺序写反。"
        "你可以：① 检查期望工具的先后顺序；② 用已有用例对照写法后重跑。"
    ),
    "env": (
        "执行环境异常，与用例写法无关。可能原因：服务地址未配置、端口被占用或进程被超时终止。"
        "你可以：① 检查配置文件中的服务地址；② 重试一次；③ 仍失败请复制原始日志发给开发。"
    ),
}


def now() -> str:
    """当前时间字符串（本地时区，秒级）。单机内网场景不做 UTC 转换。"""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def fmt_minute(value: str | None) -> str:
    """把完整时间截成列表用的分钟精度。"""
    return (value or "")[:16]


def is_loopback(host: str) -> bool:
    """判断绑定地址是否为回环，非回环启动需要显式开关。"""
    return host in {"127.0.0.1", "localhost", "::1"}
