"""flomo 业务层：用 LangChain Runnable 链封装笔记读写。

职责
----
1. 数据契约：``WriteNoteInput`` / ``SearchNotesInput`` / ``NoteIdInput`` 等 Pydantic 模型
   同时被 HTTP 路由校验、``/v1/tools`` 清单、``StructuredTool.args_schema`` 三处复用，
   保证「路由接受的参数」与「模型看到的参数」永远同源；
2. 业务实现：``FlomoService`` 把写 / 搜 / 读 / 删拆成可独立重试、可独立观测的小步骤；
3. 链组装：``build_write_chain`` 等把步骤拼成 ``RunnableSequence``，并用 ``run_name``
   给每一步命名——这个名字就是服务端 SSE 进度帧的唯一来源；
4. 工具暴露：``build_tools`` 返回 ``StructuredTool`` 列表，供 ``/v1/tools`` 与 Agent 复用。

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

边界
----
- 本模块只负责「单次业务调用」，不关心 SSE 分帧、心跳与总超时，这些在 ``server.py``；
- 重试只覆盖提交步骤：校验失败重试无意义，收尾不触网，把重试限制在最小范围可避免放大故障；
- 所有可预期失败统一继承 ``FlomoError``，由上层决定映射成 HTTP 状态码还是流内 error 帧。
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

# 标签提取：支持中文、字母、数字、下划线、短横线。
# \w 覆盖 ASCII 字母/数字/下划线，[\u4e00-\u9fff] 补充中文，- 允许「接口-测试」这类复合标签；
# 只用于"提取标签清单"，正文中的 #xxx 原样保留（flomo 的标签语义就是正文内联）。
TAG_PATTERN = re.compile(r"#([\w\u4e00-\u9fff-]+)")


# ============================================================================
# 1. 异常体系：code 供 SSE / JSON 错误体使用，http_status 供路由映射
#
# 为什么要分层而不是只抛 HTTPException：
# - HTTP 层只关心「哪类失败翻译成哪个状态码」，看 http_status；
# - 重试层只关心「这次失败值不值得再试一次」，看异常类型（RetryableUpstreamError）。
#   两者混在一起，容易出现 4xx 被无意义重试、或 5xx 直接失败的情况。
# ============================================================================
class FlomoError(Exception):
    """业务异常基类：所有可预期失败的统一出口。

    属性：
        code: 机器可读错误码，出现在 JSON 错误体 ``error.code`` 与 SSE error 帧的 ``data.code``。
        http_status: 只对一次性 JSON 端点有意义；SSE 端点此时 HTTP 已是 200，
            只能用 error 帧表达失败，无法再改状态码。
        message: 人类/模型可读描述，不含堆栈与内部地址。

    约定：子类只覆写类属性、不覆写 ``__init__``，保证构造方式一致，便于统一捕获与映射。
    """

    code = "flomo_error"
    http_status = 502

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class FlomoConfigError(FlomoError):
    """配置缺失或不安全：``FLOMO_API_URL`` 未配置、URL 非法、或不在 https/本机回环白名单内。

    归为 500 而不是 400——这是部署方的问题，不是调用方传错了参数。
    """

    code = "config_error"
    http_status = 500


class FlomoValidationError(FlomoError):
    """业务参数不合法（Pydantic 之外仍需显式表达的场景）。"""

    code = "validation_error"
    http_status = 422


class NoteNotFoundError(FlomoError):
    """笔记不存在：读/删时按 ID 查不到。"""

    code = "note_not_found"
    http_status = 404


class PermissionDeniedError(FlomoError):
    """权限不足（mock 用 ID=3 演示）：上游明确拒绝，重试不会变好。"""

    code = "permission_denied"
    http_status = 403


class UpstreamError(FlomoError):
    """上游不可重试失败（如 401/403/404 或非预期状态码）。

    错误信息里带状态码与响应体片段，便于定位；这类失败重试只会放大问题。
    """

    code = "upstream_error"
    http_status = 502


class RetryableUpstreamError(UpstreamError):
    """上游可重试失败（5xx / 429 / 网络异常），只给 with_retry 用。

    单独建类是为了让 ``retry_if_exception_type`` 精确命中：既不误重试 4xx，
    也让"是否值得重试"这件事由异常类型而不是字符串判断。
    """


# ============================================================================
# 2. 数据契约：同时用于路由校验、/v1/tools 清单与 LangChain 工具 args_schema
#
# 一份模型三处复用：字段约束只写一次，改一处即同时影响入参校验、工具 Schema 与文档，
# 避免出现「HTTP 能过、Agent 却调不通」的契约漂移。
# ============================================================================
class Note(BaseModel):
    """一条笔记（对外响应模型，不含内部字段）。"""

    id: int = Field(..., description="笔记 ID")
    content: str = Field(..., description="笔记正文")
    tag: str = Field("", description="主标签")


class WriteNoteInput(BaseModel):
    """写入请求。

    约束：
        ``extra="forbid"`` 拒绝未知字段，避免字段名拼错被静默忽略；
        content 去空白后不能为空，防止产生一条空笔记。
    校验发生在"开流之前"：FastAPI 依赖注入阶段就会抛 422，
    客户端因此拿到的是明确的 JSON 错误，而不是一条流内 error 帧。
    """

    model_config = ConfigDict(extra="forbid")

    content: str = Field(..., min_length=1, description="笔记正文，可包含 #标签")

    @field_validator("content")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        # 只填空格/换行的请求没有信息量，直接判非法；返回 strip 后的值，
        # 让后续链拿到的是已规范化的文本（避免下游再次 trim）。
        text = value.strip()
        if not text:
            raise ValueError("content 不能为空白")
        return text


class SearchNotesInput(BaseModel):
    """搜索请求：正文或标签命中即算匹配。"""

    model_config = ConfigDict(extra="forbid")

    keyword: str = Field(..., min_length=1, description="关键词，正文或标签命中即算匹配")

    @field_validator("keyword")
    @classmethod
    def _strip(cls, value: str) -> str:
        # 空白关键词会匹配到所有笔记，语义上等于"无过滤"，因此视为非法输入。
        text = value.strip()
        if not text:
            raise ValueError("keyword 不能为空白")
        return text


class NoteIdInput(BaseModel):
    """按 ID 操作的请求。

    ``ge=1`` 同时拦住 0 与负数：``/v1/notes/0`` 会在路由层得到 422，
    不会落到业务层再报一个含义模糊的 404。
    """

    model_config = ConfigDict(extra="forbid")

    id: int = Field(..., ge=1, description="笔记 ID，必须为正整数")


class WriteNoteResult(BaseModel):
    """写入 / 删除结果：成功标志 + 可直接展示给用户/模型的一句话。"""

    success: bool
    message: str


class SearchNotesResult(BaseModel):
    """搜索结果：回显关键词、命中总数与命中列表（前端可直接渲染）。"""

    keyword: str
    total: int
    notes: list[Note]


# ============================================================================
# 3. 配置：预留扩展（超时、重试、退避、注入 transport 便于单测）
# ============================================================================
class FlomoSettings(BaseModel):
    """业务层配置。

    字段：
        api_url: flomo IWH Webhook 地址。允许为空——启动阶段不校验，服务仍可探活，
            直到真正写笔记时才由 ``require_safe_url`` 抛 ``config_error``。
        timeout_s: 单次 HTTP 调用超时（秒），不含重试累计时间。
        max_attempts: 提交步骤的最大尝试次数（含首次），透传给 ``with_retry``。
        backoff_base_s / backoff_max_s: 指数退避的基与上限，供调参和文档说明。
        transport: 注入点，单测用 ``httpx.MockTransport`` 替换真实网络，避免用例触网。
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    api_url: str = ""
    timeout_s: float = 10.0
    max_attempts: int = Field(3, ge=1)
    backoff_base_s: float = Field(0.2, ge=0.0)
    backoff_max_s: float = Field(2.0, ge=0.0)
    transport: Optional[httpx.AsyncBaseTransport] = None

    @classmethod
    def from_env(cls) -> "FlomoSettings":
        """从环境变量构造；数值非法时回退默认值，避免脏配置导致启动失败。

        参数：
            无，直接读取 ``FLOMO_API_URL`` / ``FLOMO_TIMEOUT_S`` / ``FLOMO_MAX_ATTEMPTS`` /
            ``FLOMO_BACKOFF_BASE_S`` / ``FLOMO_BACKOFF_MAX_S``。
        返回：
            新的 ``FlomoSettings`` 实例。
        异常：
            不抛异常——非法数值只记 warning 并回退默认值，保证服务总能起来。
        """

        def _float(name: str, default: float) -> float:
            # 逐个变量容错：一个写错的超时不该拖垮整个服务启动。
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
        """返回可用地址；不满足安全约束时抛配置异常。

        规则：
            https 一律允许；http 仅允许 localhost / 127.0.0.1 / ::1（方便本机 mock 联调）；
            其余（含 file:// 与其他 http 公网地址）一律拒绝，防止被构造的 URL 引到内网。
        返回：
            去首尾空白后的 URL。
        异常：
            ``FlomoConfigError``：未配置、URL 非法、或命中安全限制。
        """
        url = self.api_url.strip()
        if not url:
            raise FlomoConfigError("未配置 FLOMO_API_URL，请设置环境变量")
        try:
            parsed = httpx.URL(url)
        except Exception as exc:  # noqa: BLE001 - InvalidURL 等统一转配置错误
            raise FlomoConfigError(f"FLOMO_API_URL 非法: {url!r}") from exc
        # 主机名小写归一，避免 LOCALHOST / 127.0.0.1 这类大小写变体绕过白名单。
        host = (parsed.host or "").lower()
        # 白名单式判断：默认拒绝，只有明确安全的组合才放行（https 任意主机 / http 本机回环）。
        if parsed.scheme == "https" or (parsed.scheme == "http" and host in {"localhost", "127.0.0.1", "::1"}):
            return url
        raise FlomoConfigError(f"UNSAFE_API_URL: 仅允许 https（本机调试可用 http://127.0.0.1），实际为 {url!r}")


# ============================================================================
# 4. 内容格式化
# ============================================================================
def format_content(content: str) -> tuple[str, list[str]]:
    """规范化正文并提取标签。

    参数：
        content: 原始正文，可能来自用户输入或模型输出。
    返回：
        ``(规范化文本, 标签列表)``。文本保证：换行统一为 ``\\n``、每行去首尾空白、
        连续 3 个及以上换行压成 1 个空行、整体去首尾空白；标签保持首次出现顺序且去重。
    异常：
        无，纯字符串处理。

    设计取舍：
        只做"不改变语义"的整理（空白与换行），不改写措辞、不从正文里删除标签——
        flomo 的标签语义就是正文中的 ``#xxx``，拆出去会改变用户写下的内容。
    """
    # 先统一换行符再逐行 trim：避免 \r\n / \r 在 split 时留下带 \r 的空行。
    lines = [line.strip() for line in content.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    # 3 个以上连续换行折叠成一个空行：保留段落分隔，去掉手抖多敲的空行。
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    tags: list[str] = []
    # 保序去重：同一标签重复出现只记一次，但正文里的 #xxx 原样保留。
    for match in TAG_PATTERN.finditer(text):
        tag = match.group(1)
        if tag not in tags:
            tags.append(tag)
    return text, tags


def build_webhook_payload(content: str) -> dict[str, Any]:
    """构造 flomo IWH Webhook 请求体（标签内联在正文里，不拆包）。

    参数：
        content: 原始正文。
    返回：
        ``{"content": 规范化文本}``。
    异常：
        无。

    只保留 content 一个字段：IWH 协议只识别正文，多余字段可能被上游忽略或拒绝；
    标签不单独传递，是因为 flomo 通过正文里的 ``#xxx`` 落标签。
    """
    text, _tags = format_content(content)
    return {"content": text}


# ============================================================================
# 5. Service：内存 mock + 真实 webhook（提交步骤可注入 transport 以隔离网络）
# ============================================================================
class FlomoService:
    """笔记读写服务；链上的每一步都是它的一个方法。

    为什么用类：链需要共享同一份配置（超时 / 重试 / transport），
    且各步骤要通过 ``self`` 访问同一份内存库。
    """

    # 类级共享内存库：保证"写→搜→删"在任意实例间保持一致。
    # 用类属性而非实例属性——路由、工具、测试各自 new 了 Service，共享状态必须跨实例生效。
    _mock_database: list[Note] = [
        Note(id=1, content="今天学习了 MCP 协议 #AI", tag="AI"),
        Note(id=2, content="买牛奶、鸡蛋、面包 #生活", tag="生活"),
        Note(id=3, content="Python 接口自动化练习 #技术", tag="技术"),
    ]

    def __init__(self, settings: FlomoSettings) -> None:
        self.settings = settings

    @classmethod
    def reset_mock_database(cls) -> None:
        """恢复种子数据：用例之间隔离状态。

        用重新赋值而不是 ``clear()``：实例通过类属性查表，整体重建列表即可一次性生效，
        也不会影响到别名引用（如已构建的链持有的同一个 service 对象）。
        """
        cls._mock_database = [
            Note(id=1, content="今天学习了 MCP 协议 #AI", tag="AI"),
            Note(id=2, content="买牛奶、鸡蛋、面包 #生活", tag="生活"),
            Note(id=3, content="Python 接口自动化练习 #技术", tag="技术"),
        ]

    # ------------------------------------------------------------- 写入链路
    def prepare_write(self, payload: dict[str, Any]) -> dict[str, Any]:
        """步骤 1：校验 + 格式化 + 地址安全校验（不触网，失败即终止整条链）。

        参数：
            payload: 路由透传的原始 ``{"content": ...}``。
        返回：
            ``{"url": 安全地址, "payload": webhook 请求体}``，作为提交步骤的输入。
        异常：
            ``pydantic.ValidationError``（路由层已先拦一次，这里兜底）、
            ``FlomoConfigError``（未配置或地址不安全）。

        之所以单独成步：配置错误能立刻失败，不必先发出一次注定失败的 HTTP 请求。
        """
        data = WriteNoteInput(**payload)
        url = self.settings.require_safe_url()
        return {"url": url, "payload": build_webhook_payload(data.content)}

    async def submit_write(self, prepared: dict[str, Any]) -> dict[str, Any]:
        """步骤 2：提交到 flomo（mock 短路 / 真实 HTTP），失败时抛可重试异常。

        参数：
            prepared: ``prepare_write`` 的输出（已含安全 URL 与规范化载荷）。
        返回：
            ``{"status": HTTP 状态码, "message": 成功文案}``。
        异常：
            ``RetryableUpstreamError``：网络异常 / 5xx / 429，``with_retry`` 会退避重试；
            ``UpstreamError``：其余非 2xx，重试无意义，直接失败。
        """
        url: str = prepared["url"]
        # mock 短路：URL 含 mock.test 时直接返回成功，本地演示与测试都不触网。
        if "mock.test" in url:
            return {"status": 200, "message": "mock写入成功"}
        async with httpx.AsyncClient(
            timeout=self.settings.timeout_s,
            trust_env=False,
            follow_redirects=False,
            # 注入点：单测传入 MockTransport 即可隔离网络，生产为 None 走真实实现。
            transport=self.settings.transport,
        ) as client:
            try:
                resp = await client.post(url, json=prepared["payload"])
            except httpx.HTTPError as exc:
                # 连接失败 / 超时多为瞬时问题，归为可重试，交给 with_retry 决定次数。
                raise RetryableUpstreamError(f"flomo webhook 网络异常: {exc!r}") from exc
        # 5xx 与 429 表示"暂时不可用"，值得退避后再试。
        if resp.status_code >= 500 or resp.status_code == 429:
            raise RetryableUpstreamError(f"flomo webhook 暂时不可用, status:{resp.status_code}")
        # 其余非 2xx（401/403/404 等）重试不会变好，直接失败并带上响应体片段便于定位。
        if not resp.is_success:
            raise UpstreamError(f"flomo webhook request failed, status:{resp.status_code}, response:{resp.text}")
        return {"status": resp.status_code, "message": "笔记提交到flomo成功"}

    def finalize_write(self, submitted: dict[str, Any]) -> WriteNoteResult:
        """步骤 3：把提交结果收敛成对外契约。

        参数：
            submitted: 提交步骤的输出。
        返回：
            ``WriteNoteResult``（对外 JSON / 流内 result 的最终形态）。
        异常：
            无。

        单独成步的价值：进度帧能区分「已提交成功」与「已收尾完成」，
        未来要加落库 / 通知也有明确挂载点。
        """
        return WriteNoteResult(success=True, message=str(submitted["message"]))

    # ------------------------------------------------------------- 搜索链路
    def prepare_search(self, payload: dict[str, Any]) -> SearchNotesInput:
        """步骤 1：校验关键词（去空白后不能为空）。"""
        return SearchNotesInput(**payload)

    def run_search(self, data: SearchNotesInput) -> SearchNotesResult:
        """步骤 2：扫描内存库，正文或标签命中即匹配。

        参数：
            data: 已校验的关键词。
        返回：
            ``SearchNotesResult``：回显关键词、命中数与命中列表（无命中时 ``total=0``）。
        异常：
            无。
        """
        results = [note for note in self._mock_database if data.keyword in note.content or data.keyword in note.tag]
        logger.info("搜索完成", extra={"keyword": data.keyword, "total": len(results)})
        return SearchNotesResult(keyword=data.keyword, total=len(results), notes=results)

    # ------------------------------------------------------------- 读 / 删
    def read(self, payload: dict[str, Any]) -> Note:
        """按 ID 读取；不存在抛 404 语义异常。

        参数：
            payload: ``{"id": int}``。
        返回：
            命中的 ``Note``。
        异常：
            ``NoteNotFoundError``（映射 404）。
        """
        data = NoteIdInput(**payload)
        note = self._find(data.id)
        if note is None:
            raise NoteNotFoundError(f"找不到 ID 为 {data.id} 的笔记")
        return note

    def delete(self, payload: dict[str, Any]) -> WriteNoteResult:
        """按 ID 删除；ID=3 固定权限不足。

        参数：
            payload: ``{"id": int}``。
        返回：
            ``WriteNoteResult``（成功标志 + 提示文案）。
        异常：
            ``PermissionDeniedError``（映射 403）、``NoteNotFoundError``（映射 404）。
        """
        data = NoteIdInput(**payload)
        # 固定规则：ID=3 用于演示"权限不足"分支，让 403 分层有稳定的触发入口。
        if data.id == 3:
            raise PermissionDeniedError(f"无法删除 ID 为 {data.id} 的笔记，权限不足(mock模拟)")
        note = self._find(data.id)
        if note is None:
            raise NoteNotFoundError(f"找不到 ID 为 {data.id} 的笔记，无法删除")
        self._mock_database.remove(note)
        return WriteNoteResult(success=True, message=f"笔记 (ID: {data.id}) 已成功删除")

    def _find(self, note_id: int) -> Note | None:
        """在内存库中线性查找；数据量是演示级（个位数），无需建索引。"""
        return next((note for note in self._mock_database if note.id == note_id), None)


# ============================================================================
# 6. Chain 组装：run_name 即 SSE 进度阶段名，服务端按名字映射进度
#
# key 必须与链上 ``run_name`` 完全一致；value 为 (序号, 总数, 进度文案)。
# 改名等于改对外契约：服务端靠这张表把 on_chain_start 翻成 progress 帧，测试也以此断言顺序。
# ============================================================================
STAGE_WRITE = {"validate": (1, 3, "校验参数与配置"), "submit": (2, 3, "提交到 flomo"), "finalize": (3, 3, "写入完成")}
STAGE_SEARCH = {"validate": (1, 2, "开始检索"), "search": (2, 2, "检索完成")}


def build_write_chain(service: FlomoService) -> Runnable:
    """写链：validate → submit（带重试）→ finalize。

    参数：
        service: 提供三个步骤方法及重试配置（``max_attempts``）。
    返回：
        ``RunnableSequence``，根 ``run_name="write_note"``，供服务端识别根链结束事件。
    异常：
        构建期不抛；运行期由各步骤抛出 ``FlomoError`` 子类。

    为什么只给 submit 挂重试：validate 是纯本地校验（重试无意义），finalize 不触网，
    只有提交会遭遇瞬时网络/上游故障，把重试限制在这一步可避免故障被放大。
    """
    submit = RunnableLambda(service.submit_write).with_retry(
        stop_after_attempt=service.settings.max_attempts,
        # 指数退避 + 抖动：抖动让多实例不同时重试，避免二次尖峰。
        wait_exponential_jitter=True,
        # 只认自定义的可重试异常，4xx 与校验错误不会被重试放大。
        retry_if_exception_type=(RetryableUpstreamError,),
    )
    return (
        # run_name 是进度帧锚点：必须与 STAGE_WRITE 的 key 保持同名。
        RunnableLambda(service.prepare_write).with_config(run_name="validate")
        | submit.with_config(run_name="submit")
        | RunnableLambda(service.finalize_write).with_config(run_name="finalize")
    ).with_config(run_name="write_note")


def build_search_chain(service: FlomoService) -> Runnable:
    """搜索链：validate → search。

    参数：
        service: 提供检索步骤。
    返回：
        ``RunnableSequence``，根 ``run_name="search_note"``。
    异常：
        构建期不抛。
    """
    return (
        RunnableLambda(service.prepare_search).with_config(run_name="validate")
        | RunnableLambda(service.run_search).with_config(run_name="search")
    ).with_config(run_name="search_note")


def build_read_chain(service: FlomoService) -> Runnable:
    """读链：单步（一次性 JSON，无进度帧）。

    参数：
        service: 提供读取方法。
    返回：
        单节点 ``RunnableLambda``，``run_name="read_note"``。
    """
    return RunnableLambda(service.read).with_config(run_name="read_note")


def build_delete_chain(service: FlomoService) -> Runnable:
    """删链：单步（一次性 JSON，无进度帧）。

    参数：
        service: 提供删除方法。
    返回：
        单节点 ``RunnableLambda``，``run_name="delete_note"``。
    """
    return RunnableLambda(service.delete).with_config(run_name="delete_note")


# ============================================================================
# 7. LangChain 工具：同一批能力以 StructuredTool 暴露，供 /v1/tools 与 Agent 复用
# ============================================================================
def build_tools(service: FlomoService) -> list[StructuredTool]:
    """构建 4 个 LangChain 工具（args_schema 与路由校验同源）。

    参数：
        service: 工具底层复用的业务实例。
    返回：
        按 ``write_note`` / ``search_note`` / ``read_note`` / ``delete_note`` 顺序排列的
        ``StructuredTool`` 列表。

    工具返回字符串（人类/模型可读），HTTP 路由返回结构化 JSON —— 同一业务两种呈现；
    ``args_schema`` 直接用路由同款 Pydantic 模型，避免两套参数定义漂移。
    """
    write_chain = build_write_chain(service)
    search_chain = build_search_chain(service)
    read_chain = build_read_chain(service)
    delete_chain = build_delete_chain(service)

    # 下面四个适配函数只做"结构化结果 → 模型可读文本"的转换，不复用路由的 JSON 序列化，
    # 因为工具输出要直接喂给 LLM，纯文本比 JSON 更省 token 也更稳。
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
