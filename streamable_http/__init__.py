"""flomo MCP 的 Streamable HTTP 原生实现，只包含三个文件。

文件职责
--------
- ``server.py``：``@mcp.tool()`` 直接声明四个工具，组合成无状态（stateless）服务端，
  并按响应形态拆成两个端点（流式 SSE / 一次性 JSON）与按需进度流；
- ``client.py``：官方 SDK 客户端，演示"订阅进度 / 不订阅进度"两种调用方式；
- ``flomo.py``：业务 Service 层，``src/flomo.py`` 的原样副本（零改动）。

为什么 ``flomo.py`` 是副本而不是 import
---------------------------------------
``src/`` 与 ``streamable_http/`` 是两个独立的可运行入口：``src`` 以 stdio 启动，
``streamable_http`` 以 HTTP 启动；两者的 import 根不同（``src`` 依赖 ``sys.path`` 注入）。
复制一份可以让本目录自成一体、复制即用；代价是"两份实现可能漂移"，
由 ``tests/test_streamable_http.py::test_flomo_copy_is_identical_to_src`` 逐字节守卫：
两条文件只要差一个字节，测试立即变红。要改业务逻辑请改 ``src/flomo.py``，再同步复制。

为什么是两个端点
----------------
官方 SDK 的 ``json_response`` 是 server 级配置，无法按工具切换；
因此建两个 ``FastMCP`` 实例（各自 ``stateless_http=True``），再用 Starlette
把两个 Streamable HTTP 路由挂到 ``/mcp/stream`` 与 ``/mcp/json``。
副作用是工具清单被拆开，客户端必须合并两个端点的 ``tools/list``。

运行
----
    # 服务端（无状态，两个端点）
    FLOMO_API_URL=https://mock.test python -m streamable_http.server --port 8766
    # 客户端演示（默认就指向上面两个端点）
    python -m streamable_http.client \\
        --stream-url http://127.0.0.1:8766/mcp/stream \\
        --json-url http://127.0.0.1:8766/mcp/json

``python -m streamable_http.server`` 之所以能跑：``-m`` 会先执行本 ``__init__``
（仅定义文档与 ``__all__``，不建立连接、不读配置），再执行目标模块的
``if __name__ == "__main__"`` 分支，因此导入本包没有任何副作用。

详细说明（端点表、按需进度、错误语义、排查表）见 ``streamable_http/README.md``。
"""

__all__ = ["client", "flomo", "server"]
