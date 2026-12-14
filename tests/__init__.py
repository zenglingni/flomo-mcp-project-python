"""测试包入口（仅包标记，无可执行逻辑）。

测试分层与文件对应关系：
- L1 Controller 白盒：``test_controller.py``（工具注册/异常包装）、``test_delete_note.py``（delete_note 专项）
- L2 Service 单测：``test_service.py``（CRUD 边界 + respx 拦截真实 HTTP 分支）
- L3 端到端：``test_e2e.py``（真实子进程 stdio 握手）
- L4 协议门禁：``check_trace.py``（状态机校验器，独立 CLI，也可被 test_e2e 导入复用）
- 其他：``test_hallucination.py``（大模型幻觉拦截）、``test_agent.py``（Agent 客户端）

注意：本包存在 ``__init__.py`` 是必需的——test_e2e.py 用 ``from .check_trace import ...``
做相对导入，缺少该文件会退化为命名空间包并导致 ImportError。
"""
