"""Streamable HTTP 传输层的独立实现（服务端 + 客户端 + 共享协议层）。

本包是**新增的独立模块**，与项目现有的 `src/`（stdio 版 MCP Server 与 Agent）、
`evals/`（评测资产）没有任何导入关系，也不改动它们的任何行为：

    streamable_http/
    ├── protocol.py  双方共享的 JSON-RPC 常量、错误码与 SSE 序列化
    ├── server.py    Streamable HTTP 服务端（单一 /mcp 端点，POST/GET/DELETE）
    └── client.py    Streamable HTTP 客户端（握手、流式收发、状态机、重试）

快速验证（两个终端）：

    # 终端 1
    python -m streamable_http.server --port 8765

    # 终端 2
    python -m streamable_http.client --url http://127.0.0.1:8765

依赖：starlette、uvicorn、httpx（均已由本项目的 mcp/openai 依赖间接安装，无需新增）。

注意：`from streamable_http.server import app` 才会触发 uvicorn 导入；
日常使用不需要预先 import 本包，直接 `python -m streamable_http.server` 即可。
"""

__all__ = ["client", "protocol", "server"]
