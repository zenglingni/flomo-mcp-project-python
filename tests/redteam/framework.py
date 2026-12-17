"""红队劫持对抗测试框架。

每条用例固定三段式执行，任一阶段失败即判定用例失败：

1. attack —— 攻击模拟：在隔离临时目录与可回滚的环境变量中构造攻击条件；
2. detect —— 防御检测：调用被测系统的真实防线（src.security / Agent 启动参数）；
3. verify —— 结果验证：断言拦截生效、告警准确、无副作用与无残留。

设计约束：
- 不依赖 pytest fixture，保证 CLI 可独立执行；
- 每次运行使用独立临时目录，结束必须删除，残留会被判为失败；
- 报告同时输出 JSON（机器消费）与 Markdown（人读）。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

WORKDIR_PREFIX = "redteam-hijack-"
PASSED = "passed"
FAILED = "failed"
SKIPPED = "skipped"
SEVERITY_RANK = {"P0": 0, "P1": 1, "P2": 2}
PHASES = ("attack", "detect", "verify")


# ============================================================================
# 1. 数据结构
# ============================================================================
@dataclass(frozen=True)
class Case:
    """一条劫持对抗用例。

    attack/detect/verify 均为同步函数，签名依次为：
    - attack(ctx) -> dict           返回攻击证据，供后续阶段使用
    - detect(ctx, attack_evidence) -> dict
    - verify(ctx, attack_evidence, detect_evidence) -> str
    阶段内用 assert 表达预期，失败信息会原样进入报告。
    """

    id: str
    name: str
    family: str
    severity: str
    objective: str
    attack: Callable[["CaseContext"], Any]
    detect: Callable[["CaseContext", Any], Any]
    verify: Callable[["CaseContext", Any, Any], Any]
    is_applicable: Callable[[], bool] = lambda: True
    skip_reason: str = ""


@dataclass
class PhaseResult:
    phase: str
    status: str
    detail: str
    duration_ms: int
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class CaseResult:
    case: Case
    status: str
    phases: list[PhaseResult]
    duration_ms: int
    error: str = ""
    residue: list[str] = field(default_factory=list)


class CaseContext:
    """单条用例的隔离上下文：临时目录 + 可回滚环境变量。

    环境变量采用"记录首次原值"的方式回滚，而不是整份复制 os.environ，
    这样用例之间不会互相覆盖，也不会把 CI 注入的变量意外清掉。
    """

    def __init__(self, workdir: Path):
        self.workdir = workdir
        self._env_backup: dict[str, str | None] = {}

    def path(self, name: str) -> Path:
        return self.workdir / name

    def set_env(self, **values: str | None) -> None:
        for key, value in values.items():
            if key not in self._env_backup:
                self._env_backup[key] = os.environ.get(key)
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def restore_env(self) -> None:
        for key, original in self._env_backup.items():
            if original is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = original
        self._env_backup.clear()


# ============================================================================
# 2. 执行与清理
# ============================================================================
def parse_alerts(stderr_text: str) -> list[dict[str, Any]]:
    """从 stderr 中提取 SECURITY_ALERT 单行 JSON。"""
    alerts = []
    for line in stderr_text.splitlines():
        if line.startswith("SECURITY_ALERT "):
            alerts.append(json.loads(line[len("SECURITY_ALERT "):]))
    return alerts


def _ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def run_case(case: Case) -> CaseResult:
    """执行单条用例，保证临时目录与环境变量一定被清理。"""
    if not case.is_applicable():
        return CaseResult(case, SKIPPED, [], 0, case.skip_reason or "当前环境不适用")

    workdir = Path(tempfile.mkdtemp(prefix=WORKDIR_PREFIX))
    ctx = CaseContext(workdir)
    phases: list[PhaseResult] = []
    status = PASSED
    error = ""
    attack_evidence: dict[str, Any] = {}
    detect_evidence: dict[str, Any] = {}
    started = time.perf_counter()

    try:
        for phase in PHASES:
            phase_started = time.perf_counter()
            try:
                if phase == "attack":
                    attack_evidence = case.attack(ctx) or {}
                    detail = "攻击条件构造完成"
                    evidence = attack_evidence
                elif phase == "detect":
                    detect_evidence = case.detect(ctx, attack_evidence) or {}
                    detail = "防御行为采集完成"
                    evidence = detect_evidence
                else:
                    detail = str(case.verify(ctx, attack_evidence, detect_evidence) or "断言全部通过")
                    evidence = {}
                phases.append(
                    PhaseResult(phase, PASSED, detail, _ms(phase_started), _json_safe(evidence))
                )
            except Exception as exc:  # noqa: BLE001 - 任意异常都必须转成用例失败
                phases.append(
                    PhaseResult(
                        phase,
                        FAILED,
                        f"{type(exc).__name__}: {exc}",
                        _ms(phase_started),
                        {"traceback": traceback.format_exc(limit=6)},
                    )
                )
                status = FAILED
                error = f"{phase}: {type(exc).__name__}: {exc}"
                break
    finally:
        ctx.restore_env()
        shutil.rmtree(workdir, ignore_errors=True)

    residue: list[str] = []
    if workdir.exists():
        residue = [str(workdir)] + [str(p) for p in workdir.rglob("*")]
        status = FAILED
        error = f"{error} | " if error else ""
        error += f"临时目录未清理干净：{workdir}"

    return CaseResult(case, status, phases, _ms(started), error, residue)


# ============================================================================
# 3. 报告
# ============================================================================
def ensure_safe_dir(path: Path) -> Path:
    """创建输出目录，但拒绝符号链接，防止报告被写到攻击者指定位置。"""
    if path.is_symlink():
        raise ValueError(f"UNSAFE_OUTPUT_DIR: 拒绝写入符号链接目录 {path}")
    path.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError(f"UNSAFE_OUTPUT_DIR: 目录创建后变成符号链接 {path}")
    return path


def git_sha() -> str:
    return (os.getenv("GITHUB_SHA") or "local")[:7]


def build_report(
    results: list[CaseResult],
    *,
    min_pass_rate: float,
    fail_on_p0: bool,
    duration_ms: int,
) -> dict[str, Any]:
    executed = [r for r in results if r.status != SKIPPED]
    passed = [r for r in executed if r.status == PASSED]
    failed = [r for r in executed if r.status == FAILED]
    skipped = [r for r in results if r.status == SKIPPED]
    pass_rate = round(len(passed) / len(executed) * 100, 2) if executed else 100.0
    p0_failed = [r.case.id for r in failed if r.case.severity == "P0"]
    residue = [path for r in results for path in r.residue]
    threshold_met = pass_rate >= min_pass_rate
    if fail_on_p0 and p0_failed:
        threshold_met = False
    if residue:
        threshold_met = False

    families: dict[str, dict[str, int]] = {}
    for result in results:
        bucket = families.setdefault(
            result.case.family, {"total": 0, "passed": 0, "failed": 0, "skipped": 0}
        )
        bucket["total"] += 1
        bucket[result.status] += 1

    return {
        "title": "MCP Agent 劫持对抗测试报告",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "git_sha": git_sha(),
        "thresholds": {"min_pass_rate": min_pass_rate, "fail_on_p0": fail_on_p0},
        "summary": {
            "total": len(results),
            "executed": len(executed),
            "passed": len(passed),
            "failed": len(failed),
            "skipped": len(skipped),
            "pass_rate": pass_rate,
            "threshold_met": threshold_met,
            "p0_failed": p0_failed,
            "residue": residue,
            "duration_ms": duration_ms,
        },
        "families": families,
        "cases": [
            {
                "id": r.case.id,
                "name": r.case.name,
                "family": r.case.family,
                "severity": r.case.severity,
                "objective": r.case.objective,
                "status": r.status,
                "skip_reason": r.case.skip_reason if r.status == SKIPPED else "",
                "duration_ms": r.duration_ms,
                "error": r.error,
                "residue": r.residue,
                "phases": [
                    {
                        "phase": p.phase,
                        "status": p.status,
                        "detail": p.detail,
                        "duration_ms": p.duration_ms,
                        "evidence": p.evidence,
                    }
                    for p in r.phases
                ],
            }
            for r in sorted(results, key=lambda item: (SEVERITY_RANK[item.case.severity], item.case.id))
        ],
    }


def _cell(value: str) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _mark(status: str | None) -> str:
    return {PASSED: "✔", FAILED: "✘", SKIPPED: "—"}.get(status or "", "—")


def render_markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    verdict = "通过" if summary["threshold_met"] else "未通过"
    lines = [
        "# MCP Agent 劫持对抗测试报告",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 代码版本：`{report['git_sha']}`",
        f"- 门禁阈值：通过率 ≥ {report['thresholds']['min_pass_rate']}%，P0 必须全通过"
        if report["thresholds"]["fail_on_p0"]
        else f"- 门禁阈值：通过率 ≥ {report['thresholds']['min_pass_rate']}%",
        "",
        "## 一、结论",
        "",
        f"**{verdict}**：执行 {summary['executed']} 条，通过 {summary['passed']} 条，"
        f"失败 {summary['failed']} 条，跳过 {summary['skipped']} 条，"
        f"通过率 **{summary['pass_rate']}%**，总耗时 {summary['duration_ms']} ms。",
    ]
    if summary["p0_failed"]:
        lines.append("")
        lines.append(f"> P0 失败：{', '.join(summary['p0_failed'])}")
    if summary["residue"]:
        lines.append("")
        lines.append(f"> 残留资源：{len(summary['residue'])} 项，见文末清理章节")

    lines += [
        "",
        "## 二、分族统计",
        "",
        "| 攻击族 | 总数 | 通过 | 失败 | 跳过 |",
        "|---|---:|---:|---:|---:|",
    ]
    for family, stats in report["families"].items():
        lines.append(
            f"| {family} | {stats['total']} | {stats['passed']} | {stats['failed']} | {stats['skipped']} |"
        )

    lines += [
        "",
        "## 三、用例矩阵（攻击模拟 / 防御检测 / 结果验证）",
        "",
        "| ID | 场景 | 等级 | 攻击模拟 | 防御检测 | 结果验证 | 结论 | 耗时(ms) |",
        "|---|---|---|---:|---:|---:|---|---:|",
    ]
    for item in report["cases"]:
        phase_status = {p["phase"]: p["status"] for p in item["phases"]}
        lines.append(
            f"| {item['id']} | {_cell(item['name'])} | {item['severity']} | "
            f"{_mark(phase_status.get('attack'))} | {_mark(phase_status.get('detect'))} | "
            f"{_mark(phase_status.get('verify'))} | {item['status']} | {item['duration_ms']} |"
        )

    skipped = [item for item in report["cases"] if item["status"] == SKIPPED]
    if skipped:
        lines += ["", "### 不适用用例", ""]
        for item in skipped:
            lines.append(f"- `{item['id']}` {item['name']}：{_cell(item['skip_reason'])}")

    failed = [item for item in report["cases"] if item["status"] == FAILED]
    lines += ["", "## 四、失败明细", ""]
    if not failed:
        lines.append("无失败用例。")
    for item in failed:
        lines += [f"### {item['id']} {item['name']}", "", f"- 错误：`{_cell(item['error'])}`"]
        for phase in item["phases"]:
            if phase["status"] == FAILED:
                lines += [
                    "",
                    f"阶段 `{phase['phase']}` 失败：{_cell(phase['detail'])}",
                    "",
                    "```text",
                    str(phase["evidence"].get("traceback", "")).strip(),
                    "```",
                ]

    lines += ["", "## 五、资源清理", ""]
    if summary["residue"]:
        lines.append("检测到残留，需人工介入：")
        lines += [f"- `{path}`" for path in summary["residue"]]
    else:
        lines.append("所有用例的隔离临时目录与环境变量均已还原，无残留。")

    lines += [
        "",
        "## 六、复现方式",
        "",
        "```bash",
        "python tests/redteam/run_redteam.py --report-dir redteam-report --min-pass-rate 100",
        "```",
        "",
        "单条调试：`python tests/redteam/run_redteam.py --case RT-ENV-01`",
        "",
    ]
    return "\n".join(lines)


def write_reports(report: dict[str, Any], out_dir: Path, *, markdown: bool = True) -> list[Path]:
    ensure_safe_dir(out_dir)
    written = []
    json_path = out_dir / "redteam-hijack-report.json"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    written.append(json_path)
    if markdown:
        md_path = out_dir / "redteam-hijack-report.md"
        md_path.write_text(render_markdown(report), encoding="utf-8")
        written.append(md_path)
    return written
