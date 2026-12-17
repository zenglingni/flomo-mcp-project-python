"""
@file flomo.py
@desc Service 层：负责真实的 HTTP 请求与本地内存 Mock。

职责边界：这里只关心"怎么读写笔记"，不感知 MCP 协议，也不做协议层异常包装，
因此可以被 Controller 层、Agent 客户端、单测任意复用。
"""
from typing import Any

import httpx


class FlomoClient:
    """Flomo 笔记读写客户端。

    真实能力：write_note 走 flomo IWH Webhook 发起 HTTP POST。
    Mock 能力：search/read/delete 操作进程内的内存数据库，便于测试与演示。
    """

    # 💡 类级共享的模拟数据库：Controller 每次工具调用都会新建 FlomoClient，
    # 如果放在 __init__ 里，每个实例都会持有一份副本，"写→搜→删"永远串不起来。
    _mock_database: list[dict[str, Any]] = [
        {"id": 1, "content": "今天学习了 MCP 协议 #AI", "tag": "AI"},
        {"id": 2, "content": "买牛奶、鸡蛋、面包 #生活", "tag": "生活"},
        {"id": 3, "content": "Python 接口自动化练习 #技术", "tag": "技术"},
    ]

    def __init__(self, api_url: str):
        self.api_url = api_url

    async def write_note(self, content: str) -> dict[str, Any]:
        """写入笔记。真实的 flomo IWH Webhook 只支持单向写入。"""
        if not content:
            raise ValueError("invalid content")
        if not self.api_url:
            raise ValueError("FLOMO_API_URL 未配置")

        # 💡 Mock 分支：只要地址含 mock.test 就直接返回，测试时彻底隔离网络
        if "mock.test" in self.api_url:
            return {"success": True, "message": "mock写入成功"}

        # 💡 trust_env=False：忽略 HTTP_PROXY / HTTPS_PROXY 等环境变量。
        # httpx 默认会读取代理配置，环境变量一旦被劫持，webhook 请求就会被改道到攻击者代理。
        async with httpx.AsyncClient(trust_env=False) as client:
            resp = await client.post(self.api_url, json={"content": content})
            if not resp.is_success:
                raise RuntimeError(
                    f"flomo webhook request failed, status:{resp.status_code}, response:{resp.text}"
                )
            return {"success": True, "message": "笔记提交到flomo成功", "rawResponse": resp.text}

    async def search_note(self, keyword: str) -> dict[str, Any]:
        """按关键词搜索：正文或标签命中即算匹配（对应 flomo 的 #tag 语义）。"""
        if not keyword:
            raise ValueError("keyword is required")

        results = [
            item
            for item in self._mock_database
            if keyword in item["content"] or keyword in item["tag"]
        ]
        return {"keyword": keyword, "total": len(results), "data": results}

    def _find_note(self, note_id: int) -> dict[str, Any] | None:
        """在内存库中按 ID 查找笔记。

        :param note_id: 笔记 ID
        :return: 命中时返回库中对象（引用，可被原地删除）；未命中返回 None
        """
        return next((item for item in self._mock_database if item["id"] == note_id), None)

    async def read_note(self, note_id: int) -> dict[str, Any]:
        """按 ID 读取单条笔记，不存在时抛业务异常。"""
        if not note_id:
            raise ValueError("note id is required")

        note = self._find_note(note_id)
        if note is None:
            raise ValueError(f"找不到 ID 为 {note_id} 的笔记")
        return note

    async def delete_note(self, note_id: int) -> dict[str, Any]:
        """按 ID 删除笔记。ID=3 被故意设置成"权限不足"，用于演示异常处理链路。"""
        if not note_id:
            raise ValueError("note id is required")

        # 💡 模拟服务端权限拦截：这条数据不可删除，用来验证 Controller 的异常包装
        if note_id == 3:
            raise ValueError(f"无法删除 ID 为 {note_id} 的笔记，权限不足(mock模拟)")

        note = self._find_note(note_id)
        if note is None:
            raise ValueError(f"找不到 ID 为 {note_id} 的笔记，无法删除")

        # 💡 真正从内存库移除，删除后再搜索/读取能立刻反映结果
        self._mock_database.remove(note)
        return {"success": True, "message": f"笔记 (ID: {note_id}) 已成功删除"}
