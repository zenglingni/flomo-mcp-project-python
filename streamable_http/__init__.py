"""flomo MCP 的 Streamable HTTP 原生实现，只包含三个文件：

- ``server.py``：``@mcp.tool()`` 直接声明四个工具，无状态（stateless）服务端 + 按需进度流；
- ``client.py``：官方 SDK 客户端，演示订阅 / 不订阅进度的两种调用方式；
- ``flomo.py``：业务 Service 层，``src/flomo.py`` 的原样副本（零改动）。

    # 服务端
    FLOMO_API_URL=https://mock.test python -m streamable_http.server --port 8766
    # 客户端
    python -m streamable_http.client --url http://127.0.0.1:8766/mcp
"""

__all__ = ["client", "flomo", "server"]
