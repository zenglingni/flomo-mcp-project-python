"""DeepEval 评测资产包：判分模型、数据集、执行器、指标与报告。

职责
----
本包把「MCP Agent 的自动化评测」从单元测试里独立出来，提供一条可单独运行的链路：

    cases.py   用例与对照样本（评测输入的唯一来源）
      ↓
    runner.py  用回放 LLM 驱动真实的 MCP 子进程，把一次 Agent 运行转成 LLMTestCase
      ↓
    evaluate_cases.py  组装 DeepEval 指标（确定性指标 + real 模式的 GEval）并执行
      ↓
    report.py  把原生 EvaluationResult 聚合成 JSON / Markdown 报告
      ↓
    run_deepeval.py  命令行入口，串联以上四步并按门禁返回退出码

在评测链路中的位置
------------------
本文件只做包声明与全局约束说明，不含可执行逻辑；``deepeval_test/tests`` 是它的离线
单元测试子包（不放在 tests/ 是为了让评测资产与仓库主测试目录解耦，可独立分发运行）。

设计边界
--------
- 默认不联网：offline 模式只跑确定性指标（工具名、工具参数、延迟），
  仅用于验证测试链路与可复现性，不作为模型质量结论；
- real 模式使用 DeepSeek 作为 Judge，指标结果属于模型质量结论，报告必须标注
  执行模式、Judge 名称、数据集指纹与代码版本，便于复现与追溯；
- 用例与阈值全部入库（``cases.py`` / ``evaluate_cases.py``），报告只陈述实测结果，
  禁止在报告里手工追加结论或挑选有利轮次。
"""
