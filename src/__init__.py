"""Flomo MCP 服务端源码包。

分层约定：
- ``server.py``   Controller 层：FastMCP 注册工具、参数校验、异常兜底（对外协议唯一出口）。
- ``flomo.py``    Service 层：真实 flomo HTTP 写入 + 进程内内存 Mock 库，不感知 MCP 协议。
- ``agent_client.py`` 独立 Agent 客户端：以 stdio 拉起本包的服务端进程，跑 ReAct 工具调用闭环。

该文件仅作为包标记存在，不包含可执行逻辑；保留空实现是为了让 ``import src.xxx``
在任意工作目录下都能被识别为普通包（而非依赖命名空间包行为）。
"""
