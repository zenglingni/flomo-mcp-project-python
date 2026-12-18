"""langsmith-observability 的自检用例（完全离线，不需要 LangSmith 云端）。

测试步骤
--------
1. 安装依赖（项目根目录）：

       .venv/bin/pip install -r langsmith-observability/requirements.txt

2. 只跑本套件：

       .venv/bin/python -m pytest langsmith-observability/tests -v

   预期：8 passed。全程离线：用例内强制 `LANGCHAIN_TRACING_V2=false`，
   不发任何云端请求；trace 只写 tmp_path。

3. 本地 A/B 实验（不触网，写入走 mock.test）：

       .venv/bin/python langsmith-observability/run_experiments.py --mode local

   预期：两个变体 pass_rate=100%，产物落到 `reports/experiment-local-*.json`。

4. 云端实验（需要出网与有效密钥；密钥只放 `langsmith-observability/.env`）：

       .venv/bin/python langsmith-observability/run_experiments.py --mode cloud

   预期：LangSmith 上出现 Dataset `flomo-langchain-core-cases`，
   以及 `flomo-A_direct-*` / `flomo-B_langchain_chain-*` 两组 Experiment。

5. 全量回归与静态检查（CI 同款）：

       .venv/bin/python -m pytest tests/ -q
       .venv/bin/ruff check langsmith-observability

覆盖点：配置加载与密钥脱敏、标签规范、本地 trace 落盘（含错误）、
四项评估器口径、异常归一化、数据集结构（11 条）、本地 A/B 可执行、云端探测返回布尔。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

MODULE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(MODULE_DIR))

# 测试全程离线：关闭云端上报，避免不可达时 SDK 反复重试拖慢用例
os.environ["LANGCHAIN_TRACING_V2"] = "false"

import bootstrap  # noqa: E402
import datasets  # noqa: E402
import evaluators  # noqa: E402
import run_experiments  # noqa: E402


def test_settings_loaded_and_masked() -> None:
    """配置必须能从 .env 读出，且脱敏后不暴露完整密钥。"""
    settings = bootstrap.load_settings()
    assert settings.project == "flomo-langchain-observability"
    assert settings.api_key
    assert settings.api_key.startswith("lsv2_pt_")
    assert settings.api_key not in settings.masked_key
    assert settings.masked_key.startswith("lsv2_pt_")


def test_run_config_tag_convention() -> None:
    """新模块接入只需 run_config：标签顺序必须为 flomo → module → name（+ experiment）。"""
    config = bootstrap.run_config(
        module="langchain-implementation", name="write_note", experiment="ab-local", tags=["smoke"]
    )
    assert config["tags"][:3] == ["flomo", "langchain-implementation", "write_note"]
    assert "experiment:ab-local" in config["tags"]
    assert config["metadata"]["module"] == "langchain-implementation"
    assert config["run_name"] == "write_note"


def test_local_recorder_writes_trace(tmp_path: Path) -> None:
    """本地兜底 trace：成功与失败都要落盘，且包含耗时与错误类型。"""
    recorder = bootstrap.LocalTraceRecorder(trace_dir=tmp_path, module="test")
    recorder.record(name="ok", inputs={"a": 1}, output={"b": 2}, latency_ms=1.5)
    recorder.record(name="fail", inputs={}, error=ValueError("boom"), latency_ms=2.0)

    entries = list(bootstrap.iter_local_traces(tmp_path))
    assert [entry["name"] for entry in entries] == ["ok", "fail"]
    assert entries[0]["outputs"] == {"b": 2}
    assert entries[1]["error"]["type"] == "ValueError"
    assert entries[1]["latency_ms"] == 2.0
    assert entries[0]["tags"][:2] == ["flomo", "test"]


def test_evaluators_scoring() -> None:
    """评估器口径：正确性/错误语义/延迟/token 不适用都要可判定。"""
    expected_ok = {"ok": True, "checks": {"total": 1, "first_id": 1}}
    actual_ok = {"ok": True, "output": {"total": 1, "notes": [{"id": 1}]}, "error": None,
                 "latency_ms": 3.0, "tokens": None}
    scores = {score["key"]: score for score in evaluators.evaluate_all(actual_ok, expected_ok)}
    assert scores["correctness"]["score"] == 1
    assert scores["error_semantics"]["score"] == 1
    assert scores["latency_budget"]["score"] == 1
    assert scores["token_efficiency"]["score"] is None  # 无 LLM 调用，明确标注不适用

    actual_bad = {"ok": False, "output": None, "error": "note_not_found", "latency_ms": 99.0, "tokens": None}
    expected_bad = {"ok": False, "error": "permission_denied"}
    scores = {score["key"]: score for score in evaluators.evaluate_all(actual_bad, expected_bad)}
    assert scores["correctness"]["score"] == 1  # 失败用例正确性归 error_semantics 管
    assert scores["error_semantics"]["score"] == 0
    assert scores["latency_budget"]["score"] == 0


def test_error_normalization() -> None:
    """异常归一：pydantic ValidationError → invalid_request，业务异常取 code。"""
    from pydantic import ValidationError

    import flomo as lc_flomo

    try:
        lc_flomo.WriteNoteInput(content="  ")
    except ValidationError as exc:
        assert evaluators.normalize_error(exc) == "invalid_request"

    class Boom(Exception):
        code = "custom_code"

    assert evaluators.normalize_error(Boom()) == "custom_code"
    assert evaluators.normalize_error(RuntimeError()) == "internal_error"


def test_dataset_export_structure(tmp_path: Path) -> None:
    """数据集：用例数、必填字段与期望结构必须完整（防止漏用例）。"""
    path = datasets.dump_dataset_json(tmp_path / "dataset.json")
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert len(payload) == len(datasets.CASES) == 11
    case_ids = {item["outputs"]["case_id"] for item in payload}
    assert {"write_ok", "search_hit", "read_missing", "delete_forbidden"} <= case_ids
    for item in payload:
        assert set(item["inputs"]) == {"tool", "payload"}
        assert "expected" in item["outputs"]


def test_local_ab_experiment_runs() -> None:
    """本地 A/B 必须可执行：两变体通过率 100%，延迟数据可聚合。

    该用例不触网：写入地址固定 mock.test，云端不可达也不影响。
    """
    import asyncio

    settings = bootstrap.load_settings()
    report = asyncio.run(run_experiments.run_local(settings))
    assert report["mode"] == "local"
    assert len(report["variants"]) == 2
    for variant in report["variants"]:
        assert variant["total"] == len(datasets.CASES)
        assert variant["pass_rate"] == 1.0, variant["failures"]
        assert variant["latency_ms"]["avg"] > 0

    names = [variant["variant"] for variant in report["variants"]]
    assert names == ["A_direct", "B_langchain_chain"]


def test_cloud_probe_returns_bool() -> None:
    """云端探测必须返回布尔值，供 auto 模式决策（本机不可达时应为 False）。"""
    probe = bootstrap.cloud_available(timeout_s=2)
    assert isinstance(probe, bool)
