"""LangSmith 可观测性基础接入层：环境变量、客户端、标签规范、本地兜底追踪。

职责
----
1. **配置装载**：把仓库根 ``.env`` 与模块 ``.env`` 依次读入 ``os.environ``，
   再归一化成 :class:`LangSmithSettings`；
2. **追踪装配**：:func:`configure_tracing` 把 ``LANGCHAIN_*`` 写回环境变量，
   让 LangChain 内置 Tracer 自动把 run 上报到 LangSmith；
3. **标签规范**：:func:`run_config` 生成带统一 tags/metadata 的 ``RunnableConfig``，
   保证不同模块的 run 在 LangSmith 控制台可用同一套前缀过滤；
4. **离线兜底**：:class:`LocalTraceRecorder` 把输入/输出/耗时/错误写 JSONL，
   云端不可达时观测链路依旧完整；
5. **可达性探测**：:func:`cloud_available` 供实验脚本 ``--mode auto`` 决策。

设计意图
--------
1. **零重复配置**：新模块只需 ``from bootstrap import run_config``，
   拿到带统一 tags/metadata 的 ``RunnableConfig``，追踪自动生效（LangChain 原生）。
2. **云端不可用不阻塞开发**：云端 API 不可达时，``LocalTraceRecorder`` 把
   input/output/耗时/错误写入 JSONL，保证观测链路在离线环境同样可用。
3. **密钥不外泄**：只从环境变量或 ``.env`` 读取，日志里始终脱敏
   （对外只暴露 :attr:`LangSmithSettings.masked_key`）。

边界与已知限制
--------------
- 不引入 ``python-dotenv``：自写解析仅支持 ``KEY=VALUE`` 单行写法，
  不支持 ``export`` 前缀、多行值与变量插值；无法解析的行静默跳过，不报错。
- :func:`configure_tracing` 只影响**之后**创建的 Tracer。LangChain 在导入/实例化
  时读取 ``LANGCHAIN_TRACING_V2``，所以进程内必须早于 ``import langchain_core`` 调用；
  跨进程（如 server 启动）则提前 export 环境变量即可。
- :func:`cloud_available` 只做 DNS + TCP **443** 探测，不校验密钥/HTTP 状态码；
  若 ``LANGCHAIN_ENDPOINT`` 指向非 443 端口，会被误判为"不可达"（当前官方地址固定 443）。
- :class:`LocalTraceRecorder` 是同步追加写、按天分文件，无缓冲与轮转、无并发保护；
  高 QPS 场景需另做批量落盘（见 ``reports/observability-report.md`` 优化建议）。

环境变量（写入 ``langsmith-observability/.env``，该文件已被 .gitignore 覆盖）
--------------------------------------------------------------------------
    LANGCHAIN_TRACING_V2=true
    LANGCHAIN_ENDPOINT=https://api.smith.langchain.com
    LANGCHAIN_API_KEY=lsv2_pt_xxx
    LANGCHAIN_PROJECT=flomo-langchain-observability
    LANGCHAIN_TIMEOUT_S=10          # 可选，默认 10 秒

安全约定：密钥只允许来自环境变量或本地 ``.env``，日志与报告中只允许出现
``masked_key``（前 8 位 + ``...`` + 后 4 位）。
"""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from pydantic import BaseModel, Field

logger = logging.getLogger("langsmith_observability.bootstrap")

# 目录锚点：用 __file__ 定位，保证从仓库根或任意 cwd 执行脚本时路径都稳定
MODULE_DIR = Path(__file__).resolve().parent
REPO_ROOT = MODULE_DIR.parent
TRACE_DIR = MODULE_DIR / "traces"

# 统一标签前缀：在 LangSmith 里按 flomo / module / experiment 三段过滤
TAG_PREFIX = "flomo"


class LangSmithSettings(BaseModel):
    """接入配置。缺 key 时自动降级为仅本地追踪。

    字段说明：
        api_key: LangSmith 个人/服务密钥（``lsv2_pt_...``）。空字符串表示
            "未配置"，此时 :func:`configure_tracing` 会关闭云端上报。
        endpoint: 云端 API 地址，默认官方 SaaS，私有化部署时改这里。
        project: LangSmith 项目名，所有 run/trace 归属到该项目下。
        tracing_enabled: 总开关（来自 ``LANGCHAIN_TRACING_V2``）。
        timeout_s: 云端请求超时（秒），要求 > 0；网络不稳时调大可减少重试失败。
    """

    api_key: str = ""
    endpoint: str = Field("https://api.smith.langchain.com")
    project: str = Field("flomo-langchain-observability")
    tracing_enabled: bool = True
    timeout_s: float = Field(10.0, gt=0)

    @property
    def masked_key(self) -> str:
        """脱敏后的 key，用于日志与报告。

        Returns:
            形如 ``lsv2_pt_...abcd`` 的字符串；未配置时返回 ``"<empty>"``。

        Notes:
            只保留前 8 位与后 4 位，保证日志可定位"用的是哪把 key"又不泄露完整值。
            密钥短于 12 字符时前后两段会重叠——这是刻意接受的折中，实际密钥远长于此。
        """
        if not self.api_key:
            return "<empty>"
        return f"{self.api_key[:8]}...{self.api_key[-4:]}"


def _load_dotenv() -> None:
    """极简 .env 加载：仓库根 .env 与模块 .env，先读到的仓库根生效。

    **实际优先级**（与最初注释里的"模块优先"相反，以实现为准）：
        已 export 的环境变量 > 仓库根 ``.env`` > 模块 ``.env`` > 代码默认值。

    原因是遍历顺序为"仓库根 → 模块"，写入时用 ``if key not in os.environ``
    的 setdefault 语义：仓库根先写入后，同名键在模块文件中会被跳过。
    当前两个文件键名不重叠（根 ``.env`` 是模型密钥，模块 ``.env`` 是
    ``LANGCHAIN_*``），因此日常使用无感；若未来出现同名键，需要显式 export
    才能稳定覆盖。

    不引入 python-dotenv 依赖，避免为新模块扩大依赖面。

    Returns:
        None。副作用是向 ``os.environ`` 注入键值。

    Raises:
        OSError: 文件存在但不可读（权限/编码问题）时由 ``read_text`` 抛出。

    Notes:
        - 只识别 ``KEY=VALUE``；``#`` 开头与不含 ``=`` 的行直接跳过；
        - 值两端成对的 ``"`` / ``'`` 会被剥离；
        - 不支持 ``export`` 前缀、多行值与 ``${VAR}`` 插值——够用即可。
    """
    for path in (REPO_ROOT / ".env", MODULE_DIR / ".env"):
        if not path.exists():
            continue
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            # 跳过空行、注释行与不合法的键值行，保证解析永不因脏数据中断
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key, value = key.strip(), value.strip().strip('"').strip("'")
            # 不覆盖已有环境变量：显式 export 优先于文件
            if key and key not in os.environ:
                os.environ[key] = value


def load_settings() -> LangSmithSettings:
    """读取配置（.env → 环境变量），供 bootstrap 与实验脚本共用。

    Returns:
        归一化后的 :class:`LangSmithSettings`。缺少 ``LANGCHAIN_API_KEY``
        不抛错，而是返回空 key（由上层决定是否降级为纯本地追踪）。

    Raises:
        ValueError: ``LANGCHAIN_TIMEOUT_S`` 不是合法数字时由 ``float()`` 抛出。

    Notes:
        ``LANGCHAIN_TRACING_V2`` 采用宽松真值判断：``1/true/yes`` 视为开启，
        其余一律视为关闭，避免不同人写 ``True`` / ``on`` 时行为不一致。
    """
    _load_dotenv()
    return LangSmithSettings(
        api_key=os.getenv("LANGCHAIN_API_KEY", ""),
        endpoint=os.getenv("LANGCHAIN_ENDPOINT", "https://api.smith.langchain.com"),
        project=os.getenv("LANGCHAIN_PROJECT", "flomo-langchain-observability"),
        tracing_enabled=os.getenv("LANGCHAIN_TRACING_V2", "true").lower() in {"1", "true", "yes"},
        timeout_s=float(os.getenv("LANGCHAIN_TIMEOUT_S", "10")),
    )


def configure_tracing(settings: Optional[LangSmithSettings] = None) -> LangSmithSettings:
    """把配置写回 LANGCHAIN_* 环境变量并校验。

    Args:
        settings: 已加载的配置；为 None 时内部调用 :func:`load_settings`。

    Returns:
        实际生效的 :class:`LangSmithSettings`（便于调用方复用 project/endpoint）。

    Raises:
        本函数自身不抛异常；仅记录一条 INFO 日志（含脱敏密钥）。

    Notes:
        LangChain 的自动追踪（Tracer）在导入时读取这些变量，因此：
        - 进程内必须在 ``import langchain_core`` 之前调用；
        - 跨进程（如 server.py 启动）时提前 export 环境变量即可。

        ``LANGCHAIN_TRACING_V2`` 是"唯一强制覆盖"的键：即使外部已设为 true，
        只要本地没拿到 api_key，也会被压成 false——宁可不上报，也不反复重试报错。
    """
    settings = settings or load_settings()
    # setdefault：不覆盖用户显式 export 的 endpoint/project，只补默认值
    os.environ.setdefault("LANGCHAIN_ENDPOINT", settings.endpoint)
    os.environ.setdefault("LANGCHAIN_PROJECT", settings.project)
    if settings.api_key:
        os.environ.setdefault("LANGCHAIN_API_KEY", settings.api_key)
    # 单点决策：没有 key 或总开关关闭 → 明确关闭上报
    os.environ["LANGCHAIN_TRACING_V2"] = "true" if settings.tracing_enabled and settings.api_key else "false"

    logger.info(
        "LangSmith 配置就绪",
        extra={
            "project": settings.project,
            "endpoint": settings.endpoint,
            "key": settings.masked_key,
            "cloud_tracing": os.environ["LANGCHAIN_TRACING_V2"],
        },
    )
    return settings


def get_client(settings: Optional[LangSmithSettings] = None) -> Any:
    """惰性创建 LangSmith Client；调用方负责处理网络异常。

    延迟导入 ``langsmith``：不配置可观测性的模块无需承担 SDK 导入开销。

    Args:
        settings: 配置；为 None 时内部加载。

    Returns:
        ``langsmith.Client`` 实例。

    Raises:
        RuntimeError: 未配置 ``LANGCHAIN_API_KEY``（无法鉴权，提前失败更清晰）。
        ImportError: 环境未安装 ``langsmith``。
        Exception: 构造 Client 时的代理/参数问题原样抛出。

    Notes:
        本函数**不发网络请求**；真正触网发生在 ``client.*`` 调用（如
        ``create_dataset``），由调用方（实验脚本）捕获并降级本地模式。
    """
    from langsmith import Client

    settings = settings or load_settings()
    if not settings.api_key:
        raise RuntimeError("缺少 LANGCHAIN_API_KEY，无法创建 LangSmith Client")
    return Client(api_key=settings.api_key, api_url=settings.endpoint)


def run_config(
    module: str,
    name: str,
    experiment: Optional[str] = None,
    tags: Optional[list[str]] = None,
    metadata: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """生成统一的 RunnableConfig：新模块接入观测体系只需调用本函数。

    标签规范：``flomo`` → ``<module>`` → ``<name>``（可选 ``experiment:<name>``）。

    Args:
        module: 业务模块名，如 ``langchain-implementation``，用于第二段过滤。
        name: run 名（通常等于链/工具名，如 ``write_note``），同时写入 ``run_name``
            与标签第三段，LangSmith 侧按名字即可定位具体能力。
        experiment: 实验标识；传入时追加 ``experiment:<name>`` 标签，便于把
            同一次 A/B 的所有 run 聚在一起对比。
        tags: 额外标签，追加在规范标签之后，调用方自定义（如 ``["smoke"]``）。
        metadata: 额外元数据，会与 ``{"module": module}`` 合并；同名键以
            调用方传入值为准（后者覆盖前者）。

    Returns:
        可直接作为 ``config=`` 传给 ``invoke`` / ``ainvoke`` 的普通 dict。

    Notes:
        不做去重：若调用方在 ``tags`` 里重复传入规范标签，会得到重复项；
        这是刻意保持"无隐式行为"的取舍。
    """
    merged_tags = [TAG_PREFIX, module, name] + list(tags or [])
    if experiment:
        merged_tags.append(f"experiment:{experiment}")
    return {
        "run_name": name,
        "tags": merged_tags,
        "metadata": {"module": module, **(metadata or {})},
    }


# ============================================================================
# 本地兜底追踪：云端不可达时仍能留下完整观测数据
# ============================================================================
class LocalTraceRecorder:
    """把一次执行的关键指标写成 JSONL（追加写，按天分文件）。

    字段覆盖需求中的全维度最小集：输入、输出、耗时、错误类型与消息、标签。
    token 消耗对当前项目不适用（无 LLM 调用），字段留空并在报告中说明。

    记录结构（每条一行）::

        {"trace_id", "timestamp", "module", "name", "tags", "metadata",
         "inputs", "outputs", "error": {"type", "message"} | None, "latency_ms"}

    设计取舍：
        - 只用标准库（json/uuid/time），保证离线环境零额外依赖；
        - 追加写 + 按天分文件，进程崩溃最多丢最后一行，不会损坏历史数据；
        - 不做脱敏：调用方需自行保证 ``inputs/outputs`` 不含密钥（本仓库链路无密钥）。
    """

    def __init__(self, trace_dir: Path = TRACE_DIR, module: str = "langchain") -> None:
        """初始化记录器。

        Args:
            trace_dir: 落盘目录，不存在时自动创建（含父目录）。
            module: 模块名，写入每条记录的 ``module`` 字段并作为标签第二段。

        Raises:
            OSError: 目录无法创建（无权限/路径被占用）。
        """
        self.trace_dir = trace_dir
        self.module = module
        self.trace_dir.mkdir(parents=True, exist_ok=True)

    def record(
        self,
        name: str,
        inputs: Any,
        output: Any = None,
        error: Optional[BaseException] = None,
        latency_ms: float = 0.0,
        tags: Optional[list[str]] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """写入一条本地 trace，返回该条记录（便于测试断言）。

        Args:
            name: run 名（如 ``B_langchain_chain:write_ok``）。
            inputs: 入参快照，经 :func:`_safe` 转成可 JSON 序列化结构。
            output: 输出快照；失败时通常为 None。
            error: 捕获到的异常；为 None 表示成功。
            latency_ms: 耗时（毫秒），落盘时保留 2 位小数。
            tags: 额外标签；会自动前置 ``flomo/<module>/<name>`` 三段。
            metadata: 任意附加信息（如 variant、错误码）。

        Returns:
            实际写入的那条记录 dict（与 JSONL 中该行内容一致）。

        Raises:
            OSError: 磁盘不可写、路径只读等 I/O 失败。

        Notes:
            错误信息截断到 500 字符：既保留可诊断性，又避免超大异常字符串
            （如上游返回的整页 HTML）把 JSONL 撑爆。
        """
        entry = {
            "trace_id": uuid.uuid4().hex,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "module": self.module,
            "name": name,
            "tags": [TAG_PREFIX, self.module, name] + list(tags or []),
            "metadata": metadata or {},
            "inputs": _safe(inputs),
            "outputs": _safe(output),
            "error": None if error is None else {"type": type(error).__name__, "message": str(error)[:500]},
            "latency_ms": round(latency_ms, 2),
        }
        path = self.trace_dir / f"traces-{time.strftime('%Y%m%d')}.jsonl"
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry

    def instrument(self, fn: Callable[..., Any], name: str, tags: Optional[list[str]] = None) -> Callable[..., Any]:
        """同步函数包装器：记录耗时与异常后原样抛出，不改变业务语义。

        Args:
            fn: 被装饰的同步函数。
            name: 写入 trace 的 run 名。
            tags: 额外标签。

        Returns:
            包装后的函数（``functools.wraps`` 保留原函数的 ``__name__``/``__doc__``）。

        Raises:
            原样透传 ``fn`` 抛出的任何异常（含 ``KeyboardInterrupt``），
            仅额外记录一条带 error 的 trace。

        Notes:
            捕获的是 ``BaseException`` 而非 ``Exception``：中断/取消同样属于
            "观测事实"，记录后立刻重新抛出，不会吞掉控制流异常。
        """
        import functools

        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            started = time.perf_counter()
            try:
                result = fn(*args, **kwargs)
            except BaseException as exc:
                # 失败也要落盘：这是本地兜底的核心价值（异常可回溯）
                self.record(name, {"args": args, "kwargs": kwargs}, error=exc,
                            latency_ms=(time.perf_counter() - started) * 1000, tags=tags)
                raise
            self.record(name, {"args": args, "kwargs": kwargs}, output=result,
                        latency_ms=(time.perf_counter() - started) * 1000, tags=tags)
            return result

        return wrapper

    def instrument_async(
        self, fn: Callable[..., Any], name: str, tags: Optional[list[str]] = None
    ) -> Callable[..., Any]:
        """异步函数包装器（链的 ainvoke / 服务的 async 方法用）。

        Args:
            fn: 被装饰的 async 函数（返回 coroutine）。
            name: 写入 trace 的 run 名。
            tags: 额外标签。

        Returns:
            包装后的 async 函数。

        Raises:
            原样透传 ``await fn(...)`` 的异常，行为与 :meth:`instrument` 一致。

        Notes:
            耗时为 ``perf_counter`` 差值，含事件循环调度时间，因此比同步版本
            更容易受当前 loop 负载影响（口径见 README 指标表）。
        """
        import functools

        @functools.wraps(fn)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            started = time.perf_counter()
            try:
                result = await fn(*args, **kwargs)
            except BaseException as exc:
                self.record(name, {"args": args, "kwargs": kwargs}, error=exc,
                            latency_ms=(time.perf_counter() - started) * 1000, tags=tags)
                raise
            self.record(name, {"args": args, "kwargs": kwargs}, output=result,
                        latency_ms=(time.perf_counter() - started) * 1000, tags=tags)
            return result

        return wrapper


def _safe(value: Any) -> Any:
    """把任意对象转成可 JSON 序列化的形式（Pydantic / 异常 / 普通对象降级为 repr）。

    Args:
        value: 任意 Python 对象。

    Returns:
        仅由 dict/list/str/int/float/bool/None 组成的结构。

    Raises:
        不主动抛错；``model_dump()`` 失败时降级为 ``repr``。

    Notes:
        1. ``set`` 会被转成 list，元素顺序不保证，仅用于观测不做语义比较；
        2. 无循环引用检测：自引用结构会触发 ``RecursionError``，
           本仓库调用方传入的都是请求/响应模型，不存在环；
        3. ``repr`` 统一截断 500 字符，防止日志膨胀。
    """
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, dict):
        # 键强制转字符串：JSON 只接受字符串键
        return {str(k): _safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_safe(item) for item in value]
    if hasattr(value, "model_dump"):
        try:
            return value.model_dump()
        except Exception:  # noqa: BLE001 - 序列化失败时降级
            return repr(value)[:500]
    return repr(value)[:500]


def iter_local_traces(trace_dir: Path = TRACE_DIR) -> Iterator[dict[str, Any]]:
    """按时间顺序读取本地 trace，供报告生成使用。

    Args:
        trace_dir: trace 目录，默认模块内 ``traces/``。

    Returns:
        记录 dict 的惰性迭代器；目录不存在或为空时产出 0 条（不报错）。

    Raises:
        json.JSONDecodeError: 文件某行被外部写坏（如进程在写一半时被杀）。

    Notes:
        文件名 ``traces-YYYYMMDD.jsonl`` 字典序即时间序，因此按文件名排序后
        再逐行读取即可得到全局时间顺序；空行被跳过。
    """
    for path in sorted(trace_dir.glob("traces-*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                yield json.loads(line)


def cloud_available(settings: Optional[LangSmithSettings] = None, timeout_s: float = 5.0) -> bool:
    """探测 LangSmith 云端是否可达（DNS + TCP 连接），用于决定实验执行路径。

    Args:
        settings: 配置；为 None 时内部加载（取其中的 endpoint 域名）。
        timeout_s: TCP 建连超时（秒）；探活场景建议 ≤5s，避免拖慢启动。

    Returns:
        True 表示 TCP 443 建连成功；False 表示 DNS 解析失败/拒绝/超时。

    Raises:
        不抛异常（``OSError`` 已被吞掉），保证 ``--mode auto`` 永远有决策结果。

    Notes:
        - 只验证网络可达，**不验证密钥有效性**：密钥错误时仍可能返回 True，
          随后由实际 API 调用失败并触发降级；
        - 端口硬编码 443，与官方 endpoint 一致；私有化部署在非 443 端口时
          会被误判为不可达，此时应改用 ``--mode local/cloud`` 显式指定。
    """
    import socket

    settings = settings or load_settings()
    # 从 URL 中剥离 scheme 与路径，得到纯主机名（如 api.smith.langchain.com）
    host = settings.endpoint.split("//", 1)[-1].split("/")[0].split(":")[0]
    try:
        with socket.create_connection((host, 443), timeout=timeout_s):
            return True
    except OSError:
        return False
