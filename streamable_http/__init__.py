"""Streamable HTTP 传输层的独立实现（服务端 + 客户端 + 共享协议层 + flomo 桥接）。

本包与项目现有的 `src/`（stdio 版 MCP Server 与 Agent）、`evals/`（评测资产）保持单向依赖：
`src/` 不知道本包存在，本包只通过 FastMCP 的公开 API 代理它的工具，因此 stdio 行为完全不受影响。

    streamable_http/
    ├── protocol.py      双方共享的 JSON-RPC 常量、错误码与 SSE 序列化
    ├── server.py        Streamable HTTP 服务端（单一 /mcp 端点，POST/GET/DELETE）
    ├── client.py        Streamable HTTP 客户端（握手、流式收发、状态机、重试）
    └── flomo_bridge.py  把 src/server.py 的 4 个工具挂到同一端点（与 stdio 共享实现）

两种运行形态：

    # A. 传输层自测：内置 demo 工具集（echo / stream_progress）
    python -m streamable_http.server --port 8765

    # B. 真实工具：复用 src/server.py 的 FastMCP 工具
    FLOMO_API_URL=https://flomo.example/api python -m streamable_http.flomo_bridge --port 8766

    # 客户端演示（针对 demo 工具集）
    python -m streamable_http.client --url http://127.0.0.1:8765

依赖：starlette、uvicorn、httpx（均已由本项目的 mcp/openai 依赖间接安装，无需新增）。

注意：`from streamable_http.server import app` 才会触发 uvicorn 导入；
`from streamable_http.flomo_bridge import app` 还会连带导入 `src/server.py`（并读取一次 FLOMO_API_URL）。
"""

__all__ = ["client", "flomo_bridge", "protocol", "server"]

