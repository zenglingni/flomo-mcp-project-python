"""LangSmith 数据集定义与创建：覆盖核心功能、边界与异常分支。

设计
----
- 用例是**结构化契约**（tool + payload + expected），既能上传 LangSmith Dataset，
  也能被本地实验直接消费，避免"云端用例"和"本地用例"两份漂移；
- expected 统一两种形态：``{"ok": True, "checks": {...}}`` 或 ``{"ok": False, "error": "<code>"}``；
- 数据集按名字幂等创建：已存在则复用，不会重复堆积。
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
    """一条实验用例。"""

    case_id: str = Field(..., description="用例唯一 ID")
    tool: str = Field(..., description="write_note / search_note / read_note / delete_note")
    payload: dict[str, Any] = Field(..., description="工具入参")
    expected: dict[str, Any] = Field(..., description="期望输出或期望错误码")
    priority: str = Field("P1", description="P0 核心 / P1 边界 / P2 异常")


# 11 条用例：写 3 / 搜 4 / 读 2 / 删 2，覆盖正常流、边界与异常分支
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
    """转成 LangSmith Dataset 的 example 结构。"""
    return {
        "inputs": {"tool": case.tool, "payload": case.payload},
        "outputs": {"expected": case.expected, "case_id": case.case_id, "priority": case.priority},
    }


def dump_dataset_json(path: Optional[Path] = None) -> Path:
    """导出数据集为 JSON（离线实验、评审与版本对比用）。"""
    target = path or Path(__file__).resolve().parent / "datasets" / f"{DATASET_NAME}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps([case_to_langsmith_example(case) for case in CASES], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return target


def create_or_get_dataset(client: Any, name: str = DATASET_NAME) -> Any:
    """幂等创建 LangSmith 数据集：不存在则创建并灌入用例，已存在直接复用。

    注意：云 API 不可达时会抛 langsmith 的网络异常，由调用方降级到本地模式。
    """
    try:
        dataset = client.read_dataset(dataset_name=name)
        logger.info("数据集已存在，复用", extra={"dataset": name})
    except Exception:  # noqa: BLE001 - 不存在时 SDK 抛 NotFound，这里统一走创建
        dataset = client.create_dataset(name, description=DATASET_DESCRIPTION)
        logger.info("数据集创建完成", extra={"dataset": name})

    existing = {
        (example.metadata or {}).get("case_id")
        for example in client.list_examples(dataset_id=dataset.id)
    }
    new_examples = [
        {
            "inputs": {"tool": case.tool, "payload": case.payload},
            "outputs": {"expected": case.expected, "case_id": case.case_id, "priority": case.priority},
            "metadata": {"case_id": case.case_id, "tool": case.tool, "priority": case.priority},
        }
        for case in CASES
        if case.case_id not in existing
    ]
    if new_examples:
        client.create_examples(dataset_id=dataset.id, examples=new_examples)
        logger.info("用例写入完成", extra={"count": len(new_examples)})
    return dataset
