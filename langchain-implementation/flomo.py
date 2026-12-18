"""flomo 业务层：用 LangChain Runnable 链封装笔记读写。

为什么用 Chain 而不是裸函数
--------------------------
LangChain 的 ``astream_events(version="v2")`` 会把链上每个具名步骤（``run_name``）
的 ``on_chain_start/end`` 作为事件抛出来。服务端据此把"校验 → 提交 → 收尾"直接映射成
SSE 进度帧，不需要业务代码手工回调，也不会出现"日志有进度、SSE 没进度"的两套实现。

重试
----
只用 ``Runnable.with_retry`` 包住**提交**这一步：
- ``stop_after_attempt`` 控制次数，``wait_exponential_jitter`` 做指数退避 + 抖动；
- ``retry_if_exception_type`` 只对 5xx / 429 / 网络异常重试，4xx 直接失败，避免无意义放大。

安全
----
出网固定 ``trust_env=False``（忽略被劫持的代理变量）、``follow_redirects=False``（防 SSRF）、
显式超时；地址只允许 https 或本机回环。
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any, Optional

import httpx
from langchain_core.runnables import Runnable, RunnableLambda
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ConfigDict, Field, field_validator

logger = logging.getLogger("langchain_impl.flomo")

# 标签提取：支持中文、字母、数字、下划线、短横线
TAG_PATTERN = re.compile(r"#([\w\u4e00-\u9fff-]+)")


# ============================================================================
# 1. 异常体系：code 供 SSE / JSON 错误体使用，http_status 供路由映射
# ============================================================================
class FlomoError(Exception):
    """业务异常基类。"""

    code = "flomo_error"
    http_status = 502

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class FlomoConfigError(FlomoError):
    """配置缺失或不安全。"""

    code = "config_error"
    http_status = 500


class FlomoValidationError(FlomoError):
    """业务参数不合法。"""

    code = "validation_error"
    http_status = 422


class NoteNotFoundError(FlomoError):
    """笔记不存在。"""

    code = "note_not_found"
    http_status = 404


class PermissionDeniedError(FlomoError):
    """权限不足（mock 用 ID=3 演示）。"""

    code = "permission_denied"
    http_status = 403


class UpstreamError(FlomoError):
    """上游不可重试失败。"""

    code = "upstream_error"
    http_status = 502


class RetryableUpstreamError(UpstreamError):
    """上游可重试失败（5xx / 429 / 网络异常），只给 with_retry 用。"""


# ============================================================================
# 2. 数据契约：同时用于路由校验、/v1/tools 清单与 LangChain 工具 args_schema
# ============================================================================
class Note(BaseModel):
    """一条笔记。"""

    id: int = Field(..., description="笔记 ID")
    content: str = Field(..., description="笔记正文")
    tag: str = Field("", description="主标签")


class WriteNoteInput(BaseModel):
    """写入请求。"""

    model_config = ConfigDict(extra="forbid")

    content: str = Field(..., min_length=1, description="笔记正文，可包含 #标签")

    @field_validator("content")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("content 不能为空白")
        return text


class SearchNotesInput(BaseModel):
    """搜索请求。"""

    model_config = ConfigDict(extra="forbid")

    keyword: str = Field(..., min_length=1, description="关键词，正文或标签命中即算匹配")

    @field_validator("keyword")
    @classmethod
    def _strip(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("keyword 不能为空白")
        return text


class NoteIdInput(BaseModel):
    """按 ID 操作的请求。"""

    model_config = ConfigDict(extra="forbid")

    id: int = Field(..., ge=1, description="笔记 ID，必须为正整数")


class WriteNoteResult(BaseModel):
    """写入 / 删除结果。"""

    success: bool
    message: str


class SearchNotesResult(BaseModel):
    """搜索结果。"""

    keyword: str
    total: int
    notes: list[Note]


# ============================================================================
# 3. 配置：预留扩展（超时、重试、退避、注入 transport 便于单测）
# ============================================================================
class FlomoSettings(BaseModel):
    """业务层配置。"""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    api_url: str = ""
    timeout_s: float = 10.0
    max_attempts: int = Field(3, ge=1)
    backoff_base_s: float = Field(0.2, ge=0.0)
    backoff_max_s: float = Field(2.0, ge=0.0)
    transport: Optional[httpx.AsyncBaseTransport] = None

    @classmethod
    def from_env(cls) -> "FlomoSettings":
        """从环境变量构造；数值非法时回退默认值，避免脏配置导致启动失败。"""

        def _float(name: str, default: float) -> float:
            try:
                return float(os.getenv(name, default))
            except ValueError:
                logger.warning("环境变量 %s 非法，使用默认值 %s", name, default)
                return default

        return cls(
            api_url=os.getenv("FLOMO_API_URL", ""),
            timeout_s=_float("FLOMO_TIMEOUT_S", 10.0),
            max_attempts=int(_float("FLOMO_MAX_ATTEMPTS", 3)),
            backoff_base_s=_float("FLOMO_BACKOFF_BASE_S", 0.2),
            backoff_max_s=_float("FLOMO_BACKOFF_MAX_S", 2.0),
        )

    def require_safe_url(self) -> str:
        """返回可用地址；不满足安全约束时抛配置异常。"""
        url = self.api_url.strip()
        if not url:
            raise FlomoConfigError("未配置 FLOMO_API_URL，请设置环境变量")
        try:
            parsed = httpx.URL(url)
        except Exception as exc:  # noqa: BLE001 - InvalidURL 等统一转配置错误
            raise FlomoConfigError(f"FLOMO_API_URL 非法: {url!r}") from exc
        host = (parsed.host or "").lower()
        if parsed.scheme == "https" or (parsed.scheme == "http" and host in {"localhost", "127.0.0.1", "::1"}):
            return url
        raise FlomoConfigError(f"UNSAFE_API_URL: 仅允许 https（本机调试可用 http://127.0.0.1），实际为 {url!r}")


# ============================================================================
# 4. 内容格式化
# ============================================================================
def format_content(content: str) -> tuple[str, list[str]]:
    """规范化正文并提取标签：统一换行、去行尾空白、压缩连续空行、标签去重。"""
    lines = [line.strip() for line in content.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    tags: list[str] = []
    for match in TAG_PATTERN.finditer(text):
        tag = match.group(1)
        if tag not in tags:
            tags.append(tag)
    return text, tags


def build_webhook_payload(content: str) -> dict[str, Any]:
    """构造 flomo IWH Webhook 请求体（标签内联在正文里，不拆包）。"""
    text, _tags = format_content(content)
    return {"content": text}


# ============================================================================
# 5. Service：内存 mock + 真实 webhook（提交步骤可注入 transport 以隔离网络）
# ============================================================================
class FlomoService:
    """笔记读写服务；链上的每一步都是它的一个方法。"""

    # 类级共享内存库：保证"写→搜→删"在任意实例间保持一致
    _mock_database: list[Note] = [
        Note(id=1, content="今天学习了 MCP 协议 #AI", tag="AI"),
        Note(id=2, content="买牛奶、鸡蛋、面包 #生活", tag="生活"),
        Note(id=3, content="Python 接口自动化练习 #技术", tag="技术"),
    ]

    def __init__(self, settings: FlomoSettings) -> None:
        self.settings = settings

    @classmethod
    def reset_mock_database(cls) -> None:
        """恢复种子数据：用例之间隔离状态。"""
        cls._mock_database = [
            Note(id=1, content="今天学习了 MCP 协议 #AI", tag="AI"),
            Note(id=2, content="买牛奶、鸡蛋、面包 #生活", tag="生活"),
            Note(id=3, content="Python 接口自动化练习 #技术", tag="技术"),
        ]

    # ------------------------------------------------------------- 写入链路
    def prepare_write(self, payload: dict[str, Any]) -> dict[str, Any]:
        """步骤 1：校验 + 格式化 + 地址安全校验（不触网，失败即终止整条链）。"""
        data = WriteNoteInput(**payload)
        url = self.settings.require_safe_url()
        return {"url": url, "payload": build_webhook_payload(data.content)}

    async def submit_write(self, prepared: dict[str, Any]) -> dict[str, Any]:
        """步骤 2：提交到 flomo（mock 短路 / 真实 HTTP），失败时抛可重试异常。"""
        url: str = prepared["url"]
        if "mock.test" in url:
            return {"status": 200, "message": "mock写入成功"}
        async with httpx.AsyncClient(
            timeout=self.settings.timeout_s,
            trust_env=False,
            follow_redirects=False,
            transport=self.settings.transport,
        ) as client:
            try:
                resp = await client.post(url, json=prepared["payload"])
            except httpx.HTTPError as exc:
                raise RetryableUpstreamError(f"flomo webhook 网络异常: {exc!r}") from exc
        if resp.status_code >= 500 or resp.status_code == 429:
            raise RetryableUpstreamError(f"flomo webhook 暂时不可用, status:{resp.status_code}")
        if not resp.is_success:
            raise UpstreamError(f"flomo webhook request failed, status:{resp.status_code}, response:{resp.text}")
        return {"status": resp.status_code, "message": "笔记提交到flomo成功"}

    def finalize_write(self, submitted: dict[str, Any]) -> WriteNoteResult:
        """步骤 3：把提交结果收敛成对外契约。"""
        return WriteNoteResult(success=True, message=str(submitted["message"]))

    # ------------------------------------------------------------- 搜索链路
    def prepare_search(self, payload: dict[str, Any]) -> SearchNotesInput:
        """步骤 1：校验关键词。"""
        return SearchNotesInput(**payload)

    def run_search(self, data: SearchNotesInput) -> SearchNotesResult:
        """步骤 2：扫描内存库，正文或标签命中即匹配。"""
        results = [note for note in self._mock_database if data.keyword in note.content or data.keyword in note.tag]
        logger.info("搜索完成", extra={"keyword": data.keyword, "total": len(results)})
        return SearchNotesResult(keyword=data.keyword, total=len(results), notes=results)

    # ------------------------------------------------------------- 读 / 删
    def read(self, payload: dict[str, Any]) -> Note:
        """按 ID 读取；不存在抛 404 语义异常。"""
        data = NoteIdInput(**payload)
        note = self._find(data.id)
        if note is None:
            raise NoteNotFoundError(f"找不到 ID 为 {data.id} 的笔记")
        return note

    def delete(self, payload: dict[str, Any]) -> WriteNoteResult:
        """按 ID 删除；ID=3 固定权限不足。"""
        data = NoteIdInput(**payload)
        if data.id == 3:
            raise PermissionDeniedError(f"无法删除 ID 为 {data.id} 的笔记，权限不足(mock模拟)")
        note = self._find(data.id)
        if note is None:
            raise NoteNotFoundError(f"找不到 ID 为 {data.id} 的笔记，无法删除")
        self._mock_database.remove(note)
        return WriteNoteResult(success=True, message=f"笔记 (ID: {data.id}) 已成功删除")

    def _find(self, note_id: int) -> Note | None:
        return next((note for note in self._mock_database if note.id == note_id), None)


# ============================================================================
# 6. Chain 组装：run_name 即 SSE 进度阶段名，服务端按名字映射进度
# ============================================================================
STAGE_WRITE = {"validate": (1, 3, "校验参数与配置"), "submit": (2, 3, "提交到 flomo"), "finalize": (3, 3, "写入完成")}
STAGE_SEARCH = {"validate": (1, 2, "开始检索"), "search": (2, 2, "检索完成")}


def build_write_chain(service: FlomoService) -> Runnable:
    """写链：validate → submit（带重试）→ finalize。"""
    submit = RunnableLambda(service.submit_write).with_retry(
        stop_after_attempt=service.settings.max_attempts,
        wait_exponential_jitter=True,
        retry_if_exception_type=(RetryableUpstreamError,),
    )
    return (
        RunnableLambda(service.prepare_write).with_config(run_name="validate")
        | submit.with_config(run_name="submit")
        | RunnableLambda(service.finalize_write).with_config(run_name="finalize")
    ).with_config(run_name="write_note")


def build_search_chain(service: FlomoService) -> Runnable:
    """搜索链：validate → search。"""
    return (
        RunnableLambda(service.prepare_search).with_config(run_name="validate")
        | RunnableLambda(service.run_search).with_config(run_name="search")
    ).with_config(run_name="search_note")


def build_read_chain(service: FlomoService) -> Runnable:
    """读链：单步（一次性 JSON）。"""
    return RunnableLambda(service.read).with_config(run_name="read_note")


def build_delete_chain(service: FlomoService) -> Runnable:
    """删链：单步（一次性 JSON）。"""
    return RunnableLambda(service.delete).with_config(run_name="delete_note")


# ============================================================================
# 7. LangChain 工具：同一批能力以 StructuredTool 暴露，供 /v1/tools 与 Agent 复用
# ============================================================================
def build_tools(service: FlomoService) -> list[StructuredTool]:
    """构建 4 个 LangChain 工具（args_schema 与路由校验同源）。

    工具返回字符串（人类/模型可读），HTTP 路由返回结构化 JSON —— 同一业务两种呈现。
    """
    write_chain = build_write_chain(service)
    search_chain = build_search_chain(service)
    read_chain = build_read_chain(service)
    delete_chain = build_delete_chain(service)

    async def _write(content: str) -> str:
        result: WriteNoteResult = await write_chain.ainvoke({"content": content})
        return f"Write success: {result.model_dump()}"

    async def _search(keyword: str) -> str:
        result: SearchNotesResult = await search_chain.ainvoke({"keyword": keyword})
        return f"Found {result.total} notes: {[note.model_dump() for note in result.notes]}"

    async def _read(id: int) -> str:
        note: Note = await read_chain.ainvoke({"id": id})
        return f"Note Details: {note.model_dump()}"

    async def _delete(id: int) -> str:
        result: WriteNoteResult = await delete_chain.ainvoke({"id": id})
        return result.message

    return [
        StructuredTool.from_function(
            coroutine=_write, name="write_note", description="Write note to flomo", args_schema=WriteNoteInput
        ),
        StructuredTool.from_function(
            coroutine=_search, name="search_note", description="Search notes in flomo", args_schema=SearchNotesInput
        ),
        StructuredTool.from_function(
            coroutine=_read, name="read_note", description="Read a specific note by ID", args_schema=NoteIdInput
        ),
        StructuredTool.from_function(
            coroutine=_delete, name="delete_note", description="Delete a note by ID", args_schema=NoteIdInput
        ),
    ]
