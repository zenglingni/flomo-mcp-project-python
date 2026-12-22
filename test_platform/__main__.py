"""启动入口：``python -m test_platform --port 8080``。

单独成文件是为了让 ``--allow-public`` 的安全判定集中在启动路径上，
而不是散落在 create_app 里（测试要能构造非回环场景但不真的监听）。
"""
from __future__ import annotations

import argparse
import sys

import uvicorn

from test_platform.app import create_app
from test_platform.config import DEFAULT_DB, is_loopback


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """解析启动参数；``argv`` 可注入，便于测试构造非回环地址场景。"""
    parser = argparse.ArgumentParser(description="flomo-MCP 用例测试平台")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--db", default=str(DEFAULT_DB))
    # 默认只监听回环；要对外暴露必须显式确认，避免误把平台开到公网
    parser.add_argument("--allow-public", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """启动服务；绑定非回环地址时必须显式 ``--allow-public``。

    :return: 0 正常退出，2 安全校验拒绝启动（便于脚本区分"拒绝"与"崩溃"）
    """
    args = parse_args(argv)
    if not is_loopback(args.host) and not args.allow_public:
        print(
            f"SECURITY_ALERT 拒绝绑定非回环地址 {args.host}；如确需对外暴露请追加 --allow-public",
            file=sys.stderr,
        )
        return 2
    app = create_app(args.db)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":  # pragma: no cover - 由 uvicorn 接管
    raise SystemExit(main())
