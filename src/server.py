"""
@file server.py
@desc Controller 层：MCP Server 入口。负责协议解析与路由分发。

设计要点：
1. 用 FastMCP 装饰器注册工具，Python 类型提示会被自动翻译成大模型能读懂的 JSON Schema。
2. 工具内部只做"取参数 → 调 Service → 拼文本"，业务细节全部下沉到 flomo.py。
3. 所有异常统一包装成 ValueError 抛出，由 MCP 框架转成 isError 响应，
   让大模型能自我纠错，而不是整条协议连接断掉。
"""
import os
import sys

# 💡 核心修复：将当前文件所在的 src 目录加入 sys.path。
# 这样无论你是用 `python src/server.py` 运行，还是被 pytest 导入，都能正确找到 flomo 模块。
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from mcp.server.fastmcp import FastMCP

from flomo import FlomoClient
from security import validate_api_url

# 初始化 FastMCP Server
mcp = FastMCP("flomo-mcp")
# 💡 模块级配置：测试里可以直接 patch 这个变量来模拟"未配置"场景
api_url = os.getenv("FLOMO_API_URL", "")


def get_client() -> FlomoClient:
    """统一的 Service 出口。

    四个工具都从这里取客户端，好处是配置校验只有一处：
    以前只有 write_note 检查 api_url，导致 search/read/delete 在未配置时行为不一致。

    💡 地址校验也收口在这里：拒绝 http 明文外发与非法协议，
    防止 FLOMO_API_URL 被环境变量劫持后，把整库笔记转发给攻击者。
    """
    if not api_url:
        raise ValueError("未配置 FLOMO_API_URL，请设置环境变量")
    return FlomoClient(validate_api_url(api_url))


# ============================================================================
# MCP 工具注册
# 装饰器会把函数签名 + docstring 转成 Tool 的 name/description/inputSchema
# ============================================================================
@mcp.tool()
async def write_note(content: str) -> str:
    """Write note to flomo"""
    client = get_client()
    try:
        res = await client.write_note(content)
        return f"Write success: {res}"
    except Exception as e:
        # 💡 from e 保留原始异常链，排查时能看到真正的根因，而不是只剩一句包装文本
        raise ValueError(f"Execution failed: {str(e)}") from e

@mcp.tool()
async def search_note(keyword: str) -> str:
    """Search notes in flomo"""
    client = get_client()
    try:
        res = await client.search_note(keyword)
        # 💡 把命中的数据一起返回：只给条数的话，大模型还得再调一次 read_note 才知道内容
        return f"Found {res['total']} notes: {res['data']}"
    except Exception as e:
        raise ValueError(f"Execution failed: {str(e)}") from e

@mcp.tool()
async def read_note(id: int) -> str:
    """Read a specific note by ID"""
    client = get_client()
    try:
        res = await client.read_note(id)
        return f"Note Details: {res}"
    except Exception as e:
        raise ValueError(f"Execution failed: {str(e)}") from e

@mcp.tool()
async def delete_note(id: int) -> str:
    """Delete a note by ID"""
    client = get_client()
    try:
        res = await client.delete_note(id)
        return res["message"]
    except Exception as e:
        raise ValueError(f"Execution failed: {str(e)}") from e

if __name__ == "__main__":  # pragma: no cover
    # 以 stdio 模式启动，供 Agent 客户端（或任意 MCP Host）连接
    mcp.run(transport="stdio")
