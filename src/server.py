"""
@file server.py
@desc Controller 层：MCP Server 入口。负责协议解析与路由分发。
"""
import os
import sys

# 💡 核心修复：将当前文件所在的 src 目录加入 sys.path。
# 这样无论你是用 `python src/server.py` 运行，还是被 pytest 导入，都能正确找到 flomo 模块。
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from mcp.server.fastmcp import FastMCP
from flomo import FlomoClient

# 初始化 FastMCP Server
mcp = FastMCP("flomo-mcp")
api_url = os.getenv("FLOMO_API_URL", "")

# 使用装饰器注册工具，Python 的类型提示会自动生成大模型能看懂的 JSON Schema
@mcp.tool()
async def write_note(content: str) -> str:
    """Write note to flomo"""
    if not api_url:
        raise ValueError("未配置 FLOMO_API_URL，请设置环境变量")
    client = FlomoClient(api_url)
    try:
        res = await client.write_note(content)
        return f"Write success: {res}"
    except Exception as e:
        raise ValueError(f"Execution failed: {str(e)}")

@mcp.tool()
async def search_note(keyword: str) -> str:
    """Search notes in flomo"""
    client = FlomoClient(api_url)
    try:
        res = await client.search_note(keyword)
        return f"Found {res['total']} notes."
    except Exception as e:
        raise ValueError(f"Execution failed: {str(e)}")

@mcp.tool()
async def read_note(id: int) -> str:
    """Read a specific note by ID"""
    client = FlomoClient(api_url)
    try:
        res = await client.read_note(id)
        return f"Note Details: {res}"
    except Exception as e:
        raise ValueError(f"Execution failed: {str(e)}")

@mcp.tool()
async def delete_note(id: int) -> str:
    """Delete a note by ID"""
    client = FlomoClient(api_url)
    try:
        res = await client.delete_note(id)
        return res["message"]
    except Exception as e:
        raise ValueError(f"Execution failed: {str(e)}")

if __name__ == "__main__":
    # 以 stdio 模式启动，供 Client 连接
    mcp.run(transport="stdio")