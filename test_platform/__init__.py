"""flomo-MCP 用例测试平台（MVP）。

仅包含 Web 层与执行编排，业务能力全部复用仓库既有模块：
- 被测链路：src.agent_client + src.server（MCP stdio）
- 用例模型与回放决策：deepeval_test.cases / evals.promptfoo.providers.replay_llm
"""

__all__ = ["__version__"]

__version__ = "1.0.0"
