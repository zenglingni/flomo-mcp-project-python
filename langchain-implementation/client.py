"""LangChain 版 flomo 流式 HTTP 客户端（httpx + SSE 解析）。

能力
----
- ``write`` / ``search``：POST 流式端点，逐帧产出 ``SSEEvent``，可聚合最终结果；
- ``read`` / ``delete``：一次性 JSON 调用，只对网络错误/5xx 有限重试；
- ``healthz`` / ``list_tools``：探活与能力发现；
- 配置化：超时、重试次数、SSE 帧上限均可注入，预留扩展。

SSE 解析要点
------------
1. 帧以空行分隔；``data:`` 可能多行，按规范用 ``\\n`` 拼接；
2. ``:`` 开头是注释（心跳 ping），必须忽略；
3. 事件 ID 自增，可用于检测乱序/丢帧；
4. 连接被中途掐断时流会"正常结束"但没有终止事件——显式判为 ``protocol_error``，
   不把截断的半截结果当成功。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
from typing import Any, AsyncIterator, Literal, Optional

import httpx
from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger("langchain_impl.client")

# 终端事件名：收到其一即认为本次流式调用结束
TERMINAL_EVENTS = {"result", "error"}


class FlomoClientError(Exception):
    """客户端侧错误。code 与 HTTP 状态解耦：network / http / protocol / remote。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class SSEEvent(BaseModel):
    """一帧 SSE 事件。"""

    id: Optional[int] = Field(None, description="服务端自增序号，用于检测乱序/丢帧")
    event: Literal["progress", "result", "error"]
    data: dict[str, Any]


class StreamOutcome(BaseModel):
    """一次流式调用的聚合结果（供非流式消费方直接取最终值）。"""

    events: list[SSEEvent] = Field(default_factory=list)
    result: Optional[dict[str, Any]] = None
    error: Optional[dict[str, Any]] = None

    @property
    def progress_steps(self) -> list[tuple[int, int]]:
        """抽取 (step, total) 序列，供断言"时序正确、无缺帧"。"""
        return [
            (int(event.data.get("step", 0)), int(event.data.get("total", 0)))
            for event in self.events
            if event.event == "progress"
        ]


class FlomoClientSettings(BaseModel):
    """客户端配置（预留扩展：超时拆分、重试、SSE 最大帧数）。"""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    base_url: str = "http://127.0.0.1:8766"
    connect_timeout_s: float = Field(5.0, gt=0)
    read_timeout_s: float = Field(30.0, gt=0)
    max_attempts: int = Field(2, ge=1, description="一次性 JSON 接口的重试上限")
    max_sse_events: int = Field(1000, ge=1, description="单次流的最大帧数，防异常流打爆内存")
    transport: Optional[httpx.AsyncBaseTransport] = None


class FlomoSSEClient:
    """基于 httpx 的 flomo 客户端。

    注意：``httpx.AsyncClient`` 带连接池，实例复用时才享受 keep-alive；
    不要在每次请求里新建 client。
    """

    def __init__(self, settings: FlomoClientSettings | None = None) -> None:
        self.settings = settings or FlomoClientSettings()
        self._client = httpx.AsyncClient(
            base_url=self.settings.base_url.rstrip("/"),
            timeout=httpx.Timeout(
                connect=self.settings.connect_timeout_s,
                read=self.settings.read_timeout_s,
                write=self.settings.connect_timeout_s,
                pool=self.settings.connect_timeout_s,
            ),
            trust_env=False,  # 不吃环境变量里的代理，避免请求被改道
            follow_redirects=False,
            transport=self.settings.transport,
        )

    async def aclose(self) -> None:
        """关闭连接池。"""
        await self._client.aclose()

    async def __aenter__(self) -> "FlomoSSEClient":
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        await self.aclose()

    # ------------------------------------------------------------------ 探活
    async def healthz(self) -> dict[str, Any]:
        """探活。"""
        return await self._json("GET", "/healthz")

    async def list_tools(self) -> list[dict[str, Any]]:
        """工具清单。"""
        payload = await self._json("GET", "/v1/tools")
        return list(payload.get("tools", []))

    # ------------------------------------------------------------------ 流式
    async def astream_write(self, content: str) -> AsyncIterator[SSEEvent]:
        """写入笔记：逐帧产出 progress / result / error。"""
        async for event in self._astream("/v1/notes", {"content": content}):
            yield event

    async def astream_search(self, keyword: str) -> AsyncIterator[SSEEvent]:
        """搜索笔记：逐帧产出。"""
        async for event in self._astream("/v1/notes/search", {"keyword": keyword}):
            yield event

    async def _astream(self, path: str, payload: dict[str, Any]) -> AsyncIterator[SSEEvent]:
        """打开 SSE 连接并逐帧解析。

        用 ``client.stream`` 而不是 ``client.post``：后者会先读完整响应体，
        流式就退化成"一次性返回"，时序与心跳都无从验证。
        """
        received = 0
        async with self._client.stream("POST", path, json=payload) as response:
            if response.status_code != 200:
                body = (await response.aread()).decode("utf-8", "replace")
                raise FlomoClientError("http_error", f"流式端点返回 {response.status_code}: {body[:300]}")
            async for event in self._iter_events(response):
                received += 1
                if received > self.settings.max_sse_events:
                    raise FlomoClientError("protocol_error", f"SSE 帧数超过上限 {self.settings.max_sse_events}")
                yield event

    async def _iter_events(self, response: httpx.Response) -> AsyncIterator[SSEEvent]:
        """把 SSE 字节流解析成结构化事件：逐行读取、空行分帧、忽略注释行。"""
        event_name: Optional[str] = None
        event_id: Optional[int] = None
        data_lines: list[str] = []

        def _flush() -> Optional[SSEEvent]:
            """把当前缓冲区转成事件；缓冲区为空返回 None。"""
            nonlocal event_name, event_id, data_lines
            if not data_lines:
                event_name, event_id = None, None
                return None
            raw = "\n".join(data_lines)
            name, eid = event_name or "message", event_id
            event_name, event_id, data_lines = None, None, []
            if name == "message":
                # 服务端约定必须带 event 字段；缺失说明对端实现不一致
                raise FlomoClientError("protocol_error", f"SSE 帧缺少 event 字段: {raw[:200]}")
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise FlomoClientError("protocol_error", f"SSE data 不是合法 JSON: {raw[:200]}") from exc
            return SSEEvent(id=eid, event=name, data=data)  # type: ignore[arg-type]

        async for line in response.aiter_lines():
            if line == "":
                event = _flush()
                if event is not None:
                    yield event
                continue
            if line.startswith(":"):
                continue  # 心跳注释帧
            field, _, value = line.partition(":")
            value = value[1:] if value.startswith(" ") else value
            if field == "event":
                event_name = value
            elif field == "data":
                data_lines.append(value)
            elif field == "id":
                try:
                    event_id = int(value)
                except ValueError:
                    event_id = None

        # 流结束但缓冲区仍有数据：处理"末尾没有空行"的实现
        tail = _flush()
        if tail is not None:
            yield tail

    async def write(self, content: str) -> StreamOutcome:
        """写入并聚合结果。"""
        return await self._collect(self.astream_write(content))

    async def search(self, keyword: str) -> StreamOutcome:
        """搜索并聚合结果。"""
        return await self._collect(self.astream_search(keyword))

    async def _collect(self, events: AsyncIterator[SSEEvent]) -> StreamOutcome:
        """消费完整流并做完整性校验：无终止事件判 protocol_error。"""
        outcome = StreamOutcome()
        async for event in events:
            outcome.events.append(event)
            if event.event == "result":
                outcome.result = event.data
            elif event.event == "error":
                outcome.error = event.data
        if outcome.result is None and outcome.error is None:
            raise FlomoClientError("protocol_error", "SSE 流结束但未收到 result/error 终止事件")
        if outcome.error is not None:
            raise FlomoClientError("remote_error", f"{outcome.error.get('code')}: {outcome.error.get('message')}")
        return outcome

    # ------------------------------------------------------------------ JSON
    async def read(self, note_id: int) -> dict[str, Any]:
        """读取单条笔记。"""
        return await self._json("GET", f"/v1/notes/{note_id}")

    async def delete(self, note_id: int) -> dict[str, Any]:
        """删除笔记。"""
        return await self._json("DELETE", f"/v1/notes/{note_id}")

    async def _json(self, method: str, path: str) -> dict[str, Any]:
        """一次性 JSON 调用：只对网络错误和 5xx 有限重试，4xx 直接抛。"""
        limit = self.settings.max_attempts
        last_error: FlomoClientError | None = None
        for attempt in range(1, limit + 1):
            try:
                response = await self._client.request(method, path)
            except httpx.HTTPError as exc:
                last_error = FlomoClientError("network_error", f"{method} {path} 失败: {exc!r}")
            else:
                if response.status_code < 400:
                    return response.json()
                body = response.text
                if response.status_code >= 500 and attempt < limit:
                    last_error = FlomoClientError("http_error", f"{response.status_code}: {body[:300]}")
                else:
                    # 4xx 或重试耗尽：透出服务端错误体，便于定位
                    raise FlomoClientError("remote_error", f"{response.status_code}: {body[:300]}")
            if attempt < limit:
                await asyncio.sleep(0.1 * attempt)
        assert last_error is not None
        raise last_error


def _print_event(event: SSEEvent) -> None:
    """CLI 演示：单行打印一帧。"""
    if event.event == "progress":
        print(f"  · 进度 {event.data.get('step')}/{event.data.get('total')} {event.data.get('message', '')}")
    else:
        print(f"  · {event.event} {json.dumps(event.data, ensure_ascii=False)}")


async def run(base_url: str) -> None:
    """端到端演示：healthz → tools → 写（逐帧）→ 搜（逐帧）→ 读/删。"""
    async with FlomoSSEClient(FlomoClientSettings(base_url=base_url)) as client:
        print(f"[1] /healthz -> {await client.healthz()}")
        print(f"[2] /v1/tools -> {[tool['name'] for tool in await client.list_tools()]}")

        print("[3] 写入（逐帧输出）")
        async for event in client.astream_write("LangChain 写入 #AI"):
            _print_event(event)

        print("[4] 搜索（逐帧输出）")
        async for event in client.astream_search("AI"):
            _print_event(event)

        print(f"[5] 读取 -> {await client.read(1)}")
        print(f"[6] 删除 -> {await client.delete(2)}")


def main() -> None:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="flomo LangChain SSE 客户端")
    parser.add_argument("--base-url", default="http://127.0.0.1:8766", help="服务端根地址")
    args = parser.parse_args()
    asyncio.run(run(args.base_url))


if __name__ == "__main__":  # pragma: no cover
    main()
