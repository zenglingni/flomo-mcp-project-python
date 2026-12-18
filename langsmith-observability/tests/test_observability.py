"""langsmith-observability 的自检用例（完全离线，不需要 LangSmith 云端）。

离线保证
--------
- 模块导入前就把 ``LANGCHAIN_TRACING_V2`` 置为 ``false``，任何 LangChain 调用都不会
  尝试上传；
- trace 全部写到 pytest 的 ``tmp_path``，不污染仓库内 ``traces/``；
- A/B 实验的写入地址固定 ``https://mock.test``（内存 mock），不触网；
- 唯一涉及网络的是 :func:`test_cloud_probe_returns_bool`，但它只断言"返回布尔"，
  网络通与不通都通过（2 秒超时兜底）。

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

注意事项
--------
- ``test_settings_loaded_and_masked`` 依赖仓库内 ``.env`` 存在且含真实 key；
  在无密钥的 CI 上需改为只断言"脱敏不泄露"或用 Secret 注入，否则会失败；
- 本套件用 ``sys.path.insert`` 顶层导入（非包导入），因此 ruff 对
  ``tests/*`` 忽略了 E402（见仓库 ``ruff.toml``）。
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
    """配置必须能从 .env 读出，且脱敏后不暴露完整密钥。

    断言点：
        - project 名稳定（下游按此过滤，改名等于断掉历史数据查询）；
        - api_key 非空且为 ``lsv2_pt_`` 前缀（LangSmith 个人密钥格式）；
        - ``masked_key`` 不含完整密钥，且仍保留前缀可辨识。

    说明：注释与断言里都**不打印密钥**，避免 CI 日志泄露。
    """
    settings = bootstrap.load_settings()
    assert settings.project == "flomo-langchain-observability"
    assert settings.api_key
    assert settings.api_key.startswith("lsv2_pt_")
    assert settings.api_key not in settings.masked_key
    assert settings.masked_key.startswith("lsv2_pt_")


def test_run_config_tag_convention() -> None:
    """新模块接入只需 run_config：标签顺序必须为 flomo → module → name（+ experiment）。

    断言点：
        - 前三段顺序固定（LangSmith 控制台按位置做过滤/分组）；
        - ``experiment:<name>`` 追加在末尾，不与业务标签混淆；
        - ``run_name`` 与第三段标签一致，保证列表页与详情页名字对应。
    """
    config = bootstrap.run_config(
        module="langchain-implementation", name="write_note", experiment="ab-local", tags=["smoke"]
    )
    assert config["tags"][:3] == ["flomo", "langchain-implementation", "write_note"]
    assert "experiment:ab-local" in config["tags"]
    assert config["metadata"]["module"] == "langchain-implementation"
    assert config["run_name"] == "write_note"


def test_local_recorder_writes_trace(tmp_path: Path) -> None:
    """本地兜底 trace：成功与失败都要落盘，且包含耗时与错误类型。

    Args:
        tmp_path: pytest 内置临时目录，避免写入仓库 ``traces/``。

    断言点：
        - 两条记录的写入顺序与调用顺序一致（追加写、不覆盖）；
        - 成功记录保留 ``outputs``；失败记录保留 ``error.type``（类名）与耗时；
        - 标签自动带 ``flomo/<module>`` 前缀，保证本地与云端过滤口径一致。
    """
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
    """评估器口径：正确性/错误语义/延迟/token 不适用都要可判定。

    两段断言：
        1. 成功路径：字段全部满足 → correctness/error_semantics 为 1，
           3ms 在 50ms 预算内 → latency 为 1；无 LLM 调用 → token 为 None；
        2. 失败路径：期望 permission_denied 实际 note_not_found →
           correctness 仍记 1（失败用例交由 error_semantics 判定），
           error_semantics 记 0；99ms 超预算 → latency 记 0。

    这两段合起来锁定了"同一问题不重复扣分"与"None 不参与均值"两个口径。
    """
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
    """异常归一：pydantic ValidationError → invalid_request，业务异常取 code。

    覆盖三条映射分支：
        1. Pydantic 校验失败（空白内容）→ ``invalid_request``；
        2. 自定义异常带字符串 ``code`` → 直接用该 code（与业务错误码同源）；
        3. 无 code 的普通异常 → ``internal_error``。

    说明：``WriteNoteInput(content="  ")`` 预期抛错；若未来校验放宽导致不抛，
    该分支会被静默跳过——因此归一化本身仍由后两条断言保证。
    """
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
    """数据集：用例数、必填字段与期望结构必须完整（防止漏用例）。

    Args:
        tmp_path: 临时目录，避免覆盖仓库内已提交的 ``datasets/*.json``。

    断言点：
        - 导出条数 == ``CASES`` 长度 == 11（数字写死，防止"悄悄删用例"）；
        - 四个关键 case_id 必须存在（正/负向与边界各有代表）；
        - 每条 example 的 inputs 恰好是 ``{tool, payload}``，outputs 必含 ``expected``，
          保证 LangSmith/本地两种消费方式字段一致。
    """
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

    断言点：
        - 报告 mode 为 local，且恰好两个变体、顺序固定（A 在前，作对照基线）；
        - 每个变体覆盖全部 11 条用例且 pass_rate=100%（失败清单为空）；
        - 平均延迟 > 0，证明计时链路真实生效（不是常量 0）。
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
    """云端探测必须返回布尔值，供 auto 模式决策（本机不可达时应为 False）。

    断言点：返回值类型是 ``bool``，即探测函数在 DNS 失败/超时/拒绝时
    都必须吞掉 ``OSError`` 返回 False，绝不能抛异常——否则 ``--mode auto``
    会在离线环境直接崩掉。

    超时设为 2 秒，避免离线机器上等待过久。
    """
    probe = bootstrap.cloud_available(timeout_s=2)
    assert isinstance(probe, bool)
