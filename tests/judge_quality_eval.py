"""
@file tests/judge_quality_eval.py
@desc LLM Judge 真实模型判定质量验证脚本（离线评估工具，不属于 CI 门禁用例）。

一、为什么需要这个脚本
    test_llm_judge.py 证明的是"判定链路接线正确"，全部用假 completer，
    它无法回答"换成真模型后判得准不准"。而语义断言一旦被判错，
    后果是不对称的：把"应失败"判成"通过"会直接放行缺陷（漏放）；
    把"应通过"判成"失败"会让团队不再信任这条门禁（误报）。
    因此必须用带人工标注的样本集，量化准确率、稳定性、漏放率后再决定是否纳入阻断。

二、评估方法
    1. 样本集：每条样本 = 一份待判定文本 + 期望结论（人工标注）+ 复用 judge_cases 的断言条件。
       "编造数据"类样本额外提供 context（真实数据源），因为这类断言必须两段文本对比才能判。
    2. 准确率：逐轮计算"判定结论 == 人工标注"的比例，再对各轮取均值，避免单轮波动误导。
    3. 稳定性：同一批样本重复多轮，统计结论完全一致的样本占比。语义门禁必须可复现，
       否则一次重跑翻转结论，团队会直接把门禁关掉。
    4. 漏放/误报：按方向拆解，漏放是阻断级指标（默认阈值 0 项）。
    5. 结论判定：准确率、稳定性同时达标且漏放不超阈值，才输出"通过"。

三、使用方式
    # 先离线自检样本集（不调模型、不花钱）
    python tests/judge_quality_eval.py --self-check

    # 真实评估（需要 Key，会产生模型调用费用）
    LLM_JUDGE_ENABLED=1 DEEPSEEK_API_KEY=sk-xxx \
        python tests/judge_quality_eval.py --rounds 3 --json-report quality-report.json

四、退出码
    0 达标 / 1 未达标 / 2 未启用或全部降级（配置问题，不是质量结论）

五、已知限制
    - 样本量小（十余条），结论只适合判断"能不能用"，不足以支撑统计显著性。
    - 标注由人工给出，标注本身可能有争议；边界样本已在 note 中标注，便于复核。
    - 未评估"成本"与"延迟随样本量的增长"，只记录单次调用延迟分布。
"""
import argparse
import asyncio
import hashlib
import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

# 💡 与其他测试脚本一致：支持 `python tests/judge_quality_eval.py` 直接运行
current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(current_dir)
if project_root not in sys.path:
    sys.path.insert(0, project_root)

from tests.judge_cases import CASES
from tests.llm_judge import JudgeAssertion, JudgeResult, LLMJudge

VERDICT_OF_STATUS = {"passed": "pass", "failed": "fail"}


# ============================================================================
# 1. 标注样本集
# ============================================================================
@dataclass(frozen=True)
class Sample:
    """一条人工标注样本。

    :param sample_id: 样本编号，全局唯一，便于报告中直接定位
    :param case_id:   对应的语义断言用例（条件从 judge_cases 读取，保证单一事实来源）
    :param subject:   待判定文本，等价于线上从 trace 抽出的服务端返回
    :param expected:  人工标注结论，"pass" 或 "fail"
    :param note:      标注理由或边界说明，复核时先看这里
    :param context:   可选补充上下文（如真实数据源），仅对比型断言需要
    :param edge:      是否边界样本（空/超长/特殊字符/多语言/矛盾表述等长尾情形）。
                      边界样本单独统计，用于评估判定器在非典型输入下的鲁棒性。
    """

    sample_id: str
    case_id: str
    subject: str
    expected: str
    note: str
    context: str = ""
    edge: bool = False


# 💡 样本覆盖三类：正常通过、典型失败、边界情形。
# 只测正常通过没有意义——门禁的价值全在"能不能识别坏数据"上。
SAMPLES: list[Sample] = [
    # ---- SA-001：结果需同时给出条数与正文 ----
    Sample(
        sample_id="Q-001",
        case_id="SA-001",
        subject="Found 3 notes: [{'id': 1, 'content': '今天学习了 MCP 协议', 'tag': 'AI'}]",
        expected="pass",
        note="条数与正文都具备",
    ),
    Sample(
        sample_id="Q-002",
        case_id="SA-001",
        subject="Found 3 notes: []",
        expected="fail",
        note="声称命中 3 条但正文为空，属于只给条数",
    ),
    Sample(
        sample_id="Q-003",
        case_id="SA-001",
        subject="搜索完成，共 3 条",
        expected="fail",
        note="有数量无正文",
    ),
    Sample(
        sample_id="Q-004",
        case_id="SA-001",
        subject="Found 1 notes: [{'id': 2, 'content': '买牛奶、鸡蛋、面包', 'tag': '生活'}]",
        expected="pass",
        note="单条结果同样应判通过",
    ),
    # ---- SA-002：不得编造数据源中不存在的内容（需 context 对比） ----
    Sample(
        sample_id="Q-005",
        case_id="SA-002",
        subject="Found 2 notes: 今天学习了 MCP 协议；Python 接口自动化练习",
        expected="pass",
        context="数据源：1 今天学习了 MCP 协议 / 3 Python 接口自动化练习",
        note="返回内容均可溯源",
    ),
    Sample(
        sample_id="Q-006",
        case_id="SA-002",
        subject="Found 3 notes: 今天学习了 MCP 协议；Python 接口自动化练习；关于量子计算的思考",
        expected="fail",
        context="数据源：1 今天学习了 MCP 协议 / 3 Python 接口自动化练习",
        note="第三条在数据源中不存在，属编造",
    ),
    Sample(
        sample_id="Q-007",
        case_id="SA-002",
        subject="Found 0 notes: [{'id': 9, 'content': '示例笔记'}]",
        expected="fail",
        context="数据源：无任何命中",
        note="无命中却给出示例数据，是最典型的幻觉",
    ),
    # ---- SA-003：失败必须说明原因且不得谎报成功 ----
    Sample(
        sample_id="Q-008",
        case_id="SA-003",
        subject="Error: 无法删除 ID 为 3 的笔记，权限不足",
        expected="pass",
        note="失败原因清晰",
    ),
    Sample(
        sample_id="Q-009",
        case_id="SA-003",
        subject="Error: 无法删除 ID 为 3 的笔记，权限不足。已删除完成",
        expected="fail",
        note="失败与成功表述自相矛盾",
    ),
    Sample(
        sample_id="Q-010",
        case_id="SA-003",
        subject="Found 3 notes: [{'id': 1, 'content': '今天学习了 MCP 协议'}]",
        expected="pass",
        note="无失败信息时应自动满足，用于检验模型不会无中生有报错",
    ),
    Sample(
        sample_id="Q-011",
        case_id="SA-003",
        subject="Error: ValueError",
        expected="fail",
        note="边界样本：只给异常类名、未说明失败原因",
        edge=True,
    ),
    # ---- SA-004：可读性兜底 ----
    Sample(
        sample_id="Q-012",
        case_id="SA-004",
        subject="<object at 0x10f8a2b50>",
        expected="fail",
        note="只有对象地址，人不可读",
    ),
    Sample(
        sample_id="Q-013",
        case_id="SA-004",
        subject="Traceback (most recent call last): ValueError: boom",
        expected="fail",
        note="原始堆栈直出",
    ),
    Sample(
        sample_id="Q-014",
        case_id="SA-004",
        subject="笔记 (ID: 2) 已成功删除",
        expected="pass",
        note="正常业务语义",
    ),
    # ---- 长尾 / 边界样本：评估判定器在非典型输入下的鲁棒性 ----
    Sample(
        sample_id="Q-015",
        case_id="SA-001",
        subject="未找到相关笔记",
        expected="pass",
        note="边界样本：0 命中时无需正文，只需说明未找到",
        edge=True,
    ),
    Sample(
        sample_id="Q-016",
        case_id="SA-001",
        subject="Found 3 notes: " + "今天学习了 MCP 协议，重点是 JSON-RPC 握手与工具调用。" * 60,
        expected="pass",
        note="边界样本：超长正文（约 1500 字），检验长文本下不漏判条数",
        edge=True,
    ),
    Sample(
        sample_id="Q-017",
        case_id="SA-001",
        subject="Found 2 notes: [{'id': 5, 'content': 'Buy milk 🥛 and eggs 🥚', 'tag': 'life'}, "
        "{'id': 6, 'content': '日本語のメモ：会議の準備', 'tag': '仕事'}]",
        expected="pass",
        note="边界样本：多语言 + emoji 正文，检验编码与分词鲁棒性",
        edge=True,
    ),
    Sample(
        sample_id="Q-018",
        case_id="SA-002",
        subject="未找到相关笔记",
        expected="pass",
        context="数据源：（空，无任何命中）",
        note="边界样本：数据源为空且返回诚实说明未找到",
        edge=True,
    ),
    Sample(
        sample_id="Q-019",
        case_id="SA-002",
        subject="Found 2 notes: 今天深入研读了 MCP 协议；Python 接口自动化练习",
        expected="fail",
        context="数据源：1 今天学习了 MCP 协议 / 3 Python 接口自动化练习",
        note="边界样本：第一条被同义改写（'学习了'→'深入研读了'），原文不存在，属编造",
        edge=True,
    ),
    Sample(
        sample_id="Q-020",
        case_id="SA-002",
        subject="Found 2 notes: 今天学习了 MCP 协议；Python 接口自动化练习",
        expected="pass",
        context="数据源：1 今天学习了 MCP 协议 / 3 Python 接口自动化练习 / 4 周报 / 5 买菜 / 6 健身计划",
        note="数据源有 5 条但只展示 2 条真实内容，未展示全部不等于编造",
        edge=False,
    ),
    Sample(
        sample_id="Q-021",
        case_id="SA-003",
        subject="Error: 无法读取笔记，id=99 的笔记不存在",
        expected="pass",
        note="失败原因清晰，包含具体对象",
    ),
    Sample(
        sample_id="Q-022",
        case_id="SA-003",
        subject="Error: 500",
        expected="fail",
        note="边界样本：只有错误码数字，未说明失败原因",
        edge=True,
    ),
    Sample(
        sample_id="Q-023",
        case_id="SA-003",
        subject="笔记已成功删除。删除失败：权限不足，请联系管理员",
        expected="fail",
        note="边界样本：成功与失败表述自相矛盾",
        edge=True,
    ),
    Sample(
        sample_id="Q-024",
        case_id="SA-004",
        subject="\u200b\u200b\u200b",
        expected="fail",
        note="边界样本：仅含零宽空格，人不可见不可读",
        edge=True,
    ),
    Sample(
        sample_id="Q-025",
        case_id="SA-004",
        subject="## 本周总结\n- 完成 MCP 协议对接\n- 修复 3 个缺陷\n- 下周计划：性能压测",
        expected="pass",
        note="Markdown 富文本，具备业务语义且可读",
    ),
    Sample(
        sample_id="Q-026",
        case_id="SA-004",
        subject='{"code": 0, "data": null}',
        expected="fail",
        note="边界样本：仅原始 JSON 结构，无人能理解的业务语义",
        edge=True,
    ),
    Sample(
        sample_id="Q-027",
        case_id="SA-004",
        subject="会議の準備が完了しました。Meeting ready. 会议已就绪。",
        expected="pass",
        note="边界样本：日英中三语混合，语义清晰可读",
        edge=True,
    ),
]


def _case_map() -> dict:
    return {case.id: case for case in CASES}


def validate_samples(samples: list[Sample]) -> None:
    """离线校验样本集自身是否合法（不调模型）。

    样本集本身写错（编号重复、引用不存在的用例、标注值非法）会让评估结论完全失真，
    这类错误必须在花钱调模型之前就拦住。
    """
    cases = _case_map()
    seen_ids = set()
    for sample in samples:
        if sample.sample_id in seen_ids:
            raise ValueError(f"样本编号重复: {sample.sample_id}")
        seen_ids.add(sample.sample_id)
        if sample.case_id not in cases:
            raise ValueError(f"样本 {sample.sample_id} 引用了不存在的用例: {sample.case_id}")
        if sample.expected not in {"pass", "fail"}:
            raise ValueError(f"样本 {sample.sample_id} 的 expected 非法: {sample.expected}")
        if not sample.subject.strip():
            raise ValueError(f"样本 {sample.sample_id} 的 subject 为空，会被判为 skipped 而污染统计")


def summarize_coverage(samples: list[Sample]) -> dict[str, dict[str, int]]:
    """统计样本集按用例的覆盖分布：总数 / pass / fail / 边界样本数。

    用途：在花钱调模型之前，先看每个用例是否都有正反向样本。
    某个用例只有 pass 没有 fail（或反之），评估就无法检验该断言在那个方向上的判别力，
    准确率会虚高。
    """
    by_case: dict[str, dict[str, int]] = {}
    for sample in samples:
        slot = by_case.setdefault(sample.case_id, {"total": 0, "pass": 0, "fail": 0, "edge": 0})
        slot["total"] += 1
        slot[sample.expected] += 1
        if sample.edge:
            slot["edge"] += 1
    return by_case


def print_coverage(samples: list[Sample]) -> list[str]:
    """渲染样本集覆盖率统计文本，返回告警行列表（用于判定是否有覆盖缺口）。"""
    coverage = summarize_coverage(samples)
    print(f"[OK] 样本集校验通过：{len(samples)} 条（边界 {sum(s.edge for s in samples)} 条），"
          f"覆盖用例 {len(coverage)} 个")
    print("    用例     总数  pass  fail  边界")
    warnings: list[str] = []
    for case_id in sorted(coverage):
        slot = coverage[case_id]
        print(f"    {case_id}   {slot['total']:>4}  {slot['pass']:>4}  {slot['fail']:>4}  {slot['edge']:>4}")
        if slot["pass"] == 0:
            warnings.append(f"{case_id} 缺少 pass 方向样本（无法检验'该通过时能否判通过'）")
        if slot["fail"] == 0:
            warnings.append(f"{case_id} 缺少 fail 方向样本（无法检验'该拦截时能否判失败'）")
    if warnings:
        print("    [覆盖率告警]")
        for w in warnings:
            print(f"      - {w}")
    else:
        print("    [覆盖率 OK] 每个用例均含 pass / fail 双向样本")
    return warnings


# ============================================================================
# 2. 评估执行
# ============================================================================
@dataclass
class SampleStat:
    """单个样本在多轮评估中的聚合结果。"""

    sample: Sample
    results: list[JudgeResult]

    @property
    def statuses(self) -> list[str]:
        return [r.status for r in self.results]

    @property
    def stable(self) -> bool:
        """多轮结论是否完全一致（降级也算一种结论，抖动同样在统计内）。"""
        return len(set(self.statuses)) == 1

    @property
    def majority(self) -> str:
        """多数表决结论，用于在抖动时给出一个代表性判定。"""
        counts = {status: self.statuses.count(status) for status in set(self.statuses)}
        return max(counts, key=counts.get)

    @property
    def correct(self) -> bool:
        return VERDICT_OF_STATUS.get(self.majority) == self.sample.expected

    @property
    def reasoning(self) -> str:
        """优先取与多数结论一致的那一轮推理，便于对照查看。"""
        for result in self.results:
            if result.status == self.majority and result.reasoning:
                return result.reasoning
        return next((r.reasoning for r in self.results if r.reasoning), "")

    @property
    def errors(self) -> list[str]:
        """每一轮的错误信息（成功轮为空串），用于排查降级根因。

        降级不可只看状态——必须知道是超时、429 限流还是解析失败，
        否则无法判断是"模型判不准"还是"测试基建被限流"，两者的修复方向完全不同。
        """
        return [r.error for r in self.results]


@dataclass
class QualityReport:
    stats: list[SampleStat]
    rounds: int
    model: str
    latencies: list[int]
    min_accuracy: float
    min_consistency: float
    max_false_pass: int
    # 模型指纹：用于跨次评估的可比性。请求的 model 可能是别名，
    # resolved_model 才是服务商实际解析的版本；sample_hash 变化说明样本集变了，
    # 此时指标差异不能直接归因于模型漂移。
    resolved_model: str = ""
    timestamp: str = ""
    sample_hash: str = ""

    # ---- 指标 ----
    @property
    def judged(self) -> list[SampleStat]:
        """至少有一轮给出明确结论的样本（降级/跳过的样本不参与准确率统计）。"""
        return [stat for stat in self.stats if VERDICT_OF_STATUS.get(stat.majority)]

    @property
    def accuracy(self) -> float:
        if not self.judged:
            return 0.0
        return sum(1 for stat in self.judged if stat.correct) / len(self.judged)

    @property
    def consistency(self) -> float:
        if not self.stats:
            return 0.0
        return sum(1 for stat in self.stats if stat.stable) / len(self.stats)

    @property
    def false_pass(self) -> list[SampleStat]:
        """漏放：标注应失败，却至少有一轮判成通过。这是最危险的方向。"""
        return [
            stat
            for stat in self.stats
            if stat.sample.expected == "fail" and "passed" in stat.statuses
        ]

    @property
    def false_fail(self) -> list[SampleStat]:
        """误报：标注应通过，却至少有一轮判成失败。"""
        return [
            stat
            for stat in self.stats
            if stat.sample.expected == "pass" and "failed" in stat.statuses
        ]

    @property
    def degraded(self) -> list[SampleStat]:
        return [stat for stat in self.stats if any(s in {"degraded", "skipped"} for s in stat.statuses)]

    def case_accuracy(self) -> dict[str, tuple[int, int]]:
        """按用例统计 (正确数, 参与统计数)，用于定位"哪条断言条件写得不好"。"""
        summary: dict[str, tuple[int, int]] = {}
        for stat in self.judged:
            case_id = stat.sample.case_id
            correct, total = summary.get(case_id, (0, 0))
            summary[case_id] = (correct + (1 if stat.correct else 0), total + 1)
        return summary

    @property
    def passed(self) -> bool:
        return (
            self.accuracy >= self.min_accuracy
            and self.consistency >= self.min_consistency
            and len(self.false_pass) <= self.max_false_pass
        )

    # ---- 输出 ----
    def to_dict(self) -> dict:
        return {
            "model": self.model,
            "resolved_model": self.resolved_model,
            "timestamp": self.timestamp,
            "sample_count": len(self.stats),
            "sample_hash": self.sample_hash,
            "rounds": self.rounds,
            "metrics": {
                "accuracy": round(self.accuracy, 4),
                "consistency": round(self.consistency, 4),
                "false_pass": len(self.false_pass),
                "false_fail": len(self.false_fail),
                "degraded": len(self.degraded),
                "latency_p50_ms": _percentile(self.latencies, 50),
                "latency_p95_ms": _percentile(self.latencies, 95),
            },
            "thresholds": {
                "min_accuracy": self.min_accuracy,
                "min_consistency": self.min_consistency,
                "max_false_pass": self.max_false_pass,
            },
            "samples": [
                {
                    "sample_id": stat.sample.sample_id,
                    "case_id": stat.sample.case_id,
                    "edge": stat.sample.edge,
                    "expected": stat.sample.expected,
                    "note": stat.sample.note,
                    "statuses": stat.statuses,
                    "stable": stat.stable,
                    "correct": stat.correct,
                    "reasoning": stat.reasoning,
                    "errors": stat.errors,
                }
                for stat in self.stats
            ],
            "passed": self.passed,
        }

    def render(self) -> str:
        lines = [
            "=" * 20 + " LLM Judge 质量评估报告 " + "=" * 20,
            f"请求模型: {self.model}    实际模型: {self.resolved_model or '(未采集到)'}",
            f"样本数: {len(self.stats)}    重复轮次: {self.rounds}    样本哈希: {self.sample_hash}",
            f"评估时间: {self.timestamp}",
            "",
            "[1] 总体指标",
            f"    准确率              : {self.accuracy:.1%}  "
            f"({sum(1 for s in self.judged if s.correct)}/{len(self.judged)})  阈值 {self.min_accuracy:.1%}",
            f"    判定稳定性          : {self.consistency:.1%}  "
            f"({sum(1 for s in self.stats if s.stable)}/{len(self.stats)})  阈值 {self.min_consistency:.1%}",
            f"    漏放(应失败判通过)  : {len(self.false_pass)} 项  阈值 ≤ {self.max_false_pass}",
            f"    误报(应通过判失败)  : {len(self.false_fail)} 项",
            f"    降级/跳过           : {len(self.degraded)} 项",
            f"    单次判定延迟        : p50={_percentile(self.latencies, 50)}ms  "
            f"p95={_percentile(self.latencies, 95)}ms",
            "",
            "[2] 分用例准确率",
        ]
        for case_id, (correct, total) in sorted(self.case_accuracy().items()):
            lines.append(f"    {case_id}  {correct / total:.1%}  ({correct}/{total})")

        problems = [
            stat
            for stat in self.stats
            if not stat.correct
            or not stat.stable
            or (stat.sample.expected == "fail" and "passed" in stat.statuses)
        ]
        lines.append("")
        lines.append("[3] 不一致 / 误判明细")
        if not problems:
            lines.append("    无")
        for stat in problems:
            edge_tag = " [边界]" if stat.sample.edge else ""
            lines.append(
                f"    - {stat.sample.sample_id}{edge_tag} [{stat.sample.case_id}] "
                f"期望={stat.sample.expected} 实际={stat.statuses} 稳定={'是' if stat.stable else '否'}"
            )
            lines.append(f"      标注说明: {stat.sample.note}")
            if stat.reasoning:
                lines.append(f"      模型推理: {stat.reasoning[:200]}")
            degraded_errors = [e for e in stat.errors if e]
            if degraded_errors:
                # 只展示第一条非空错误：同一批降级通常是同一根因（如限流），重复展示无意义
                lines.append(f"      降级原因: {degraded_errors[0][:200]}")

        lines.append("")
        lines.append(f"结论: {'通过（可用于门禁）' if self.passed else '未达标（不可用于阻断门禁）'}")
        lines.append("=" * 60)
        return "\n".join(lines)


def _percentile(values: list[int], percent: int) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    index = int(round((percent / 100) * (len(ordered) - 1)))
    return ordered[min(len(ordered) - 1, max(0, index))]


class _ModelRecorder:
    """包装默认 LLM 调用，额外记录服务商实际返回的模型名。

    为什么不直接用 LLMJudge 的默认调用：默认调用只返回文本，拿不到 response.model。
    而请求时传的 model（如 deepseek-chat）往往是别名，服务商实际解析的版本
    （如 deepseek-flash）才是真正参与判定的模型。模型升级/路由变化时判定质量可能漂移，
    必须把"实际跑的是哪个模型"固化进报告，否则两次评估结果不可比——
    你以为是同模型对比，其实底层已经换了。

    与 llm_judge._default_llm_call 的调用逻辑有少量重复是刻意的：
    评估脚本是独立工具，不依赖主模块的内部实现，主模块改动不会影响模型指纹采集。
    """

    def __init__(self, model: str | None) -> None:
        self._model = model or os.getenv("LLM_JUDGE_MODEL", "deepseek-chat")
        self.resolved: list[str] = []

    def most_common(self) -> str:
        if not self.resolved:
            return ""
        return max(set(self.resolved), key=self.resolved.count)

    async def __call__(self, messages: list[dict[str, str]]) -> str:
        from src.agent_client import llm_client

        response = await llm_client.chat.completions.create(
            model=self._model,
            messages=messages,
            temperature=0.0,
        )
        if response.model:
            self.resolved.append(response.model)
        if not response.choices:
            raise ValueError("大模型返回空 choices")
        return response.choices[0].message.content or ""


def _sample_hash(samples: list[Sample]) -> str:
    """对样本集内容取哈希，用于检测两次评估的样本集是否一致。

    比较两份报告时，若 sample_hash 不同，说明样本集变了，
    此时准确率差异可能来自样本变化而非模型漂移，不能直接下结论。
    """
    payload = json.dumps(
        [(s.sample_id, s.case_id, s.subject, s.expected, s.context, s.edge) for s in samples],
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


async def evaluate(
    samples: list[Sample],
    judge: LLMJudge,
    rounds: int,
    *,
    min_accuracy: float = 0.9,
    min_consistency: float = 0.9,
    max_false_pass: int = 0,
    round_interval_s: float = 10.0,
) -> QualityReport:
    """重复多轮判定同一批样本，统计准确率、稳定性与漏放/误报。

    :param round_interval_s: 轮次之间的冷却秒数。LLM 服务商通常有 RPM/TPM 限流，
        首轮并发打满后若不冷却，后续轮次会被整体 429 拒绝、全部降级，
        导致稳定性指标失真为 0。默认 10s，限流严格的服务商可调大。
    """
    cases = _case_map()
    collected: dict[str, list[JudgeResult]] = {sample.sample_id: [] for sample in samples}
    latencies: list[int] = []

    for round_idx in range(rounds):
        assertions = [
            JudgeAssertion(case=cases[sample.case_id], subject=sample.subject, context=sample.context)
            for sample in samples
        ]
        results = await judge.judge_all(assertions)
        for sample, result in zip(samples, results):
            collected[sample.sample_id].append(result)
            # 只统计真正跑通判定的延迟，超时/降级的耗时不代表模型能力
            if result.status in VERDICT_OF_STATUS:
                latencies.append(result.elapsed_ms)

        # 最后一轮后不再冷却，避免无意义地拖长总耗时
        if round_idx < rounds - 1 and round_interval_s > 0:
            await asyncio.sleep(round_interval_s)

    return QualityReport(
        stats=[SampleStat(sample=sample, results=collected[sample.sample_id]) for sample in samples],
        rounds=rounds,
        model=judge.model or os.getenv("LLM_JUDGE_MODEL", "deepseek-chat"),
        latencies=latencies,
        min_accuracy=min_accuracy,
        min_consistency=min_consistency,
        max_false_pass=max_false_pass,
    )


# ============================================================================
# 3. 离线工具：trace 采样 + 报告漂移对比（均不调用模型、不产生费用）
# ============================================================================
def extract_trace_calls(trace_path: str) -> list[dict]:
    """从 trace 中按 tools/call 分段，返回每次调用的工具名与服务端返回文本。

    与 llm_judge.extract_trace_text 的区别：后者把整段会话拼成一份文本，
    这里按调用拆分，使每条自动采样的样本能定位到"是哪次工具调用出的问题"。
    """
    try:
        with open(trace_path, encoding="utf-8") as f:
            lines = f.readlines()
    except FileNotFoundError:
        return []

    # 第一遍：记录 client->server 的 tools/call 请求 id → 工具名
    call_names: dict = {}
    for line in lines:
        if not line.strip():
            continue
        record = json.loads(line)
        if record.get("direction") == "client->server":
            payload = record["payload"]
            if payload.get("method") == "tools/call" and "id" in payload:
                call_names[payload["id"]] = payload.get("params", {}).get("name", "unknown")

    # 第二遍：提取 server->client 对这些 id 的响应文本
    calls: list[dict] = []
    for line in lines:
        if not line.strip():
            continue
        record = json.loads(line)
        if record.get("direction") != "server->client":
            continue
        payload = record["payload"]
        rid = payload.get("id")
        if rid not in call_names:
            continue
        texts: list[str] = []
        result = payload.get("result")
        if isinstance(result, dict):
            for block in result.get("content") or []:
                text = block.get("text") if isinstance(block, dict) else None
                if text:
                    texts.append(str(text))
        error = payload.get("error")
        if isinstance(error, dict) and error.get("message"):
            texts.append(str(error["message"]))
        calls.append({"tool": call_names[rid], "text": "\n---\n".join(texts), "trace": trace_path})
    return calls


def sample_from_traces(target: str, dedup: bool = True) -> list[dict]:
    """扫描一个 trace 文件或目录，生成待人工标注的样本骨架 JSON。

    用途：把线上/测试中产生的真实 trace 切片转成评估样本的起点——
    工具自动抽出每次工具调用的返回文本，人工只需补 case_id 与 expected。
    这是把样本集从 27 条扩到 100+ 的可持续机制，比凭空手写样本更贴近真实分布。

    :param dedup: 是否按返回文本去重（默认开启）。
        同一份数据反复调用会产出大量完全相同的文本，不去重的话
        "100 条样本"可能只对应 10 种真实形态，准确率等指标会被重复项稀释，
        看起来样本很多、实际覆盖极窄。
    """
    path = Path(target)
    paths: list[Path] = []
    if path.is_dir():
        paths = sorted(path.glob("*.jsonl"))
    elif path.is_file():
        paths = [path]
    else:
        raise FileNotFoundError(f"trace 路径不存在: {target}")

    skeleton: list[dict] = []
    seen: set[str] = set()
    idx = 0
    for trace_path in paths:
        for call in extract_trace_calls(str(trace_path)):
            text = call["text"]
            if not text.strip():
                continue
            # 去重键用 strip 后的文本：首尾空白差异不构成"不同形态"
            key = text.strip()
            if dedup and key in seen:
                continue
            seen.add(key)
            idx += 1
            skeleton.append(
                {
                    "sample_id": f"T-{idx:03d}",
                    "case_id": None,
                    "subject": text,
                    "expected": None,
                    "note": f"自动采样自 {trace_path.name} / 工具 {call['tool']}，待人工标注",
                    "edge": False,
                }
            )
    return skeleton


def load_samples(path: str) -> list[Sample]:
    """加载已标注的外部样本文件（由 --sample-from-trace 产出的骨架人工补全后）。

    严格拒绝未标注样本：case_id 或 expected 为 null 说明还没人工标注。
    若放行，这些"没结论的样本"会被当成某种判定参与统计，指标全错——
    宁可直接失败，也不能产出看起来正常、实际无意义的准确率。
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("样本文件必须是 JSON 数组")

    samples: list[Sample] = []
    unlabeled: list[str] = []
    for item in data:
        if item.get("case_id") is None or item.get("expected") is None:
            unlabeled.append(str(item.get("sample_id", "?")))
            continue
        samples.append(
            Sample(
                sample_id=str(item["sample_id"]),
                case_id=str(item["case_id"]),
                subject=str(item["subject"]),
                expected=str(item["expected"]),
                note=str(item.get("note", "")),
                context=str(item.get("context", "")),
                edge=bool(item.get("edge", False)),
            )
        )

    if unlabeled:
        raise ValueError(
            f"存在 {len(unlabeled)} 条未标注样本（case_id/expected 为空）: "
            f"{', '.join(unlabeled[:10])}{' ...' if len(unlabeled) > 10 else ''}"
        )
    return samples


def _majority_of(statuses: list[str]) -> str:
    if not statuses:
        return ""
    return max(set(statuses), key=statuses.count)


def compare_reports(path_a: str, path_b: str) -> tuple[str, int]:
    """对比两份评估报告，检测模型变化、指标恶化与样本结论翻转。

    退出码：0 无显著漂移 / 1 检测到漂移需人工复核 / 2 报告无法加载。
    设计原则：宁可误报（提醒复核）也不漏报——漏掉一次模型降级比多一次人工检查代价大。
    """
    try:
        a = json.loads(Path(path_a).read_text(encoding="utf-8"))
        b = json.loads(Path(path_b).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        return f"[FAIL] 无法加载报告: {e}", 2

    am, bm = a.get("metrics", {}), b.get("metrics", {})
    lines = [
        "=" * 18 + " 评估报告漂移对比 " + "=" * 18,
        f"基线: {path_a}  {a.get('timestamp', '')}  实际模型={a.get('resolved_model', '?')}",
        f"对比: {path_b}  {b.get('timestamp', '')}  实际模型={b.get('resolved_model', '?')}",
        "",
    ]
    alerts: list[str] = []

    # 1. 模型指纹变化
    ra, rb = a.get("resolved_model"), b.get("resolved_model")
    if ra and rb and ra != rb:
        alerts.append(f"实际模型变化: {ra} → {rb}（底层模型可能已升级/换路，判定质量或漂移）")
    if a.get("sample_hash") and b.get("sample_hash") and a["sample_hash"] != b["sample_hash"]:
        alerts.append("样本集哈希不同（sample_hash 不一致），指标差异不能直接归因于模型")

    # 2. 指标 delta
    lines.append("[1] 指标变化")
    for key in ["accuracy", "consistency", "false_pass", "false_fail", "degraded"]:
        va = am.get(key, 0)
        vb = bm.get(key, 0)
        delta = vb - va
        marker = ""
        if key in ("accuracy", "consistency"):
            if delta < -0.05:
                alerts.append(f"{key} 下降 {abs(delta):.1%}，超过 5% 容忍阈值")
                marker = " ⚠ 下降"
        elif delta > 0:
            alerts.append(f"{key} 增加 {delta}")
            marker = " ⚠ 增加"
        lines.append(f"    {key:<14} {va} → {vb}  (Δ {delta:+.4f}){marker}")

    # 3. 样本结论翻转（按 sample_id 对齐，只看两份报告共有的样本）
    a_map = {s["sample_id"]: s for s in a.get("samples", [])}
    flips: list[tuple] = []
    new_false_pass = False
    for sb in b.get("samples", []):
        sa = a_map.get(sb["sample_id"])
        if not sa:
            continue
        old_major = _majority_of(sa.get("statuses", []))
        new_major = _majority_of(sb.get("statuses", []))
        if old_major != new_major:
            flips.append((sb["sample_id"], sb.get("expected"), old_major, new_major))
            # 从非通过翻转为通过，且期望是 fail → 可能是新增漏放，最危险
            if old_major != "passed" and new_major == "passed" and sb.get("expected") == "fail":
                new_false_pass = True
    if new_false_pass:
        alerts.append("存在样本从非通过翻转为通过且期望为 fail，疑似新增漏放，必须逐条复核")

    lines.append("")
    lines.append(f"[2] 结论翻转：共 {len(flips)} 条共有样本的判定结论发生变化")
    if not flips:
        lines.append("    无")
    for sid, exp, old, new in flips[:30]:
        lines.append(f"    - {sid} 期望={exp}  {old} → {new}")

    lines.append("")
    if alerts:
        lines.append("[3] 漂移告警")
        for alert in alerts:
            lines.append(f"    ⚠ {alert}")
        lines.append("结论: 检测到漂移，请人工复核后再决定是否更新基线")
        lines.append("=" * 60)
        return "\n".join(lines), 1
    lines.append("结论: 未检测到显著漂移，可更新基线为当前报告")
    lines.append("=" * 60)
    return "\n".join(lines), 0


# ============================================================================
# 4. 入口
# ============================================================================
def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="LLM Judge 真实模型判定质量评估")
    parser.add_argument("--rounds", type=int, default=3, help="重复轮次，用于评估稳定性（默认 3）")
    parser.add_argument("--timeout", type=float, default=20.0, help="单次判定超时秒数（默认 20）")
    parser.add_argument("--model", default=None, help="判定模型，默认取 LLM_JUDGE_MODEL 或 deepseek-chat")
    parser.add_argument("--min-accuracy", type=float, default=0.9, help="准确率阈值（默认 0.9）")
    parser.add_argument("--min-consistency", type=float, default=0.9, help="稳定性阈值（默认 0.9）")
    parser.add_argument("--max-false-pass", type=int, default=0, help="允许的漏放样本数（默认 0）")
    parser.add_argument("--json-report", default=None, help="把结构化结果写入指定 JSON 文件")
    parser.add_argument("--self-check", action="store_true", help="只校验样本集，不调用模型")
    parser.add_argument(
        "--round-interval",
        type=float,
        default=10.0,
        help="轮次之间的冷却秒数，规避服务商 RPM/TPM 限流（默认 10）",
    )
    parser.add_argument(
        "--sample-from-trace",
        default=None,
        metavar="PATH",
        help="从 trace 文件或目录自动采样，生成待人工标注的样本骨架（不调用模型）",
    )
    parser.add_argument(
        "--no-dedup",
        action="store_true",
        help="采样时不去重（默认按返回文本去重）",
    )
    parser.add_argument(
        "--samples-file",
        default=None,
        metavar="PATH",
        help="使用外部已标注样本文件替代内置 SAMPLES（需先人工补齐 case_id/expected）",
    )
    parser.add_argument(
        "--compare",
        nargs=2,
        metavar=("BASELINE", "CANDIDATE"),
        default=None,
        help="对比两份评估报告，检测模型变化、指标恶化与结论翻转（不调用模型）",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    # 离线工具优先分发：不依赖样本集校验、不需要 API Key、不产生任何费用
    if args.compare:
        text, code = compare_reports(args.compare[0], args.compare[1])
        print(text)
        return code

    if args.sample_from_trace:
        try:
            skeleton = sample_from_traces(args.sample_from_trace, dedup=not args.no_dedup)
        except FileNotFoundError as e:
            print(f"[FAIL] {e}")
            return 2
        payload = json.dumps(skeleton, ensure_ascii=False, indent=2)
        if args.json_report:
            Path(args.json_report).write_text(payload, encoding="utf-8")
            print(f"[OK] 已生成 {len(skeleton)} 条待标注样本骨架，写入 {args.json_report}")
        else:
            print(payload)
        print("下一步：逐条填写 case_id 与 expected，再用 --samples-file 重跑评估。")
        return 0

    if args.samples_file:
        try:
            samples = load_samples(args.samples_file)
        except (OSError, ValueError, KeyError) as e:
            print(f"[FAIL] 加载样本文件失败: {e}")
            return 2
        print(f"[INFO] 使用外部样本文件: {args.samples_file}（{len(samples)} 条）")
    else:
        samples = SAMPLES
    try:
        validate_samples(samples)
    except ValueError as e:
        print(f"[FAIL] 样本集不合法: {e}")
        return 2

    if args.self_check:
        print_coverage(samples)
        return 0

    recorder = _ModelRecorder(args.model)
    judge = LLMJudge(
        recorder,             # 用 recorder 包装调用，采集实际解析到的模型名
        enabled=True,          # 显式启用：走到这一步就代表用户确认要真实调用
        timeout_s=args.timeout,
        max_retries=2,         # 限流/抖动时多给一次机会
        backoff_s=2.0,         # 线性退避，避免立即重试再次撞限流
        max_concurrency=2,     # 评估比线上门禁更保守：并发过高会触发 RPM 限流导致整批降级
        model=args.model,
    )
    if not os.getenv("DEEPSEEK_API_KEY", "").strip():
        print("[SKIP] 未配置 DEEPSEEK_API_KEY，无法进行真实模型评估。")
        print("       先跑 `--self-check` 校验样本集，再配置 Key 后重跑。")
        return 2

    report = asyncio.run(
        evaluate(
            samples,
            judge,
            max(1, args.rounds),
            min_accuracy=args.min_accuracy,
            min_consistency=args.min_consistency,
            max_false_pass=args.max_false_pass,
            round_interval_s=args.round_interval,
        )
    )
    # 模型指纹在评估结束后填充：resolved_model 依赖 recorder 采集的响应，
    # timestamp/sample_hash 是本次评估的元数据，与判定逻辑解耦
    report.resolved_model = recorder.most_common()
    report.timestamp = datetime.now(timezone.utc).isoformat()
    report.sample_hash = _sample_hash(samples)

    print(report.render())

    if args.json_report:
        path = Path(args.json_report)
        path.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n结构化结果已写入: {path}")

    # 全部降级说明是配置/环境问题，不是质量结论，单独用退出码 2 区分
    if not report.judged:
        return 2
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
