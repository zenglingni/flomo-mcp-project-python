"""deepeval_test 的离线单元测试包（9 条用例，见 ``test_deepeval_suite.py``）。

职责
----
只验证"评测资产本身是否正确"（数据集结构、Judge 适配、指标自检、报告口径），
不评价被评测的 Agent 质量，全流程不联网、不消耗模型额度。

在评测链路中的位置
------------------
位于 ``cases → runner → evaluate → report`` 这条链路的**旁路**：
它导入链路各模块并对其做断言，本身不产出评测分数。

设计边界
--------
为什么保留 ``__init__.py``：pytest 会从含有 ``__init__.py`` 的测试文件一路向上找包根，
从而把仓库根（而不是 ``deepeval_test/tests``）放进 ``sys.path``，
这样 ``import deepeval_test.cases`` 在 CI 的 ``pytest deepeval_test/tests`` 下才能成立。
（仓库根的 ``pytest.ini`` 另设了 ``pythonpath = .``，两者互为兜底：
即使少了一方，另一条路径仍能把仓库根加入 ``sys.path``。）
"""
