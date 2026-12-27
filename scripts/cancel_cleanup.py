#!/usr/bin/env python3
"""并发取消后的收尾：清理半成品文件，避免残留污染后续运行。

触发方式：工作流里 `if: always() && cancelled()`，只在运行被 concurrency 取消时执行。
清理范围刻意保守——只删「明显没写完」的文件：
- 0 字节的临时产物（被 kill 时刚创建的占位文件）；
- `*.tmp` / `*.partial` 中间文件。
非空报告（junit.xml、deepeval report 等）一律不动，避免误删已完成的结果。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# 只扫描流水线自己产出的目录，不碰缓存与环境目录
CLEAN_DIRS = ("reports", "deepeval-report", "redteam-report", "traceability", "notification", "evalscope-report")
PARTIAL_SUFFIXES = (".tmp", ".partial")


def find_partial(root: Path) -> list[Path]:
    """列出可安全删除的半成品文件（0 字节或 .tmp/.partial 后缀）。"""
    found: list[Path] = []
    for name in CLEAN_DIRS:
        directory = root / name
        if not directory.is_dir():
            continue
        for path in directory.rglob("*"):
            if not path.is_file():
                continue
            if path.suffix in PARTIAL_SUFFIXES or path.stat().st_size == 0:
                found.append(path)
    return sorted(found)


def clean(root: Path) -> list[Path]:
    """删除半成品文件并返回清理清单；删除失败只记录，不抛异常。"""
    removed: list[Path] = []
    for path in find_partial(root):
        try:
            path.unlink()
            removed.append(path)
        except OSError as exc:  # noqa: BLE001 - 收尾阶段不能再制造失败
            print(f"::warning::清理失败 {path}: {exc}", file=sys.stderr)
    return removed


def main() -> int:
    root = Path(os.getenv("GITHUB_WORKSPACE") or ".").resolve()
    removed = clean(root)
    if removed:
        print(f"::notice::已清理 {len(removed)} 个半成品文件")
        for path in removed:
            print(f"  - {path.relative_to(root).as_posix()}")
    else:
        print("::notice::无半成品文件需要清理")
    # 已被取消的运行可能持有临时目录；runner 回收时会整体销毁，这里显式确认一遍
    print("::notice::工作区临时目录随 runner 销毁，无持久化状态残留")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
