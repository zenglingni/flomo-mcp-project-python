"""把 `src/server.py` 的 FastMCP 工具桥接到 Streamable HTTP 端点。

解决什么问题
------------
`src/server.py` 目前只能以 stdio 传输运行，Agent 必须把它作为子进程拉起。
一旦要让多个客户端（浏览器、远程 Agent、调试脚本）同时使用这些工具，
stdio 就不够用了：它天然是一对一、且要求同机。

本模块不做任何工具逻辑的复制，而是通过 FastMCP 的公开 API
（`list_tools()` / `call_tool()`）把**同一套工具实现**挂到 Streamable HTTP 传输层上：

    stdio:  src/server.py  ──mcp.run(transport="stdio")──►  Agent 子进程
    HTTP :  src/server.py  ──FlomoRegistry──► streamable_http.server.create_app()

因此两种传输共享同一份参数校验、业务实现与异常包装，不存在"改了 stdio 忘了 HTTP"的漂移风险。

为什么要做结果归一化
--------------------
FastMCP 的 `call_tool()` 返回的是 SDK 内部类型（`Sequence[ContentBlock]` 或 dict），
而 MCP 协议要求 `tools/call` 的结果形如 `{"content": [...], "isError": bool}`。
不归一化的话，JSON 序列化会因为 pydantic 对象而失败，或者客户端读到意料外的结构。

错误语义的两层区分（很重要）
----------------------------
- **协议层错误**：工具名不存在、参数不是对象 → JSON-RPC `-32602`，由传输层返回；
- **工具执行失败**：业务异常（如未配置 API、笔记不存在）→ `isError: true` 的**正常结果**。
  MCP 规范要求这样做：让大模型看到错误文本并自我纠错，而不是让整条调用以协议错误结束。
  若把业务失败写成 JSON-RPC error，Agent 侧的 ReAct 循环往往会直接中断，而不是重试别的参数。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from typing import Any, Dict, List

# 保证无论从仓库根目录还是其它工作目录启动，都能 import 到 src 包。
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

import uvicorn  # noqa: E402 - 必须在 sys.path 调整之后导入项目内模块
from mcp.server.fastmcp.exceptions import ToolError  # noqa: E402

from src.server import mcp  # noqa: E402
from streamable_http.server import ToolRegistry, create_app  # noqa: E402

logger = logging.getLogger("streamable_http.flomo_bridge")


def _normalize_result(result: Any) -> Dict[str, Any]:
    """把 FastMCP 的返回值转成 MCP `tools/call` 规定的结构。

    三种来源形态：
    1. `Sequence[ContentBlock]`：工具返回 str 时 SDK 自动包成的文本块列表；
    2. `(unstructured, structured)` 元组：声明了 outputSchema 的工具会走结构化输出；
    3. `dict`：结构化结果本身。

    处理原则：一律转成 `content` 文本块，`isError` 缺省为 false（不写这个字段等于 false）。
    同时保留 `structuredContent`，让支持结构化输出的客户端仍能拿到原始对象；
    但**不依赖它**，因为部分旧客户端只认 `content`。
    """
    if isinstance(result, tuple):
        # 元组形态的第一位就是非结构化内容，后续位的结构化部分在下面再补
        unstructured, structured = result[0], (result[1] if len(result) > 1 else None)
        normalized = _normalize_result(unstructured)
        if isinstance(structured, dict):
            normalized["structuredContent"] = structured
        return normalized

    if isinstance(result, dict):
        return {
            "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
            "structuredContent": result,
        }

    blocks: List[Dict[str, Any]] = []
    items = result if isinstance(result, (list, tuple)) else [result]
    for item in items:
        if hasattr(item, "model_dump"):
            # ContentBlock 是 pydantic 模型；exclude_none 去掉 type 之外的冗余空字段，
            # 避免响应体里出现一堆 "annotations": null
            blocks.append(item.model_dump(exclude_none=True))
        elif isinstance(item, dict):
            blocks.append(item)
        else:
            blocks.append({"type": "text", "text": str(item)})

    if not blocks:
        blocks.append({"type": "text", "text": ""})
    return {"content": blocks}


class FlomoRegistry(ToolRegistry):
    """把 `src/server.py` 注册的 4 个 flomo 工具适配为传输层的工具注册表。

    设计取舍：不缓存工具清单。
    工具只有 4 个，`mcp.list_tools()` 是纯内存操作；缓存反而会带来
    "运行期新增工具后 HTTP 端点看不见"的一致性问题（FastMCP 支持动态注册）。
    """

    server_name = "flomo-mcp-http"
    """对外暴露的服务名。

    与 stdio 版的名称区分开：客户端日志里能立刻看出当前走的是哪种传输，
    排查"Agent 连的是 stdio 还是 HTTP"时不用再去猜配置。
    """

    async def list_tools(self) -> List[Dict[str, Any]]:
        """把 FastMCP 的工具元数据转成协议需要的 name/description/inputSchema。

        `inputSchema` 由 FastMCP 依据 Python 类型提示自动生成，
        所以 HTTP 端点暴露的参数约束与 stdio 完全一致（含 required、类型、默认值）。
        """
        tools = await mcp.list_tools()
        return [
            {
                "name": tool.name,
                "description": tool.description or "",
                "inputSchema": tool.inputSchema,
            }
            for tool in tools
        ]

    async def call(self, name: str, arguments: Dict[str, Any]) -> Any:
        """执行工具。

        返回值的两种分支对应上一节说明的错误分层：
        - 工具不存在：抛 `ValueError` → 传输层翻译成 `-32602`；
        - 工具执行失败（ToolError，含参数校验失败与业务异常）：返回 `isError: true` 结果。
        """
        # 每次调用都重新取一次工具清单，而不是复用列表接口缓存：
        # FastMCP 支持运行期动态注册，缓存会让"新加的工具 HTTP 端点看不见"，
        # 这类问题在长跑服务里几乎无法自证。4 个工具的 list_tools() 是纯内存操作，代价可忽略。
        available = {tool.name for tool in await mcp.list_tools()}
        if name not in available:
            # 抛 ValueError 而不是 ToolError：前者在传输层被翻译成 -32602（协议层错误），
            # 后者会被当成"工具执行失败"的 isError 结果——工具压根不存在时，
            # 让大模型去"改参数重试"是错误的引导。
            raise ValueError(f"未知工具: {name}")

        try:
            result = await mcp.call_tool(name, arguments)
        except ToolError as exc:
            # ToolError 覆盖"参数校验失败"与"工具内部抛异常"两类情形。
            # 这里统一转成 isError 结果：客户端（大模型）能看到原因并调整参数重试。
            logger.info("工具 %s 执行失败: %s", name, exc)
            return {"content": [{"type": "text", "text": str(exc)}], "isError": True}

        return _normalize_result(result)


app = create_app(FlomoRegistry())
"""供 `uvicorn streamable_http.flomo_bridge:app` 直接引用的 ASGI 应用。"""


def main() -> None:
    """命令行启动入口。

    与 demo 服务端的默认端口刻意错开（8766 vs 8765），便于两者同时运行对比。

    示例：
        FLOMO_API_URL=https://flomo.example/api python -m streamable_http.flomo_bridge
    """
    parser = argparse.ArgumentParser(description="flomo MCP Server 的 Streamable HTTP 入口")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认仅本机")
    parser.add_argument("--port", type=int, default=8766, help="监听端口")
    parser.add_argument("--log-level", default="info", help="uvicorn 日志级别")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.log_level == "debug" else logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )

    if not os.getenv("FLOMO_API_URL"):
        # 不阻止启动：工具调用会以 isError 返回"未配置"，比启动即崩更利于排查
        logger.warning("未配置 FLOMO_API_URL，所有工具调用都会返回配置错误")
    logger.info("flomo MCP over Streamable HTTP: http://%s:%s/mcp", args.host, args.port)
    uvicorn.run(app, host=args.host, port=args.port, log_level=args.log_level)


if __name__ == "__main__":
    main()
