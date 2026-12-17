"""Streamable HTTP 协议的 DeepEval 测试套件。

目录结构
--------
    cases.py       19 条场景的元数据（覆盖六类需求维度，标注边界/异常注入）
    runner.py      起真实 uvicorn、执行场景、采集结构化证据
    metrics.py     6 个 DeepEval 自定义确定性指标 + 判别力自检
    report.py      Markdown / JSON 报告（含延迟分布、吞吐、错误率、覆盖度）
    run_deepeval.py 命令行入口：跑场景 → 跑 DeepEval → 采覆盖度 → 出报告

直接运行
--------
    python -m tests.deepeval_transport.run_deepeval
    python -m tests.deepeval_transport.run_deepeval --fail-under 1.0 --skip-coverage

零 LLM 调用：所有指标都是规则判定，因此无需 DEEPSEEK_API_KEY，可在离线 CI 中稳定复现。
"""

__all__ = ["cases", "metrics", "report", "runner"]
