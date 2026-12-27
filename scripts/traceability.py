#!/usr/bin/env python3
"""制品与版本追溯：采集构建元数据、归档制品，并与上一次构建对比定位质量回退范畴。

采集原则：
- 只读：不修改仓库、不重跑测试、不改变流水线结论；
- 可追溯：所有版本信息都落成 sha256 指纹，既能快速比对，也能据此定位「变的是代码、
  依赖、模型、Judge、样本还是红队规则」；
- 容错：任何一项拿不到只标注「未获取」并告警，脚本恒 exit 0。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

try:
    from scripts.failure_notify import api_get, parse_coverage
except ModuleNotFoundError:  # 以脚本方式直接运行时（CI 即如此）把仓库根加入 sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from scripts.failure_notify import api_get, parse_coverage

OUT = Path(os.getenv("TRACE_DIR", "traceability"))
REPORTS = OUT / "reports"
DEPS = OUT / "deps"

SERVER = os.getenv("GITHUB_SERVER_URL", "https://github.com")
REPO = os.getenv("GITHUB_REPOSITORY", "")
RUN_ID = os.getenv("GITHUB_RUN_ID", "")
RUN_NUMBER = os.getenv("GITHUB_RUN_NUMBER", "")
WORKFLOW = os.getenv("GITHUB_WORKFLOW", "")
EVENT = os.getenv("GITHUB_EVENT_NAME", "")
SHA = os.getenv("GITHUB_SHA", "")
BRANCH = os.getenv("GITHUB_HEAD_REF") or os.getenv("GITHUB_REF_NAME", "")
REF = os.getenv("GITHUB_REF", "")
ACTOR = os.getenv("GITHUB_ACTOR", "")
MODEL_NAME = os.getenv("DEEPSEEK_MODEL") or "deepseek-chat"
MODEL_BASE = os.getenv("DEEPSEEK_BASE_URL") or "https://api.deepseek.com"
JUDGE_MODEL = os.getenv("LLM_JUDGE_MODEL") or "deepseek-chat"


def warn(message: str) -> None:
    print(f"::warning::{message}", file=sys.stderr)


def short(sha: str, length: int = 12) -> str:
    """取短 SHA 用于文件名与展示。"""
    return (sha or "")[:length]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fingerprint(paths: Iterable[Path], base: Path | None = None) -> dict[str, Any]:
    """对一组文件做「路径 + 内容」联合指纹：任一文件改动都会改变结果。

    :param base: 计算相对路径的基准目录。CI 每台 runner 的检出路径不同，
        只用绝对路径做键会让同一份代码在不同 runner 上指纹不同，必须传仓库根。
    :return: ``{"fingerprint": sha256, "files": {相对路径: 内容 sha256}}``
    """
    files: dict[str, str] = {}
    for path in sorted(paths):
        if path.is_file():
            key = path.relative_to(base).as_posix() if base else path.as_posix()
            files[key] = sha256_file(path)
    joined = "\n".join(f"{name}:{digest}" for name, digest in sorted(files.items()))
    return {"fingerprint": hashlib.sha256(joined.encode()).hexdigest() if files else "", "files": files}


def parse_pin(text: str, package: str) -> str:
    """从 requirements 里取 ``package==x.y.z`` 的版本；没有固定版本时返回声明原文。"""
    match = re.search(rf"^{re.escape(package)}\s*(==|>=|~=)\s*([^#\s]+)", text, re.MULTILINE)
    return f"{match.group(1)}{match.group(2)}" if match else ""


def collect_deps(root: Path) -> dict[str, Any]:
    """依赖清单：声明文件 + 内容指纹；能拿到解析结果时一并归档。"""
    declared = [root / name for name in ("requirements.txt", "requirements-dev.txt", "alumni-miniapp/requirements.txt")]
    existing = [path for path in declared if path.exists()]
    for path in existing:
        DEPS.mkdir(parents=True, exist_ok=True)
        (DEPS / path.name).write_bytes(path.read_bytes())
    data = fingerprint(existing, base=root)
    data["declared"] = [path.relative_to(root).as_posix() for path in existing]

    resolved = DEPS / "resolved-deps.json"
    data["resolved_report"] = resolved.as_posix() if resolved.exists() else ""
    return data


def collect_judge(root: Path) -> dict[str, Any]:
    """Judge 组件：框架版本 + 判分模型 + 判分源码指纹。"""
    requirements = (root / "requirements-dev.txt").read_text() if (root / "requirements-dev.txt").exists() else ""
    sources = [root / p for p in ("deepeval_test/judge.py", "tests/llm_judge.py", "tests/judge_quality_eval.py")]
    data = fingerprint([p for p in sources if p.exists()], base=root)
    data.update(
        {
            "framework": "deepeval",
            "version": parse_pin(requirements, "deepeval") or "未声明",
            "model": JUDGE_MODEL,
        }
    )
    return data


def collect_samples(root: Path) -> dict[str, Any]:
    """评测样本数据集：tests/samples 下全部 JSON 的联合指纹。"""
    samples = sorted((root / "tests" / "samples").rglob("*.json"))
    data = fingerprint(samples, base=root)
    data["count"] = len(samples)
    return data


def collect_rules(root: Path) -> dict[str, Any]:
    """红队规则集：用例、框架与 action 定义的联合指纹。"""
    paths = sorted((root / "tests" / "redteam").rglob("*"))
    paths += [root / ".github/actions/redteam-hijack/action.yml"]
    data = fingerprint(paths, base=root)
    data["count"] = len(data["files"])
    return data


def collect_reports() -> dict[str, Any]:
    """归档测试/评测报告：记录文件清单与哈希，供按构建回溯。"""
    files = []
    for path in sorted(REPORTS.rglob("*")):
        if path.is_file():
            files.append({"path": path.as_posix(), "sha256": sha256_file(path), "size": path.stat().st_size})
    return {"files": files, "count": len(files)}


def collect_coverage() -> dict[str, Any]:
    """覆盖率：从运行日志的 TOTAL 行解析（不重跑测试）。"""
    if not (REPO and RUN_ID):
        return {"value": "未获取", "source": "缺少仓库/运行信息"}
    try:
        import io
        import zipfile

        blob = api_get(f"{os.getenv('GITHUB_API_URL', 'https://api.github.com').rstrip('/')}/repos/{REPO}/actions/runs/{RUN_ID}/logs")
        texts = []
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            for name in archive.namelist():
                if name.endswith(".txt"):
                    texts.append(archive.read(name).decode("utf-8", errors="replace"))
        joined = "\n".join(texts)
        value = parse_coverage(joined)
        coverage_dir = OUT / "coverage"
        coverage_dir.mkdir(parents=True, exist_ok=True)
        lines = [line for line in joined.splitlines() if re.search(r"^(TOTAL|Name)\s", line)]
        (coverage_dir / "coverage-summary.txt").write_text("\n".join(lines), encoding="utf-8")
        return {"value": value or "未获取", "source": "run-logs"}
    except Exception as exc:  # noqa: BLE001 - 追溯数据缺失不能阻断流水线
        warn(f"读取覆盖率失败：{exc}")
        return {"value": "未获取", "source": f"读取失败：{exc}"}


def build_metadata(root: Path) -> dict[str, Any]:
    """组装完整元数据；每个版本维度都带独立指纹，便于跨构建对比。"""
    deps = collect_deps(root)
    judge = collect_judge(root)
    samples = collect_samples(root)
    rules = collect_rules(root)
    return {
        "schema": 1,
        "collected_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "build": {
            "run_id": RUN_ID,
            "run_number": RUN_NUMBER,
            "workflow": WORKFLOW,
            "event": EVENT,
            "url": f"{SERVER}/{REPO}/actions/runs/{RUN_ID}" if REPO else "",
        },
        "git": {"commit": SHA, "commit_short": short(SHA, 7), "branch": BRANCH, "ref": REF, "actor": ACTOR},
        "dependencies": deps,
        "reports": collect_reports(),
        "coverage": collect_coverage(),
        "model": {"name": MODEL_NAME, "base_url": MODEL_BASE, "sdk": "openai"},
        "judge": judge,
        "samples": samples,
        "rules": rules,
        "fingerprints": {
            "commit": SHA,
            "deps": deps["fingerprint"],
            "model": f"{MODEL_NAME}@{MODEL_BASE}",
            "judge": judge["fingerprint"],
            "samples": samples["fingerprint"],
            "rules": rules["fingerprint"],
        },
    }


def categorize(previous: dict[str, Any], current: dict[str, Any]) -> list[dict[str, str]]:
    """对比两次构建的指纹，给出「哪一类变更」的判断。

    :return: [{"category": 中文范畴, "changed": "true"/"false"}...]
    """
    before = (previous or {}).get("fingerprints", {})
    after = current.get("fingerprints", {})
    mapping = [
        ("commit", "代码变更"),
        ("deps", "依赖变更"),
        ("model", "模型变更"),
        ("judge", "Judge 组件变更"),
        ("samples", "评测样本变更"),
        ("rules", "红队规则变更"),
    ]
    diffs = []
    for key, label in mapping:
        diffs.append(
            {
                "category": label,
                "key": key,
                "changed": "true" if before.get(key) != after.get(key) else "false",
                "before": str(before.get(key, "未获取"))[:80],
                "after": str(after.get(key, "未获取"))[:80],
            }
        )
    return diffs


def fetch_previous_metadata() -> dict[str, Any]:
    """从最近一次追溯 artifact 读取元数据（同分支、非本次运行）。"""
    if not (REPO and RUN_ID):
        return {}
    api = os.getenv("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    payload = json.loads(api_get(f"{api}/repos/{REPO}/actions/artifacts?per_page=100"))
    candidates = [
        item
        for item in payload.get("artifacts", [])
        if item.get("name", "").startswith("traceability-")
        and not item.get("expired")
        and str(item.get("workflow_run", {}).get("id", "")) != RUN_ID
        and item.get("workflow_run", {}).get("head_branch") == BRANCH
    ]
    if not candidates:
        return {}
    candidates.sort(key=lambda item: item.get("created_at", ""), reverse=True)
    import io
    import zipfile

    blob = api_get(candidates[0]["archive_download_url"])
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        for name in archive.namelist():
            if name.endswith("metadata.json"):
                return json.loads(archive.read(name))
    return {}


def render_manifest(meta: dict[str, Any], diffs: list[dict[str, str]]) -> str:
    """渲染归档清单：人可读，且包含按构建号/SHA/分支检索所需的键。"""
    lines = ["## 制品与版本追溯", ""]
    lines.append("| 项 | 值 |")
    lines.append("| --- | --- |")
    for label, value in [
        ("构建号", meta["build"]["run_number"]),
        ("流水线", meta["build"]["workflow"]),
        ("触发事件", meta["build"]["event"]),
        ("分支", meta["git"]["branch"]),
        ("commit", meta["git"]["commit"]),
        ("依赖指纹", meta["fingerprints"]["deps"][:16]),
        ("模型", meta["model"]["name"]),
        ("Judge", f"{meta['judge']['framework']} {meta['judge']['version']} / {meta['judge']['model']}"),
        ("评测样本", f"{meta['samples']['count']} 个文件 / {meta['fingerprints']['samples'][:16]}"),
        ("红队规则", f"{meta['rules']['count']} 个文件 / {meta['fingerprints']['rules'][:16]}"),
        ("覆盖率", meta["coverage"]["value"]),
        ("测试报告", f"{meta['reports']['count']} 个文件"),
    ]:
        lines.append(f"| {label} | `{value}` |")
    lines.append("")
    if diffs:
        lines.append("### 与上一次构建对比")
        lines.append("| 维度 | 是否变化 | 之前 | 本次 |")
        lines.append("| --- | :---: | --- | --- |")
        for item in diffs:
            flag = "⚠️ 变化" if item["changed"] == "true" else "一致"
            lines.append(f"| {item['category']} | {flag} | `{item['before']}` | `{item['after']}` |")
        lines.append("")
    lines.append("> 制品名 `traceability-{构建号}-{commit}`，保留 90 天；`metadata.json` 可按构建号 / commit / 分支检索。")
    return "\n".join(lines)


def main() -> int:
    REPORTS.mkdir(parents=True, exist_ok=True)
    root = Path(".").resolve()
    meta = build_metadata(root)

    previous: dict[str, Any] = {}
    try:
        previous = fetch_previous_metadata()
    except Exception as exc:  # noqa: BLE001 - 对比失败不影响归档
        warn(f"读取上一次追溯制品失败：{exc}")
    diffs = categorize(previous, meta) if previous else []

    (OUT / "metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    if diffs:
        (OUT / "diff.json").write_text(json.dumps({"previous_run": previous.get("build"), "diffs": diffs}, ensure_ascii=False, indent=2), encoding="utf-8")

    manifest = render_manifest(meta, diffs)
    (OUT / "manifest.md").write_text(manifest + "\n", encoding="utf-8")
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(manifest + "\n")
    print(manifest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
