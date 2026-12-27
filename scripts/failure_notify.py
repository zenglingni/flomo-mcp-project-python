#!/usr/bin/env python3
"""构建失败通知：只在流水线失败时被调用（工作流里由 `if: failure()` 决定）。

数据来源与降级策略（任何一项拿不到都不抛异常，只标注「未获取」）：
- 失败阶段：Actions Jobs API 的 step 结论；
- 测试失败数：`junit-report` 制品里的 JUnit XML，缺失时回退解析 pytest 日志的 `N failed`；
- 覆盖率：pytest 日志里的 `TOTAL ... 98%` 行；
- 执行日志与堆栈：Actions 日志 zip，落盘到 `notification/run-logs/` 并抽取 Traceback 片段；
- 缺陷单：仓库变量 `DEFECT_TRACKER_URL`（可含 {title}/{run_url} 占位符），未配置时回退到
  GitHub「预填内容的建单链接」。

通知渠道：`NOTIFY_WEBHOOK_URL`（未配置只告警，不失败）；同时写 Job Summary 与 payload.json，
供无 webhook 的场景直接查看或由其他系统消费。
"""
from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Iterable

NOTIFY_DIR = Path(os.getenv("NOTIFY_DIR", "notification"))
API_URL = os.getenv("GITHUB_API_URL", "https://api.github.com").rstrip("/")
TOKEN = os.getenv("GITHUB_TOKEN") or ""
REPO = os.getenv("GITHUB_REPOSITORY", "")
SERVER = os.getenv("GITHUB_SERVER_URL", "https://github.com")
RUN_ID = os.getenv("GITHUB_RUN_ID", "")
RUN_NUMBER = os.getenv("GITHUB_RUN_NUMBER", "")
WORKFLOW = os.getenv("GITHUB_WORKFLOW", "workflow")
SHA = os.getenv("GITHUB_SHA", "")
BRANCH = os.getenv("GITHUB_HEAD_REF") or os.getenv("GITHUB_REF_NAME", "")
ACTOR = os.getenv("GITHUB_ACTOR", "")
RUN_URL = f"{SERVER}/{REPO}/actions/runs/{RUN_ID}" if REPO and RUN_ID else ""
WEBHOOK = os.getenv("NOTIFY_WEBHOOK_URL", "")
WEBHOOK_TYPE = os.getenv("NOTIFY_WEBHOOK_TYPE", "text").lower()
DEFECT_TEMPLATE = os.getenv("DEFECT_TRACKER_URL", "")


def warn(message: str) -> None:
    print(f"::warning::{message}", file=sys.stderr)


# --------------------------------------------------------------------------- 解析（纯函数）
def parse_junit_failures(paths: Iterable[Path]) -> dict[str, int] | None:
    """统计 JUnit XML 里的失败用例数（failures + errors）与用例总数。

    :return: ``{"failed": n, "total": n}``；没有可用 XML 时返回 None
    """
    failed = total = 0
    found = False
    for path in paths:
        try:
            root = ET.parse(path).getroot()
        except Exception:  # noqa: BLE001 - 损坏的报告不应阻断通知
            continue
        found = True
        suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
        for suite in suites:
            total += int(suite.get("tests") or 0)
            failed += int(suite.get("failures") or 0) + int(suite.get("errors") or 0)
    return {"failed": failed, "total": total} if found else None


def parse_pytest_failure_count(text: str) -> int | None:
    """从 pytest 结尾摘要里取失败数（无 JUnit 时的兜底）。"""
    matches = re.findall(r"(\d+) failed", text)
    return max(int(value) for value in matches) if matches else None


def parse_coverage(text: str) -> str | None:
    """从覆盖率报告里取 TOTAL 行的百分比。"""
    match = re.search(r"TOTAL\s+\d+\s+\d+\s+(\d+(?:\.\d+)?)%", text)
    return f"{match.group(1)}%" if match else None


def extract_traceback(text: str, limit: int = 4000) -> str:
    """截取最后一个 Traceback 块（含异常链），没有则返回空串。"""
    index = text.rfind("Traceback (most recent call last):")
    if index < 0:
        return ""
    return text[index:][-limit:]


def failed_stages(jobs_payload: dict[str, Any]) -> tuple[list[str], list[str], list[dict[str, str]]]:
    """从 Jobs API 响应里提取失败作业、失败 step 名称与日志文件相对路径。

    :return: (失败作业名列表, 失败 step 名称列表, [{"job","step"}...])
    """
    jobs: list[str] = []
    steps: list[str] = []
    pairs: list[dict[str, str]] = []
    for job in jobs_payload.get("jobs", []):
        if job.get("conclusion") != "failure":
            continue
        job_name = job.get("name", "unknown-job")
        jobs.append(job_name)
        for step in job.get("steps", []):
            if step.get("conclusion") == "failure":
                steps.append(f"{job_name} / {step.get('name', 'unknown-step')}")
                pairs.append({"job": job_name, "step": step.get("name", "unknown-step")})
    return jobs, steps, pairs


def build_defect_url(title: str, run_url: str, *, repo: str = "", template: str = "") -> str:
    """生成缺陷单链接：优先用模板，否则回退到预填内容的 GitHub 建单页。"""
    if template:
        return template.replace("{title}", urllib.parse.quote(title)).replace("{run_url}", run_url)
    if not repo:
        return ""
    query = urllib.parse.urlencode(
        {"title": f"[CI] {title}", "body": f"流水线失败：{run_url}", "labels": "ci-failure"}
    )
    return f"{SERVER}/{repo}/issues/new?{query}"


def webhook_body(markdown: str, title: str, kind: str) -> dict[str, Any]:
    """按渠道类型组装请求体：text（默认）/ dingtalk / feishu。"""
    if kind == "dingtalk":
        return {"msgtype": "markdown", "markdown": {"title": title, "text": markdown}}
    if kind == "feishu":
        return {"msg_type": "text", "content": {"text": markdown}}
    return {"text": markdown}


def render_markdown(payload: dict[str, Any]) -> str:
    """渲染通知正文（同时用于 webhook 与 Job Summary）。"""
    lines = [f"## ❌ {payload['title']}", ""]
    lines.append(f"- 仓库：`{payload['repo']}`")
    lines.append(f"- 分支：`{payload['branch']}`")
    lines.append(f"- 提交：`{payload['commit'][:12]}`（{payload['author']}，触发者 {payload['actor']}）")
    lines.append(f"- 失败作业：{', '.join(payload['failed_jobs']) or '未获取'}")
    lines.append(f"- 失败阶段：{', '.join(payload['failed_steps']) or '未获取'}")
    tests = payload["failed_tests"]
    lines.append(
        f"- 测试失败用例：{tests['failed']} 个"
        + (f"（共 {tests['total']} 个）" if tests.get("total") else "（未生成 JUnit 报告）")
    )
    lines.append(f"- 代码覆盖率：{payload['coverage'] or '未获取'}")
    lines.append("")
    lines.append("### 相关链接")
    lines.append(f"- 运行详情：{payload['run_url']}")
    lines.append(f"- 测试报告：{payload['report_url']}")
    lines.append(f"- 缺陷单：{payload['defect_url'] or '未配置缺陷系统'}")
    lines.append(f"- 完整日志：{payload['logs_note']}")
    lines.append("")
    if payload["traceback"]:
        lines.append("### 错误堆栈（摘录）")
        lines.append("```text")
        lines.append(payload["traceback"])
        lines.append("```")
        lines.append("")
    lines.append("<details><summary>失败阶段日志（截取最后 120 行）</summary>")
    lines.append("")
    lines.append("```text")
    lines.append(payload["log_excerpt"] or "未获取日志")
    lines.append("```")
    lines.append("</details>")
    return "\n".join(lines)


# --------------------------------------------------------------------------- 网络
class _StripAuthOnCrossHost(urllib.request.HTTPRedirectHandler):
    """制品/日志下载会 302 到对象存储，跨域必须去掉 Authorization。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None:
            if urllib.parse.urlsplit(req.full_url).netloc != urllib.parse.urlsplit(newurl).netloc:
                new_req.remove_header("Authorization")
                new_req.remove_header("authorization")
        return new_req


def api_get(url: str, accept: str = "application/vnd.github+json") -> bytes:
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Accept": accept,
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "ci-failure-notify",
        },
    )
    opener = urllib.request.build_opener(_StripAuthOnCrossHost)
    with opener.open(request, timeout=30) as response:
        return response.read()


def fetch_failed_stages() -> tuple[list[str], list[str], list[dict[str, str]]]:
    if not (TOKEN and REPO and RUN_ID):
        warn("缺少 Token/仓库/RunId，失败阶段改为未获取")
        return [], [], []
    payload = json.loads(api_get(f"{API_URL}/repos/{REPO}/actions/runs/{RUN_ID}/jobs?per_page=100"))
    return failed_stages(payload)


def fetch_logs() -> dict[str, str]:
    """下载并解压运行日志，返回 {日志内路径: 文本}。"""
    if not (TOKEN and REPO and RUN_ID):
        return {}
    blob = api_get(f"{API_URL}/repos/{REPO}/actions/runs/{RUN_ID}/logs")
    texts: dict[str, str] = {}
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        for name in archive.namelist():
            if name.endswith("/") or not name.endswith(".txt"):
                continue
            try:
                texts[name] = archive.read(name).decode("utf-8", errors="replace")
            except Exception:  # noqa: BLE001 - 单文件损坏不影响其他日志
                continue
    return texts


def pick_failed_logs(
    logs: dict[str, str], pairs: list[dict[str, str]]
) -> tuple[str, list[str]]:
    """按失败 step 精确匹配日志文件；匹配不到时回退到含 FAILED/Traceback 的文件。"""
    chosen: list[tuple[str, str]] = []
    for pair in pairs:
        needle = pair["step"].replace("-", "_")
        for name, text in logs.items():
            if pair["job"] in name and (pair["step"] in name or needle in name):
                chosen.append((name, text))
    if not chosen:
        chosen = [(name, text) for name, text in logs.items() if "Traceback" in text or "FAILED" in text]
    excerpt = "\n".join("\n".join(text.splitlines()[-120:]) for _, text in chosen)
    return excerpt[-12000:], [name for name, _ in chosen]


def commit_author() -> str:
    try:
        out = subprocess.run(
            ["git", "log", "-1", "--format=%an <%ae>"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        return out or ACTOR
    except Exception:  # noqa: BLE001 - 无 git 环境时退回触发者
        return ACTOR


def gather_context() -> dict[str, Any]:
    """汇总构造通知所需的全部数据（失败阶段/用例数/覆盖率/日志/链接）。"""
    NOTIFY_DIR.mkdir(parents=True, exist_ok=True)
    junit_paths = list(NOTIFY_DIR.glob("artifacts/**/*.xml"))
    junit = parse_junit_failures(junit_paths)

    failed_jobs, failed_steps, pairs = ([], [], [])
    logs: dict[str, str] = {}
    try:
        failed_jobs, failed_steps, pairs = fetch_failed_stages()
        logs = fetch_logs()
    except Exception as exc:  # noqa: BLE001 - 通知链路不能反噬流水线
        warn(f"读取运行日志/阶段失败：{exc}")

    # 日志落盘，便于在 artifact 中查看完整内容
    if logs:
        for name, text in logs.items():
            target = NOTIFY_DIR / "run-logs" / name.replace("/", "__")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")

    excerpt, used_files = pick_failed_logs(logs, pairs)
    joined = "\n".join(logs.values())
    coverage = parse_coverage(joined)
    failed_count = (junit or {}).get("failed")
    if failed_count is None:
        failed_count = parse_pytest_failure_count(joined) or 0

    title = f"CI 失败 · {WORKFLOW} #{RUN_NUMBER} · {BRANCH}"
    return {
        "title": title,
        "repo": REPO,
        "branch": BRANCH or "unknown",
        "commit": SHA,
        "author": commit_author(),
        "actor": ACTOR,
        "run_url": RUN_URL,
        "report_url": f"{RUN_URL}#artifacts" if RUN_URL else "",
        "defect_url": build_defect_url(title, RUN_URL, repo=REPO, template=DEFECT_TEMPLATE),
        "failed_jobs": failed_jobs,
        "failed_steps": failed_steps,
        "failed_tests": {"failed": int(failed_count), "total": (junit or {}).get("total", 0)},
        "coverage": coverage,
        "log_excerpt": excerpt,
        "traceback": extract_traceback(joined),
        "log_files": used_files,
        "logs_note": f"完整日志见 artifact `failure-notification`（run-logs/，共 {len(logs)} 个文件）",
    }


def send_webhook(markdown: str, title: str) -> bool:
    """发送 webhook；未配置或发送失败都只告警，返回是否成功。"""
    if not WEBHOOK:
        warn("未配置 NOTIFY_WEBHOOK_URL，仅写 Job Summary 与 artifact")
        return False
    body = json.dumps(webhook_body(markdown, title, WEBHOOK_TYPE), ensure_ascii=False).encode()
    request = urllib.request.Request(
        WEBHOOK, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            print(f"通知已发送，HTTP {response.status}")
        return True
    except Exception as exc:  # noqa: BLE001 - 通知失败不能把流水线状态改写成别的样子
        warn(f"通知发送失败：{exc}")
        return False


def main() -> int:
    payload = gather_context()
    markdown = render_markdown(payload)

    (NOTIFY_DIR / "payload.json").write_text(
        json.dumps({**payload, "markdown": markdown}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (NOTIFY_DIR / "notification.md").write_text(markdown + "\n", encoding="utf-8")

    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(markdown + "\n")
    print(markdown)

    payload["notified"] = send_webhook(markdown, payload["title"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
