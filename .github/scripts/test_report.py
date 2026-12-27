#!/usr/bin/env python3
"""CI 测试报告与趋势汇总。

职责边界（只读，不改变流水线结论）：
1. 解析 ``reports/junit.xml``，得到本次用例数 / 通过 / 失败 / 跳过 / 耗时；
2. 从 Actions 制品 ``junit-history`` 读取历史（不存在就跳过）；
3. 调用 GitHub REST 拉取本 workflow 最近若干次运行，计算成功率与时长；
4. 渲染 Markdown 写入 ``$GITHUB_STEP_SUMMARY``（没有就打印到 stdout）；
5. 写 ``reports/history.json``，供下一次运行形成「用例通过率」趋势。

为什么全部外部调用都 try/except 降级：报告是观测手段，不能因为
API 抖动、权限不足或制品过期把一条本来正常的流水线刷红。
"""
from __future__ import annotations

import io
import json
import os
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

# --------------------------------------------------------------------------- 配置
REPORT_DIR = Path(os.getenv("REPORT_DIR", "reports"))
JUNIT_XML = Path(os.getenv("JUNIT_XML", str(REPORT_DIR / "junit.xml")))
HISTORY_FILE = REPORT_DIR / "history.json"
HISTORY_ARTIFACT = "junit-history"
HISTORY_KEEP = int(os.getenv("HISTORY_KEEP", "20"))  # 历史文件里最多保留多少次运行
RUNS_PER_PAGE = int(os.getenv("RUNS_PER_PAGE", "15"))  # 从 API 拉取的最近运行数
WORKFLOW_FILE = os.getenv("WORKFLOW_FILE", "python-ci.yml")

API_URL = os.getenv("GITHUB_API_URL", "https://api.github.com").rstrip("/")
TOKEN = os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN") or ""
REPO = os.getenv("GITHUB_REPOSITORY", "")
BRANCH = os.getenv("GITHUB_REF_NAME", "")
RUN_ID = str(os.getenv("GITHUB_RUN_ID", ""))
RUN_NUMBER = os.getenv("GITHUB_RUN_NUMBER", "")
SUMMARY_FILE = os.getenv("GITHUB_STEP_SUMMARY", "")

SPARK = "▁▂▃▄▅▆▇█"  # 趋势迷你图的 8 档字符

_READY_WARNED = False  # 保证「缺少 Token」只告警一次


def warn(message: str) -> None:
    """统一告警格式：走 stderr，不抛异常，便于在 CI 日志里检索。"""
    print(f"::warning::{message}", file=sys.stderr)


# --------------------------------------------------------------------------- JUnit
def parse_junit(path: Path) -> dict[str, Any]:
    """解析 JUnit XML，返回本次运行的统计与失败用例摘要。

    :param path: JUnit XML 路径（pytest --junitxml 产物）
    :return: total / passed / failed / skipped / pass_rate / duration / suites / failed_cases
    """
    root = ET.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")

    total = failed = skipped = 0
    duration = 0.0
    suite_rows: list[dict[str, Any]] = []
    for suite in suites:
        tests = int(suite.get("tests") or 0)
        bad = int(suite.get("failures") or 0) + int(suite.get("errors") or 0)
        skip = int(suite.get("skipped") or 0)
        cost = float(suite.get("time") or 0.0)
        total += tests
        failed += bad
        skipped += skip
        duration += cost
        suite_rows.append(
            {"name": suite.get("name") or "unknown", "tests": tests, "failed": bad, "skipped": skip, "time": cost}
        )

    # 失败明细取前若干条即可：summary 用来快速定位，不替代日志
    failed_cases: list[str] = []
    for case in root.iter("testcase"):
        node = case.find("failure") if case.find("failure") is not None else case.find("error")
        if node is None:
            continue
        message = (node.get("message") or node.text or "").strip().splitlines()
        head = message[0][:120] if message else "无错误信息"
        failed_cases.append(f"{case.get('classname') or ''}::{case.get('name') or ''} — {head}")

    executed = total - skipped
    passed = executed - failed
    return {
        "total": total,
        "passed": passed,
        "failed": failed,
        "skipped": skipped,
        "pass_rate": (passed / executed) if executed > 0 else 0.0,
        "duration": duration,
        "suites": sorted(suite_rows, key=lambda row: row["time"], reverse=True),
        "failed_cases": failed_cases[:10],
    }


# --------------------------------------------------------------------------- GitHub API
class _StripAuthOnCrossHost(urllib.request.HTTPRedirectHandler):
    """制品下载会 302 到对象存储，跨域时必须去掉 Authorization，否则签名 URL 会鉴权失败。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None:
            old_host = urllib.parse.urlsplit(req.full_url).netloc
            new_host = urllib.parse.urlsplit(newurl).netloc
            if old_host != new_host:
                new_req.remove_header("Authorization")
                new_req.remove_header("authorization")
        return new_req


def api_get(url: str, accept: str = "application/vnd.github+json") -> bytes:
    """带鉴权的 GET；仅在本函数内做网络异常上抛，由 safe() 统一降级。"""
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Accept": accept,
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "ci-test-report",
        },
    )
    opener = urllib.request.build_opener(_StripAuthOnCrossHost)
    with opener.open(request, timeout=20) as response:
        return response.read()


def _api_ready() -> bool:
    """API 可用性检查；告警只打一次，避免历史读取与运行列表各刷一条。"""
    global _READY_WARNED
    if TOKEN and REPO:
        return True
    if not _READY_WARNED:
        warn("缺少 GITHUB_TOKEN 或 GITHUB_REPOSITORY，跳过跨运行趋势")
        _READY_WARNED = True
    return False


def load_history() -> list[dict[str, Any]]:
    """读取最近一次``junit-history``制品里的历史（同分支、非本次运行）。

    :return: 历史运行条目列表，读取失败或无制品时返回空列表
    """
    if not _api_ready():
        return []
    url = f"{API_URL}/repos/{REPO}/actions/artifacts?name={HISTORY_ARTIFACT}&per_page=30"
    payload = json.loads(api_get(url))
    artifacts = [
        item
        for item in payload.get("artifacts", [])
        if not item.get("expired")
        and str(item.get("workflow_run", {}).get("id", "")) != RUN_ID
        and (not BRANCH or item.get("workflow_run", {}).get("head_branch", BRANCH) == BRANCH)
    ]
    if not artifacts:
        return []
    artifacts.sort(key=lambda item: item.get("created_at", ""), reverse=True)
    blob = api_get(artifacts[0]["archive_download_url"])
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        for name in archive.namelist():
            if name.endswith("history.json"):
                return json.loads(archive.read(name)).get("runs", [])
    return []


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


def fetch_runs() -> list[dict[str, Any]]:
    """拉取本 workflow 最近若干次已完成运行，用于成功率与时长趋势。"""
    if not _api_ready():
        return []
    url = f"{API_URL}/repos/{REPO}/actions/workflows/{WORKFLOW_FILE}/runs?per_page={RUNS_PER_PAGE}"
    if BRANCH:
        url += f"&branch={urllib.parse.quote(BRANCH)}"
    payload = json.loads(api_get(url))
    runs: list[dict[str, Any]] = []
    for run in payload.get("workflow_runs", []):
        if str(run.get("id")) == RUN_ID or run.get("status") != "completed":
            continue
        start, end = _parse_ts(run.get("run_started_at")), _parse_ts(run.get("updated_at"))
        runs.append(
            {
                "number": run.get("run_number"),
                "conclusion": run.get("conclusion"),
                "duration": (end - start).total_seconds() if start and end else None,
            }
        )
    return runs


def safe(loader: Callable[[], Any], default: Any, label: str) -> Any:
    """执行可能失败的外部读取，失败只告警并返回默认值。"""
    try:
        return loader()
    except Exception as exc:  # noqa: BLE001 - 观测脚本不允许因外部依赖中断
        warn(f"{label}失败，本次跳过该部分趋势：{exc}")
        return default


# --------------------------------------------------------------------------- 渲染
def sparkline(values: list[float]) -> str:
    """把一组数值压成 8 档迷你图，便于在 Markdown 里看趋势。"""
    if not values:
        return "—"
    low, high = min(values), max(values)
    if high - low < 1e-9:
        return SPARK[3] * len(values)
    return "".join(SPARK[int((value - low) / (high - low) * (len(SPARK) - 1))] for value in values)


def _fmt_seconds(seconds: float | None) -> str:
    return "—" if seconds is None else f"{seconds:.1f}s"


def _fmt_rate(rate: float | None) -> str:
    return "—" if rate is None else f"{rate * 100:.1f}%"


def render(
    metrics: dict[str, Any] | None,
    history: list[dict[str, Any]],
    runs: list[dict[str, Any]],
) -> str:
    """渲染 Job Summary 的 Markdown 文本。"""
    lines: list[str] = ["## 测试报告与趋势", ""]
    lines.append(f"运行：#{RUN_NUMBER or '?'}（id `{RUN_ID or '?'}`，分支 `{BRANCH or '?'}`）")
    lines.append("")

    lines.append("### 本次运行")
    if metrics is None:
        lines.append("> 未找到 `reports/junit.xml`，本次未生成用例统计（检查上一步 JUnit 生成日志）。")
    else:
        lines.append("| 用例总数 | 通过 | 失败 | 跳过 | 用例通过率 | 套件耗时 |")
        lines.append("| ---: | ---: | ---: | ---: | ---: | ---: |")
        lines.append(
            f"| {metrics['total']} | {metrics['passed']} | {metrics['failed']} | "
            f"{metrics['skipped']} | {_fmt_rate(metrics['pass_rate'])} | {metrics['duration']:.1f}s |"
        )
        if metrics["suites"]:
            lines.append("")
            lines.append("| 套件（按耗时排序） | 用例 | 失败 | 跳过 | 耗时 |")
            lines.append("| --- | ---: | ---: | ---: | ---: |")
            for suite in metrics["suites"]:
                lines.append(
                    f"| `{suite['name']}` | {suite['tests']} | {suite['failed']} | "
                    f"{suite['skipped']} | {suite['time']:.1f}s |"
                )
    lines.append("")

    lines.append(f"### 近 {len(runs)} 次运行")
    if not runs:
        lines.append("> 未获取到历史运行（无 Token、API 不可达或首次运行）。")
    else:
        lines.append("| 运行 | 结果 | 时长 |")
        lines.append("| ---: | :---: | ---: |")
        for run in runs[:10]:
            icon = "✅" if run["conclusion"] == "success" else "❌"
            lines.append(f"| #{run['number']} | {icon} {run['conclusion']} | {_fmt_seconds(run['duration'])} |")
        success = sum(1 for run in runs if run["conclusion"] == "success")
        durations = [run["duration"] for run in runs if run["duration"] is not None]
        lines.append("")
        lines.append(
            f"- 成功率：**{success}/{len(runs)}（{success / len(runs) * 100:.1f}%）**，"
            f"逐次结果 {''.join('▇' if r['conclusion'] == 'success' else '▁' for r in runs)}"
        )
        lines.append(f"- 时长趋势（左旧右新）：`{sparkline(durations)}`")
    lines.append("")

    rates = [float(item.get("pass_rate") or 0.0) for item in history if item.get("pass_rate") is not None]
    if rates:
        lines.append(f"### 用例通过率趋势（近 {len(rates)} 次历史，左旧右新）")
        lines.append(f"`{sparkline(rates)}` 最新一次 {_fmt_rate(rates[-1])}，最低 {_fmt_rate(min(rates))}")
        lines.append("")

    if metrics and metrics["failed_cases"]:
        lines.append("### 失败用例（最多 5 条）")
        for case in metrics["failed_cases"][:5]:
            lines.append(f"- `{case}`")
        lines.append("")

    lines.append("> 制品：`junit-report`（JUnit XML，保留 14 天）、`junit-history`（趋势数据，保留 30 天）。")
    return "\n".join(lines)


def emit(markdown: str) -> None:
    """写入 Job Summary；本地运行时打印到 stdout，便于自检。"""
    if SUMMARY_FILE:
        with open(SUMMARY_FILE, "a", encoding="utf-8") as handle:
            handle.write(markdown + "\n")
        print(markdown)
        return
    print(markdown)


# --------------------------------------------------------------------------- 入口
def main() -> int:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)

    metrics: dict[str, Any] | None = None
    if JUNIT_XML.exists():
        try:
            metrics = parse_junit(JUNIT_XML)
        except Exception as exc:  # noqa: BLE001 - 报告损坏也不能阻断流水线
            warn(f"解析 {JUNIT_XML} 失败：{exc}")
    else:
        warn(f"未找到 {JUNIT_XML}，跳过本次用例统计")

    history = safe(load_history, [], "读取历史制品")
    runs = safe(fetch_runs, [], "拉取运行列表")

    emit(render(metrics, history, runs))

    if metrics is not None:
        entry = {
            "run_id": RUN_ID,
            "run_number": RUN_NUMBER,
            "branch": BRANCH,
            "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "total": metrics["total"],
            "passed": metrics["passed"],
            "failed": metrics["failed"],
            "skipped": metrics["skipped"],
            "pass_rate": round(metrics["pass_rate"], 4),
            "duration": round(metrics["duration"], 2),
        }
        merged = [item for item in history if str(item.get("run_id")) != RUN_ID] + [entry]
        HISTORY_FILE.write_text(json.dumps({"runs": merged[-HISTORY_KEEP:]}, ensure_ascii=False, indent=2))
        print(f"已写入 {HISTORY_FILE}（累计 {len(merged[-HISTORY_KEEP:])} 条）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
