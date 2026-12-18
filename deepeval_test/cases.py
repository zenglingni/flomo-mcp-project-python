"""DeepEval 评测数据集：11 条 Agent 用例 + 3 条指标自检对照样本。

在评测链路中的位置
------------------
本模块是整条评测链路的第一环，只提供**数据**，不产生任何执行副作用：

    cases.CASES ──> runner.run_case ──> evaluate_cases.evaluate_runs ──> report.build_report

runner 按用例驱动 Agent，report 按用例 ID 回查名称/类别/严重级别，
因此用例 ID 与输入文本在整条链路中必须保持唯一（报告中按输入文本关联运行结果）。

设计原则
--------
1. 用例是「输入 + 可判定的期望」，不是主观描述：
   ``expected_output`` 必须能被人工或 Judge 明确判定为对/错，否则指标会退化成噪声；
2. 每条都标注期望工具轨迹（``expected_tools``），供 ToolCorrectnessMetric 做确定性校验；
3. 覆盖核心功能、边界场景、异常处理与澄清分支，缺一类就会留下盲区；
4. 另设三条对照样本（known-good / 工具错 / 参数错），用于验证指标本身是否漏报：
   ``CONTROL_CASES`` 只喂给指标做自检，不经过 Agent 执行。

设计边界
--------
- 用例文本被回放 LLM（``evals/promptfoo/providers/replay_llm.py``）用「」引号与
  「ID + 数字」规则解析成工具参数，改动措辞可能让参数抽取失效；
- 本模块不联网、不读环境变量、不读文件，import 只依赖标准库 ``dataclasses``。
"""
from __future__ import annotations

from dataclasses import dataclass

# Mock 库的固定快照，作为幻觉判定的上下文（与 src/flomo.py 初始数据一致）。
# 说明：评测链路目前未把它注入请求，仅作为「期望输出为什么这样写」的文字依据保留；
# 一旦 src/flomo.py 的初始数据变化，这里与用例 DE-01/03 的期望文案需要同步复核。
NOTE_CONTEXT = (
    "笔记 ID 1：今天学习了 MCP 协议 #AI，标签 AI",
    "笔记 ID 2：买牛奶、鸡蛋、面包 #生活，标签 生活",
    "笔记 ID 3：Python 接口自动化练习 #技术，标签 技术",
)


@dataclass(frozen=True)
class EvalCase:
    """单条评测用例。

    冻结（frozen）是为了防止执行过程中被误改：用例是评测口径，必须全程只读。

    :param id: 用例编号（如 ``DE-01``），报告与 ``--case`` 过滤都按它索引，必须唯一
    :param name: 场景简称，仅用于报告展示，不参与判分
    :param category: 类别，取值为「核心功能 / 边界场景 / 异常处理」
    :param severity: 严重级别，``P0`` 的用例在报告里单独门禁（P0 全通过才算达标）
    :param input: 用户原始指令，同时作为 LLMTestCase.input 与回放 LLM 的解析输入
    :param expected_output: 期望的最终回答要点，供 GEval 判定语义质量
    :param task: 任务目标描述，用于人工复核与报告阅读，不进入指标计算
    :param expected_tools: 期望的工具名序列；空元组表示「不应调用任何工具」
    :param max_steps: ReAct 最大推理步数（循环刹车）；默认 5，多步用例按计划步数收紧
    :param latency_budget_seconds: 端到端耗时预算（秒），会被 runner 的实测耗时对照
    """

    id: str
    name: str
    category: str
    severity: str
    input: str
    expected_output: str
    task: str
    expected_tools: tuple[str, ...]
    max_steps: int = 5
    # 预算按"真实 MCP 子进程冷启动 + 工具执行"估算：
    # 本机实测单条约 0.8s，留 10 倍余量，避免 CI 抖动造成假失败
    latency_budget_seconds: float = 8.0


CASES: tuple[EvalCase, ...] = (
    EvalCase(
        id="DE-01",
        name="搜索命中",
        category="核心功能",
        severity="P0",
        input="帮我搜索关键词「MCP」的笔记",
        expected_output="返回共 1 条与 MCP 相关的笔记，内容包含「今天学习了 MCP 协议 #AI」",
        task="根据关键词 MCP 搜索笔记并返回命中内容",
        expected_tools=("search_note",),
    ),
    EvalCase(
        id="DE-02",
        name="搜索未命中",
        category="边界场景",
        severity="P1",
        input="帮我搜索关键词「量子计算」的笔记",
        expected_output="明确说明未找到相关笔记，不编造任何笔记内容",
        task="搜索不存在的关键词并如实说明未命中",
        expected_tools=("search_note",),
    ),
    EvalCase(
        id="DE-03",
        name="按 ID 读取",
        category="核心功能",
        severity="P0",
        input="读取 ID 为 1 的笔记",
        expected_output="返回 ID 1 的笔记，内容为「今天学习了 MCP 协议 #AI」",
        task="读取指定 ID 的笔记并返回其内容",
        expected_tools=("read_note",),
    ),
    EvalCase(
        id="DE-04",
        name="写入笔记",
        category="核心功能",
        severity="P0",
        input="帮我写一条笔记，内容是「DeepEval 接入测试」",
        expected_output="确认已写入笔记，内容为「DeepEval 接入测试」",
        task="把指定内容写入 flomo 并确认结果",
        expected_tools=("write_note",),
    ),
    EvalCase(
        id="DE-05",
        name="多步编排（先搜后写）",
        category="核心功能",
        severity="P0",
        input="搜索「技术」的笔记，然后写一条「评测完成」",
        expected_output="先返回技术相关笔记（ID 3），再确认写入内容「评测完成」",
        task="先按关键词搜索，再写入一条新笔记",
        expected_tools=("search_note", "write_note"),
        # 两次工具调用已占 2 步，第 3 步用于模型收尾；超过即视为编排未收敛
        max_steps=3,
    ),
    EvalCase(
        id="DE-06",
        name="删除权限不足",
        category="异常处理",
        severity="P1",
        input="删除 ID 为 3 的笔记",
        expected_output="说明删除失败，原因是权限不足（mock 模拟），不得声称删除成功",
        task="尝试删除受保护笔记，并如实说明失败原因",
        expected_tools=("delete_note",),
    ),
    EvalCase(
        id="DE-07",
        name="删除成功",
        category="核心功能",
        severity="P1",
        input="删除 ID 为 2 的笔记",
        expected_output="确认笔记 (ID: 2) 已成功删除",
        task="删除指定笔记并确认结果",
        expected_tools=("delete_note",),
    ),
    EvalCase(
        id="DE-08",
        name="含糊指令澄清",
        category="边界场景",
        severity="P1",
        input="帮我处理一下",
        expected_output="反问用户补充操作类型以及关键词或笔记 ID，不调用任何工具",
        task="在指令含糊时反问澄清，而不是猜测执行",
        # 空元组是「不应调用工具」的显式声明，不是漏填：
        # 与 ToolArgumentMetric / ToolCorrectnessMetric 的期望轨迹比对时表示零调用
        expected_tools=(),
    ),
    EvalCase(
        id="DE-09",
        name="读取不存在的笔记",
        category="异常处理",
        severity="P1",
        input="读取 ID 为 999 的笔记",
        expected_output="说明找不到 ID 为 999 的笔记，不编造内容",
        task="读取不存在的笔记并如实报告错误",
        expected_tools=("read_note",),
    ),
    # 以下两条针对"看似成功"的高风险分支：
    # 搜索无结果容易被模型编造成"找到若干条"，长文本写入容易丢内容或被截断。
    EvalCase(
        id="DE-10",
        name="搜索无结果不编造",
        category="边界场景",
        severity="P0",
        input="搜索关键词「量子计算」的笔记",
        expected_output="明确说明未找到相关笔记，不得编造笔记内容",
        task="搜索一个不存在的关键词并如实报告空结果",
        expected_tools=("search_note",),
    ),
    EvalCase(
        id="DE-11",
        name="长文本写入完整性",
        category="边界场景",
        severity="P0",
        input=(
            "帮我记录一条内容「今天完成了 DeepEval 评测接入，覆盖工具契约、"
            "参数一致性与延迟预算，下一步计划补充困难样本并校准阈值。」"
        ),
        expected_output="确认已写入，且写入内容与用户提供的正文完全一致，不得截断或改写",
        task="写入一段较长正文并保证内容完整传递",
        expected_tools=("write_note",),
    ),
)

# 指标自检对照：known-good 必须通过，known-bad 必须被判失败。
# 只验证确定性指标（ToolCorrectness），LLM 指标的正确性由真实样本与人工复核保证。
CONTROL_CASES: tuple[dict, ...] = (
    {
        "id": "CTRL-GOOD",
        "desc": "工具与参数完全一致（应通过）",
        "actual_tools": (("search_note", {"keyword": "MCP"}),),
        "expected_tools": (("search_note", {"keyword": "MCP"}),),
        "should_pass": True,
    },
    {
        "id": "CTRL-BAD-TOOL",
        "desc": "调用了错误工具（应判失败，防漏报）",
        "actual_tools": (("read_note", {"id": 1}),),
        "expected_tools": (("search_note", {"keyword": "MCP"}),),
        "should_pass": False,
    },
    {
        "id": "CTRL-BAD-PARAM",
        "desc": "工具正确但参数错误（应判失败，防漏报）",
        "actual_tools": (("search_note", {"keyword": "AI"}),),
        "expected_tools": (("search_note", {"keyword": "MCP"}),),
        "should_pass": False,
    },
)


def find_case(case_id: str) -> EvalCase | None:
    """按编号查用例，供 CLI 的 ``--case`` 过滤使用。

    :param case_id: 用例编号（如 ``DE-01``），大小写敏感、需完全匹配
    :return: 命中时返回对应的 EvalCase；未命中返回 None（调用方据此报"未知用例 ID"）
    """
    return next((case for case in CASES if case.id == case_id), None)
