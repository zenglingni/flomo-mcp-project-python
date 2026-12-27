#!/usr/bin/env python3
"""智能增量测试：按本次提交的变更范围，决定流水线该跑哪些测试。

设计要点：
1. 纯函数分层：``classify`` 只做路径归类，``decide`` 只做策略判定，二者都不碰 git 与网络，
   便于单元测试穷举各种变更组合（见 tests/test_change_scope.py）；
2. 兜底优先全量：拿不到 diff（新分支、浅克隆、强制推送）或依赖清单变更时，一律按全量执行，
   宁可贵一点，也不能漏测；
3. 输出即契约：结果写入 ``$GITHUB_OUTPUT``，流水线用 ``steps.scope.outputs.xxx`` 控制步骤，
   同时在日志与 Job Summary 里说明「为什么触发 / 为什么跳过」。

分类优先级（自上而下，命中即停）：docs → security → deepeval → alumni → core → other。
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
from typing import Iterable

# --------------------------------------------------------------------------- 路径规则
# 每项 (正则, 分类)：按顺序匹配，命中即停。
# 顺序很关键：配置清单（requirements*.txt）必须先于「文档 .txt」规则，否则会被误判为文档。
PATH_RULES: list[tuple[str, str]] = [
    # 1) 安全相关：触发红队对抗与渗透流程
    (r"^src/security\.py$", "security"),
    (r"^tests/redteam/", "security"),
    (r"^\.github/actions/redteam-hijack/", "security"),
    (r"^\.github/workflows/redteam-nightly\.yml$", "security"),
    # 2) 评测资产：资产完整性校验 + 用例有效性验证
    (r"^deepeval_test/", "deepeval"),
    (r"^evals/", "deepeval"),
    (r"^tests/samples/", "deepeval"),
    # 3) 非核心模块：校友小程序（独立产品、独立测试集）
    (r"^alumni-miniapp/alumni_miniapp/", "alumni"),
    (r"^alumni-miniapp/miniprogram/", "alumni"),
    (r"^alumni-miniapp/requirements\.txt$", "alumni"),
    # 4) 核心链路：根配置 / src / tests / CI 自身（改 CI 需全量自证）
    (r"^(requirements[^/]*\.txt|pyproject\.toml|pytest\.ini|ruff\.toml|setup\.cfg|tox\.ini|conftest\.py)$", "core"),
    (r"^(src|tests)/", "core"),
    (r"^\.github/", "core"),
    (r"^scripts/", "core"),
    # 5) 文档：只改这些时跳过业务与性能测试
    (r"^(docs|specs|notes)/", "docs"),
    (r"^(ui-prototype|alumni-miniapp/ui-prototype)/", "docs"),
    (r"\.(md|rst|txt)$", "docs"),
    (r"\.(png|jpg|jpeg|gif|svg)$", "docs"),
    (r"^LICENSE", "docs"),
]

# 依赖与配置变更：影响所有测试的可信度，直接判为全量
FULL_RUN_RULES = (
    r"^(requirements[^/]*\.txt|pyproject\.toml|pytest\.ini|ruff\.toml|setup\.cfg|tox\.ini)$",
    r"^alumni-miniapp/requirements\.txt$",
)

CATEGORY_LABELS = {
    "docs": "文档",
    "security": "安全相关代码",
    "deepeval": "评测资产",
    "alumni": "校友小程序模块",
    "core": "核心链路",
    "other": "其他（无 CI 覆盖）",
}


def classify(paths: Iterable[str]) -> dict[str, list[str]]:
    """把文件路径归类。

    :param paths: git diff 得到的文件路径（相对仓库根目录，posix 分隔符）
    :return: {分类: [文件...]}；未知路径归入 other，不丢弃信息
    """
    grouped: dict[str, list[str]] = {}
    for raw in paths:
        path = raw.strip().replace("\\", "/")
        while path.startswith("./"):
            path = path[2:]
        path = path.lstrip("/")
        if not path:
            continue
        category = "other"
        for pattern, name in PATH_RULES:
            if re.search(pattern, path):
                category = name
                break
        grouped.setdefault(category, []).append(path)
    return grouped


def _is_full_trigger(grouped: dict[str, list[str]]) -> bool:
    """依赖清单这类「一改就全量」的文件是否出现。"""
    for files in grouped.values():
        for path in files:
            if any(re.search(pattern, path) for pattern in FULL_RUN_RULES):
                return True
    return False


def decide(
    grouped: dict[str, list[str]],
    *,
    force_full: bool = False,
    diff_unknown: bool = False,
    is_tag: bool = False,
) -> dict[str, object]:
    """根据分类结果给出执行决策。

    :param grouped: ``classify`` 的输出
    :param force_full: 手动 workflow_dispatch 强制全量
    :param diff_unknown: 无法获取 diff（新分支/浅克隆/强推），按全量兜底
    :param is_tag: 标签发布事件，按全量兜底
    :return: 各开关 + 是否全量 + 是否仅文档 + 决策原因
    """
    categories = set(grouped)
    file_count = sum(len(files) for files in grouped.values())

    reasons: list[str] = []
    full = force_full or diff_unknown or is_tag or _is_full_trigger(grouped)
    if force_full:
        reasons.append("手动强制全量")
    if diff_unknown:
        reasons.append("无法获取变更范围，按全量兜底")
    if is_tag:
        reasons.append("标签发布事件，按全量执行")
    if _is_full_trigger(grouped):
        reasons.append("依赖/配置文件变更")

    docs_only = (not full) and bool(file_count) and categories <= {"docs"}
    run_core = full or bool(categories & {"core", "security"}) or "deepeval" in categories
    # deepeval 变更也要跑核心套件里的评测接入层单测，因此与 run_core 同源，
    # 单独保留一个开关便于以后收窄粒度。
    run_deepeval = full or "deepeval" in categories or "core" in categories or "security" in categories
    run_alumni = full or "alumni" in categories
    security = full or "security" in categories

    if docs_only:
        reasons.append("仅文档变更，跳过业务与性能测试")

    return {
        "full": full,
        "docs_only": docs_only,
        "run_core": run_core,
        "run_deepeval": run_deepeval,
        "run_alumni": run_alumni,
        "security": security,
        "reason": "；".join(reasons) or "按变更范围增量执行",
    }


# --------------------------------------------------------------------------- git 采集
def git_changed_files(event: str, before: str, base_ref: str) -> tuple[list[str], bool]:
    """取本次变更文件列表。

    :return: (文件列表, 是否无法确定范围)；无法确定时调用方应全量兜底
    """
    if event == "pull_request":
        target = f"origin/{base_ref}" if base_ref else "origin/main"
        cmd = ["git", "diff", "--name-only", "--no-renames", f"{target}...HEAD"]
    elif event == "push":
        if not before or set(before) == {"0"}:
            return [], True
        cmd = ["git", "diff", "--name-only", "--no-renames", before, "HEAD"]
    else:  # workflow_dispatch 等手动触发：与上一提交比较，必要时靠 force_full 兜底
        cmd = ["git", "diff", "--name-only", "--no-renames", "HEAD~1", "HEAD"]

    try:
        output = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
    except (subprocess.CalledProcessError, FileNotFoundError):
        return [], True
    return [line.strip() for line in output.splitlines() if line.strip()], False


# --------------------------------------------------------------------------- 输出
def emit_outputs(result: dict[str, object]) -> None:
    """写入 $GITHUB_OUTPUT；本地运行时只打印，便于自检。"""
    target = os.getenv("GITHUB_OUTPUT")
    lines = [f"{key}={str(value).lower() if isinstance(value, bool) else value}"
             for key, value in result.items()
             if key != "reason"]
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    for line in lines:
        print(f"::notice::scope {line}")


def render_report(grouped: dict[str, list[str]], result: dict[str, object]) -> str:
    """渲染 Job Summary：本次触发什么、跳过什么、为什么。"""
    lines = ["## 智能增量测试范围", ""]
    lines.append(f"- 决策：{'全量' if result['full'] else '增量'}")
    lines.append(f"- 原因：{result['reason']}")
    lines.append(f"- 变更文件：{sum(len(v) for v in grouped.values())} 个")
    lines.append("")
    lines.append("| 环节 | 是否执行 |")
    lines.append("| --- | :---: |")
    for key, label in [
        ("run_core", "核心回归（tests/ + deepeval_test/tests）"),
        ("run_deepeval", "评测门禁（离线门禁 + L5 资产校验）"),
        ("run_alumni", "校友小程序测试（alumni_miniapp/tests）"),
        ("security", "红队安全扫描 / 渗透流程"),
    ]:
        lines.append(f"| {label} | {'✅ 触发' if result[key] else '⏭️ 跳过'} |")
    lines.append("")
    if grouped:
        lines.append("| 分类 | 文件 |")
        lines.append("| --- | --- |")
        for category, files in sorted(grouped.items()):
            shown = "<br>".join(f"`{f}`" for f in files[:8])
            more = f"<br>…另有 {len(files) - 8} 个" if len(files) > 8 else ""
            lines.append(f"| {CATEGORY_LABELS.get(category, category)} | {shown}{more} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="按变更范围决定 CI 测试范围")
    parser.add_argument("--event", default=os.getenv("GITHUB_EVENT_NAME", ""))
    parser.add_argument("--before", default="")
    parser.add_argument("--base-ref", default="")
    parser.add_argument("--force-full", default="false")
    parser.add_argument("--ref", default=os.getenv("GITHUB_REF", ""))
    parser.add_argument("--files", nargs="*", help="手工指定文件列表（调试用，跳过 git diff）")
    args = parser.parse_args(argv)

    if args.files:
        files, unknown = args.files, False
    else:
        files, unknown = git_changed_files(args.event, args.before, args.base_ref)

    grouped = classify(files)
    result = decide(
        grouped,
        force_full=str(args.force_full).lower() == "true",
        diff_unknown=unknown,
        is_tag=args.ref.startswith("refs/tags/"),
    )
    if unknown:
        print("::warning::无法获取变更范围，本次按全量测试执行")

    emit_outputs(result)
    report = render_report(grouped, result)
    print(report)
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(report + "\n")
    # 让用户在日志里一眼看到跳过了什么
    if not result["run_core"] and not result["run_alumni"] and not result["security"]:
        print("::notice::本次未触发任何测试环节（仅文档或无覆盖路径变更）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
