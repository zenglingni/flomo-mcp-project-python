"""LangSmith 数据集定义与创建：覆盖核心功能、边界与异常分支。

职责
----
1. 用 :class:`ExperimentCase` 声明 11 条用例（唯一事实来源）；
2. 导出成 LangSmith 标准 Dataset JSON（``datasets/flomo-langchain-core-cases.json``），
   供离线实验、评审与版本对比；
3. 幂等创建云端 Dataset（已存在则复用，已存在的 case_id 不重复灌入）。

设计
----
- 用例是**结构化契约**（tool + payload + expected），既能上传 LangSmith Dataset，
  也能被本地实验直接消费，避免"云端用例"和"本地用例"两份漂移；
- expected 统一两种形态：``{"ok": True, "checks": {...}}`` 或 ``{"ok": False, "error": "<code>"}``；
- 数据集按名字幂等创建：已存在则复用，不会重复堆积。

边界说明
--------
- ``expected`` 里的 ``checks`` 只支持 ``total`` / ``first_id`` / ``content_contains`` /
  ``message_contains`` 四种断言（见 ``evaluators._check``），新增断言要同步改评估器；
- 幂等判断以**云端 example 的 metadata.case_id** 为依据：若有人手工在控制台创建了
  无 metadata 的同名用例，会被视为"新用例"再灌一次；
- 本模块只描述数据，不做任何执行；抛错全部来自 LangSmith SDK（网络/鉴权）。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

logger = logging.getLogger("langsmith_observability.datasets")

DATASET_NAME = "flomo-langchain-core-cases"
DATASET_DESCRIPTION = "flomo LangChain 实现的核心功能 / 边界 / 异常验证用例（A/B 实验用）"


class ExperimentCase(BaseModel):
    """一条实验用例。

    字段说明：
        case_id: 用例唯一 ID，同时作为幂等键（写入 example 的 metadata）。
        tool: 工具名，必须与 ``invoke_direct`` / ``build_chain`` 的分支一致。
        payload: 直接作为链/服务入参的 dict（键名与业务 schema 对齐）。
        expected: 期望值契约。成功用例用 ``checks`` 做字段级断言；
            失败用例用 ``error`` 给出稳定错误码（由 ``normalize_error`` 产出）。
        priority: P0 核心 / P1 边界 / P2 异常，用于失败时判断严重度。
    """

    case_id: str = Field(..., description="用例唯一 ID")
    tool: str = Field(..., description="write_note / search_note / read_note / delete_note")
    payload: dict[str, Any] = Field(..., description="工具入参")
    expected: dict[str, Any] = Field(..., description="期望输出或期望错误码")
    priority: str = Field("P1", description="P0 核心 / P1 边界 / P2 异常")


# 11 条用例：写 3 / 搜 4 / 读 2 / 删 2，覆盖正常流、边界与异常分支
# 说明：
# - 写：正常单标签、正常多标签、空白内容（Pydantic 校验失败 → invalid_request）；
# - 搜：命中关键字、命中标签、无结果（total=0 仍属成功）、空关键字（校验失败）；
# - 读：正常读取、读不存在的 id（note_not_found）；
# - 删：删只读笔记（permission_denied）、删普通笔记（成功）。
# 依赖 mock 种子库：id=1 为 #AI 笔记、id=2 可删、id=3 只读。
CASES: list[ExperimentCase] = [
    ExperimentCase(case_id="write_ok", tool="write_note", payload={"content": "观测体系写入 #AI"}, expected={"ok": True}, priority="P0"),
    ExperimentCase(case_id="write_tags", tool="write_note", payload={"content": "多标签写入 #AI #测试"}, expected={"ok": True}, priority="P0"),
    ExperimentCase(case_id="write_blank", tool="write_note", payload={"content": "   "}, expected={"ok": False, "error": "invalid_request"}, priority="P1"),
    ExperimentCase(case_id="search_hit", tool="search_note", payload={"keyword": "AI"}, expected={"ok": True, "checks": {"total": 1, "first_id": 1}}, priority="P0"),
    ExperimentCase(case_id="search_tag", tool="search_note", payload={"keyword": "技术"}, expected={"ok": True, "checks": {"total": 1}}, priority="P1"),
    ExperimentCase(case_id="search_miss", tool="search_note", payload={"keyword": "不存在的关键词"}, expected={"ok": True, "checks": {"total": 0}}, priority="P1"),
    ExperimentCase(case_id="search_blank", tool="search_note", payload={"keyword": ""}, expected={"ok": False, "error": "invalid_request"}, priority="P1"),
    ExperimentCase(case_id="read_ok", tool="read_note", payload={"id": 1}, expected={"ok": True, "checks": {"content_contains": "#AI"}}, priority="P0"),
    ExperimentCase(case_id="read_missing", tool="read_note", payload={"id": 999}, expected={"ok": False, "error": "note_not_found"}, priority="P0"),
    ExperimentCase(case_id="delete_forbidden", tool="delete_note", payload={"id": 3}, expected={"ok": False, "error": "permission_denied"}, priority="P0"),
    ExperimentCase(case_id="delete_ok", tool="delete_note", payload={"id": 2}, expected={"ok": True}, priority="P0"),
]


def case_to_langsmith_example(case: ExperimentCase) -> dict[str, Any]:
    """转成 LangSmith Dataset 的 example 结构。

    Args:
        case: 单条用例。

    Returns:
        ``{"inputs": {"tool", "payload"}, "outputs": {"expected", "case_id", "priority"}}``。
        inputs 是喂给被测函数的入参；outputs 是参考输出（reference outputs），
        供评估器取出 ``expected`` 做断言。

    Notes:
        这里不带 ``metadata``；云端创建的版本会额外补 metadata（见
        :func:`create_or_get_dataset`），因为幂等判断依赖它。
    """
    return {
        "inputs": {"tool": case.tool, "payload": case.payload},
        "outputs": {"expected": case.expected, "case_id": case.case_id, "priority": case.priority},
    }


def dump_dataset_json(path: Optional[Path] = None) -> Path:
    """导出数据集为 JSON（离线实验、评审与版本对比用）。

    Args:
        path: 目标文件；为 None 时写到 ``datasets/<DATASET_NAME>.json``。

    Returns:
        实际写入的文件路径。

    Raises:
        OSError: 目录创建失败或磁盘不可写。

    Notes:
        每次调用**覆盖写**（``indent=2`` + 中文不转义），便于 git diff 审阅；
        该文件是派生产物，不是手写配置，改用例请改 ``CASES``。
    """
    target = path or Path(__file__).resolve().parent / "datasets" / f"{DATASET_NAME}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps([case_to_langsmith_example(case) for case in CASES], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return target


def create_or_get_dataset(client: Any, name: str = DATASET_NAME) -> Any:
    """幂等创建 LangSmith 数据集：不存在则创建并灌入用例，已存在直接复用。

    Args:
        client: ``langsmith.Client`` 实例（由 ``bootstrap.get_client`` 创建）。
        name: 数据集名，默认 :data:`DATASET_NAME`。

    Returns:
        LangSmith Dataset 对象（含 ``id``），供后续 ``aevaluate(data=...)`` 使用。

    Raises:
        Exception: 云 API 不可达/鉴权失败时由 SDK 抛出网络或 HTTP 异常；
            调用方（实验脚本）负责降级到本地模式。
        ``pydantic.ValidationError``: SDK 返回结构异常时可能抛出（版本不兼容）。

    Notes:
        注意：云 API 不可达时会抛 langsmith 的网络异常，由调用方降级到本地模式。

        两步幂等策略：
        1. Dataset 级：先 ``read_dataset``，任何异常都当作"不存在"再创建
           —— 这里用宽泛捕获，因为 SDK 对 NotFound 的异常类型在不同版本会变；
        2. Example 级：按 ``metadata.case_id`` 差集过滤，只灌入缺失用例，
           因此重复执行不会产生重复数据。
    """
    try:
        dataset = client.read_dataset(dataset_name=name)
        logger.info("数据集已存在，复用", extra={"dataset": name})
    except Exception:  # noqa: BLE001 - 不存在时 SDK 抛 NotFound，这里统一走创建
        dataset = client.create_dataset(name, description=DATASET_DESCRIPTION)
        logger.info("数据集创建完成", extra={"dataset": name})

    # 收集云端已有 case_id，用于差集：避免重复运行时反复灌入同一批用例
    existing = {
        (example.metadata or {}).get("case_id")
        for example in client.list_examples(dataset_id=dataset.id)
    }
    new_examples = [
        {
            "inputs": {"tool": case.tool, "payload": case.payload},
            "outputs": {"expected": case.expected, "case_id": case.case_id, "priority": case.priority},
            # metadata 是幂等键，缺了它下次会被判定为"新用例"
            "metadata": {"case_id": case.case_id, "tool": case.tool, "priority": case.priority},
        }
        for case in CASES
        if case.case_id not in existing
    ]
    if new_examples:
        client.create_examples(dataset_id=dataset.id, examples=new_examples)
        logger.info("用例写入完成", extra={"count": len(new_examples)})
    return dataset
