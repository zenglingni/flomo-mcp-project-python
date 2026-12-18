"""LangChain 版 flomo 流式 HTTP 客户端（httpx + SSE 解析）。

职责
----
既是可复用的客户端库，也是 ``server.py`` 的端到端演示脚本：
把 SSE 字节流解析成结构化事件，再把事件聚合成调用方真正关心的最终结果。

能力
----
- ``write`` / ``search``：POST 流式端点，逐帧产出 ``SSEEvent``，可聚合最终结果；
- ``read`` / ``delete``：一次性 JSON 调用，只对网络错误 / 5xx 有限重试；
- ``healthz`` / ``list_tools``：探活与能力发现；
- 配置化：超时、重试次数、SSE 帧上限均可注入，便于测试与调参。

SSE 解析要点
------------
1. 帧以空行分隔；``data:`` 可能多行，按规范用 ``\\n`` 拼接；
2. ``:`` 开头是注释（心跳 ping），必须忽略——否则会把它当成帧内容导致解析错位；
3. 事件 ID 自增，可用于检测乱序/丢帧；
4. 连接被中途掐断时流会"正常结束"但没有终止事件——显式判为 ``protocol_error``，
   不把截断的半截结果当成功。

错误分层
--------
``network_error``（连不上/超时）、``http_error``（非 200 状态）、
``protocol_error``（帧格式不对或流被截断）、``remote_error``（服务端回了 error 帧）。
客户端不把后两者混为一谈：前者是"链路/协议坏了"，后者是"业务明确失败"。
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
    """客户端侧错误。code 与 HTTP 状态解耦：network / http / protocol / remote。

    属性：
        code: ``network_error`` / ``http_error`` / ``protocol_error`` / ``remote_error``。
        message: 含方法、路径、状态码与响应体片段，便于直接定位。
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class SSEEvent(BaseModel):
    """一帧 SSE 事件。

    ``id`` 允许为 None：对端未给 ``id`` 或给了非数字时不该让整条流失败，
    但正常服务端会连续递增。
    """

    id: Optional[int] = Field(None, description="服务端自增序号，用于检测乱序/丢帧")
    event: Literal["progress", "result", "error"]
    data: dict[str, Any]


class StreamOutcome(BaseModel):
    """一次流式调用的聚合结果（供非流式消费方直接取最终值）。

    同时保留 ``events`` 全量帧，调用方既可用最终值，也能回放进度做 UI。
    """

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
    """客户端配置（预留扩展：超时拆分、重试、SSE 最大帧数）。

    字段：
        base_url: 服务端根地址；实例化时统一去掉尾部斜杠，避免拼出 ``//v1/notes``。
        connect_timeout_s: 建连超时，也用于 write / pool 超时。
        read_timeout_s: 读超时；SSE 场景下是"两次分块之间的最大间隔"。
        max_attempts: 一次性 JSON 接口（读/删/探活）的重试上限，含首次。
        max_sse_events: 单次流的最大帧数，防止异常对端无限发帧打爆内存。
        transport: 注入点，测试用 ``httpx.MockTransport`` 伪造响应。
    """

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
    不要在每次请求里新建 client——那会丢掉连接复用，SSE 场景下还会放大握手开销。

    用法：``async with FlomoSSEClient(settings) as client: ...``，
    退出时自动关闭连接池。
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
        """关闭连接池。不关会留下未释放的 socket（CLI 短进程无感，长驻进程会泄漏）。"""
        await self._client.aclose()

    async def __aenter__(self) -> "FlomoSSEClient":
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        await self.aclose()

    # ------------------------------------------------------------------ 探活
    async def healthz(self) -> dict[str, Any]:
        """探活：返回服务端自述状态（``status`` / ``engine`` / 是否配了地址）。"""
        return await self._json("GET", "/healthz")

    async def list_tools(self) -> list[dict[str, Any]]:
        """工具清单：返回工具数组（name / description / streaming / input_schema）。"""
        payload = await self._json("GET", "/v1/tools")
        return list(payload.get("tools", []))

    # ------------------------------------------------------------------ 流式
    async def astream_write(self, content: str) -> AsyncIterator[SSEEvent]:
        """写入笔记：逐帧产出 progress / result / error。

        参数：
            content: 正文，可含 ``#标签``。
        返回：
            异步迭代器；调用方自行决定是逐帧展示还是用 ``write`` 聚合。
        """
        async for event in self._astream("/v1/notes", {"content": content}):
            yield event

    async def astream_search(self, keyword: str) -> AsyncIterator[SSEEvent]:
        """搜索笔记：逐帧产出。参数为关键词，正文或标签命中即匹配。"""
        async for event in self._astream("/v1/notes/search", {"keyword": keyword}):
            yield event

    async def _astream(self, path: str, payload: dict[str, Any]) -> AsyncIterator[SSEEvent]:
        """打开 SSE 连接并逐帧解析。

        用 ``client.stream`` 而不是 ``client.post``：后者会先读完整响应体，
        流式就退化成"一次性返回"，时序与心跳都无从验证。

        异常：
            ``FlomoClientError("http_error")``：非 200（此时先读出错误体再抛）；
            ``FlomoClientError("protocol_error")``：帧格式问题或帧数超上限。
        """
        received = 0
        async with self._client.stream("POST", path, json=payload) as response:
            if response.status_code != 200:
                # 流式端点正常只在开流前失败，响应体是 JSON 错误体；截断保留便于排查。
                body = (await response.aread()).decode("utf-8", "replace")
                raise FlomoClientError("http_error", f"流式端点返回 {response.status_code}: {body[:300]}")
            async for event in self._iter_events(response):
                received += 1
                # 上限保护：异常对端持续发帧时，宁可报协议错误，也不让内存无界增长。
                if received > self.settings.max_sse_events:
                    raise FlomoClientError("protocol_error", f"SSE 帧数超过上限 {self.settings.max_sse_events}")
                yield event

    async def _iter_events(self, response: httpx.Response) -> AsyncIterator[SSEEvent]:
        """把 SSE 字节流解析成结构化事件：逐行读取、空行分帧、忽略注释行。

        解析状态（事件名 / ID / data 行）保存在闭包变量里，跨行累积、遇空行归零；
        这样多行 ``data:`` 与"字段跨行乱序"都能被正确处理。
        """
        event_name: Optional[str] = None
        event_id: Optional[int] = None
        data_lines: list[str] = []

        def _flush() -> Optional[SSEEvent]:
            """把当前缓冲区转成事件；缓冲区为空返回 None。"""
            nonlocal event_name, event_id, data_lines
            if not data_lines:
                # 只有 event/id 没有 data 的残帧：按规范丢弃，同时清空状态避免污染下一帧。
                event_name, event_id = None, None
                return None
            raw = "\n".join(data_lines)
            name, eid = event_name or "message", event_id
            event_name, event_id, data_lines = None, None, []
            if name == "message":
                # 服务端约定必须带 event 字段；缺失说明对端实现不一致，不能猜语义。
                raise FlomoClientError("protocol_error", f"SSE 帧缺少 event 字段: {raw[:200]}")
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as exc:
                # data 不是合法 JSON：要么被代理改写，要么对端协议不同，都必须显式失败。
                raise FlomoClientError("protocol_error", f"SSE data 不是合法 JSON: {raw[:200]}") from exc
            return SSEEvent(id=eid, event=name, data=data)  # type: ignore[arg-type]

        async for line in response.aiter_lines():
            if line == "":
                # 空行 = 帧结束，这是 SSE 唯一的分帧依据。
                event = _flush()
                if event is not None:
                    yield event
                continue
            if line.startswith(":"):
                continue  # 心跳注释帧（服务端的 ``: ping``），必须忽略
            # 规范允许 ``field:value`` 与 ``field: value`` 两种写法，这里统一去掉一个前导空格。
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
                    # 非数字 ID 只是失去乱序检测能力，不应让整条流失败。
                    event_id = None

        # 流结束但缓冲区仍有数据：兼容"末尾没有空行"的实现，避免丢最后一帧。
        tail = _flush()
        if tail is not None:
            yield tail

    async def write(self, content: str) -> StreamOutcome:
        """写入并聚合结果（内部会做终止事件完整性校验）。"""
        return await self._collect(self.astream_write(content))

    async def search(self, keyword: str) -> StreamOutcome:
        """搜索并聚合结果（内部会做终止事件完整性校验）。"""
        return await self._collect(self.astream_search(keyword))

    async def _collect(self, events: AsyncIterator[SSEEvent]) -> StreamOutcome:
        """消费完整流并做完整性校验：无终止事件判 protocol_error。

        参数：
            events: ``astream_*`` 产出的帧迭代器。
        返回：
            聚合后的 ``StreamOutcome``（result 已填充）。
        异常：
            ``FlomoClientError("protocol_error")``：流结束但既无 result 也无 error，
                典型场景是网关/代理提前断开，必须当失败处理；
            ``FlomoClientError("remote_error")``：服务端明确回了 error 帧。
        """
        outcome = StreamOutcome()
        async for event in events:
            outcome.events.append(event)
            if event.event == "result":
                outcome.result = event.data
            elif event.event == "error":
                outcome.error = event.data
        # 截断流判定：正常结束一定有终止事件；两者都没有说明连接被中途掐断。
        if outcome.result is None and outcome.error is None:
            raise FlomoClientError("protocol_error", "SSE 流结束但未收到 result/error 终止事件")
        if outcome.error is not None:
            raise FlomoClientError("remote_error", f"{outcome.error.get('code')}: {outcome.error.get('message')}")
        return outcome

    # ------------------------------------------------------------------ JSON
    async def read(self, note_id: int) -> dict[str, Any]:
        """读取单条笔记：返回笔记 JSON（id / content / tag）。"""
        return await self._json("GET", f"/v1/notes/{note_id}")

    async def delete(self, note_id: int) -> dict[str, Any]:
        """删除笔记：返回 ``{"success": bool, "message": str}``。"""
        return await self._json("DELETE", f"/v1/notes/{note_id}")

    async def _json(self, method: str, path: str) -> dict[str, Any]:
        """一次性 JSON 调用：只对网络错误和 5xx 有限重试，4xx 直接抛。

        参数：
            method: HTTP 方法（本客户端只用 GET / DELETE）。
            path: 相对 ``base_url`` 的路径。
        返回：
            解析后的 JSON 对象。
        异常：
            ``FlomoClientError("network_error")``：重试耗尽仍连不上；
            ``FlomoClientError("remote_error")``：4xx 或 5xx 重试耗尽，带服务端错误体。
        """
        limit = self.settings.max_attempts
        last_error: FlomoClientError | None = None
        for attempt in range(1, limit + 1):
            try:
                response = await self._client.request(method, path)
            except httpx.HTTPError as exc:
                # 网络层失败：可重试，先记下错误，循环末尾决定是否退避再来。
                last_error = FlomoClientError("network_error", f"{method} {path} 失败: {exc!r}")
            else:
                if response.status_code < 400:
                    return response.json()
                body = response.text
                if response.status_code >= 500 and attempt < limit:
                    # 5xx 且还有次数：记下错误继续重试。
                    last_error = FlomoClientError("http_error", f"{response.status_code}: {body[:300]}")
                else:
                    # 4xx 或重试耗尽：4xx 重试不会变好，直接把服务端错误体透出。
                    raise FlomoClientError("remote_error", f"{response.status_code}: {body[:300]}")
            if attempt < limit:
                # 线性退避（0.1s, 0.2s, ...）：一次性接口调用量小，无需指数退避的复杂度。
                await asyncio.sleep(0.1 * attempt)
        assert last_error is not None
        raise last_error


def _print_event(event: SSEEvent) -> None:
    """CLI 演示：单行打印一帧，进度帧压成 ``进度 n/total message`` 便于人读。"""
    if event.event == "progress":
        print(f"  · 进度 {event.data.get('step')}/{event.data.get('total')} {event.data.get('message', '')}")
    else:
        print(f"  · {event.event} {json.dumps(event.data, ensure_ascii=False)}")


async def run(base_url: str) -> None:
    """端到端演示：healthz → tools → 写（逐帧）→ 搜（逐帧）→ 读/删。

    参数：
        base_url: 服务端根地址，例如 ``http://127.0.0.1:8766``。
    返回：
        无，结果直接打印到终端。
    异常：
        服务端未启动时抛 ``FlomoClientError("network_error")``，CLI 直接把异常抛出即可。
    """
    async with FlomoSSEClient(FlomoClientSettings(base_url=base_url)) as client:
        print(f"[1] /healthz -> {await client.healthz()}")
        print(f"[2] /v1/tools -> {[tool['name'] for tool in await client.list_tools()]}")

        print("[3] 写入（逐帧输出）")
        # 逐帧迭代而不是用 write() 聚合：演示"进度是边执行边到达"的流式效果。
        async for event in client.astream_write("LangChain 写入 #AI"):
            _print_event(event)

        print("[4] 搜索（逐帧输出）")
        async for event in client.astream_search("AI"):
            _print_event(event)

        # 读 ID=1、删 ID=2：删 3 会得到 403，留在错误处理示例里不放进主流程。
        print(f"[5] 读取 -> {await client.read(1)}")
        print(f"[6] 删除 -> {await client.delete(2)}")


def main() -> None:
    """命令行入口：``python langchain-implementation/client.py --base-url http://127.0.0.1:8766``。"""
    parser = argparse.ArgumentParser(description="flomo LangChain SSE 客户端")
    parser.add_argument("--base-url", default="http://127.0.0.1:8766", help="服务端根地址")
    args = parser.parse_args()
    asyncio.run(run(args.base_url))


if __name__ == "__main__":  # pragma: no cover
    main()
