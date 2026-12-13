"""
@file flomo.py
@desc Service 层：负责真实的 HTTP 请求与本地内存 Mock。
"""
import httpx

class FlomoClient:
    def __init__(self, api_url: str):
        self.api_url = api_url
        # 内存模拟数据库
        self._mock_database = [
            {"id": 1, "content": "今天学习了 MCP 协议 #AI", "tag": "AI"},
            {"id": 2, "content": "买牛奶、鸡蛋、面包 #生活", "tag": "生活"},
            {"id": 3, "content": "Python 接口自动化练习 #技术", "tag": "技术"},
        ]

    async def write_note(self, content: str) -> dict:
        if not content:
            raise ValueError("invalid content")
        if not self.api_url:
            raise ValueError("FLOMO_API_URL 未配置")

        # Mock 分支，避免测试时发起真实请求
        if "mock.test" in self.api_url:
            return {"success": True, "message": "mock写入成功"}

        async with httpx.AsyncClient() as client:
            resp = await client.post(self.api_url, json={"content": content})
            if not resp.is_success:
                raise RuntimeError(f"flomo webhook request failed, status:{resp.status_code}, response:{resp.text}")
            return {"success": True, "message": "笔记提交到flomo成功", "rawResponse": resp.text}

    async def search_note(self, keyword: str) -> dict:
        if not keyword:
            raise ValueError("keyword is required")
        results = [item for item in self._mock_database if keyword in item["content"] or keyword in item["tag"]]
        return {"keyword": keyword, "total": len(results), "data": results}

    async def read_note(self, note_id: int) -> dict:
        if not note_id:
            raise ValueError("note id is required")
        for item in self._mock_database:
            if item["id"] == note_id:
                return item
        raise ValueError(f"找不到 ID 为 {note_id} 的笔记")

    async def delete_note(self, note_id: int) -> dict:
        if not note_id:
            raise ValueError("note id is required")
        if note_id == 3:
            raise ValueError(f"无法删除 ID 为 {note_id} 的笔记，权限不足(mock模拟)")
        
        for item in self._mock_database:
            if item["id"] == note_id:
                return {"success": True, "message": f"笔记 (ID: {note_id}) 已成功删除"}
        raise ValueError(f"找不到 ID 为 {note_id} 的笔记，无法删除")
