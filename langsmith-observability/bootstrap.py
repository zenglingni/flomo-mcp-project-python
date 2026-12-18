"""LangSmith 可观测性基础接入层：环境变量、客户端、标签规范、本地兜底追踪。

设计目标
--------
1. **零重复配置**：新模块只需 ``from bootstrap import run_config``，
   拿到带统一 tags/metadata 的 ``RunnableConfig``，追踪自动生效（LangChain 原生）。
2. **云端不可用不阻塞开发**：云端 API 不可达时，``LocalTraceRecorder`` 把
   input/output/耗时/错误写入 JSONL，保证观测链路在离线环境同样可用。
3. **密钥不外泄**：只从环境变量或 ``.env`` 读取，日志里始终脱敏。

环境变量（写入 ``langsmith-observability/.env``，该文件已被 .gitignore 覆盖）
--------------------------------------------------------------------------
    LANGCHAIN_TRACING_V2=true
    LANGCHAIN_ENDPOINT=https://api.smith.langchain.com
    LANGCHAIN_API_KEY=lsv2_pt_xxx
    LANGCHAIN_PROJECT=flomo-langchain-observability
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

MODULE_DIR = Path(__file__).resolve().parent
REPO_ROOT = MODULE_DIR.parent
TRACE_DIR = MODULE_DIR / "traces"

# 统一标签前缀：在 LangSmith 里按 flomo / module / experiment 三段过滤
TAG_PREFIX = "flomo"


class LangSmithSettings(BaseModel):
    """接入配置。缺 key 时自动降级为仅本地追踪。"""

    api_key: str = ""
    endpoint: str = Field("https://api.smith.langchain.com")
    project: str = Field("flomo-langchain-observability")
    tracing_enabled: bool = True
    timeout_s: float = Field(10.0, gt=0)

    @property
    def masked_key(self) -> str:
        """脱敏后的 key，用于日志与报告。"""
        if not self.api_key:
            return "<empty>"
        return f"{self.api_key[:8]}...{self.api_key[-4:]}"


def _load_dotenv() -> None:
    """极简 .env 加载：仓库根 .env 与模块 .env，后者优先。

    不引入 python-dotenv 依赖，避免为新模块扩大依赖面。
    """
    for path in (REPO_ROOT / ".env", MODULE_DIR / ".env"):
        if not path.exists():
            continue
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key, value = key.strip(), value.strip().strip('"').strip("'")
            # 不覆盖已有环境变量：显式 export 优先于文件
            if key and key not in os.environ:
                os.environ[key] = value


def load_settings() -> LangSmithSettings:
    """读取配置（.env → 环境变量），供 bootstrap 与实验脚本共用。"""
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

    LangChain 的自动追踪（Tracer）在导入时读取这些变量，因此：
    - 进程内必须在 ``import langchain_core`` 之前调用；
    - 跨进程（如 server.py 启动）时提前 export 环境变量即可。
    """
    settings = settings or load_settings()
    os.environ.setdefault("LANGCHAIN_ENDPOINT", settings.endpoint)
    os.environ.setdefault("LANGCHAIN_PROJECT", settings.project)
    if settings.api_key:
        os.environ.setdefault("LANGCHAIN_API_KEY", settings.api_key)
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
    """惰性创建 LangSmith Client；调用方负责处理网络异常。"""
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
    """

    def __init__(self, trace_dir: Path = TRACE_DIR, module: str = "langchain") -> None:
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
        """写入一条本地 trace，返回该条记录（便于测试断言）。"""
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
        """同步函数包装器：记录耗时与异常后原样抛出，不改变业务语义。"""
        import functools

        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            started = time.perf_counter()
            try:
                result = fn(*args, **kwargs)
            except BaseException as exc:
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
        """异步函数包装器（链的 ainvoke / 服务的 async 方法用）。"""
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
    """把任意对象转成可 JSON 序列化的形式（Pydantic / 异常 / 普通对象降级为 repr）。"""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, dict):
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
    """按时间顺序读取本地 trace，供报告生成使用。"""
    for path in sorted(trace_dir.glob("traces-*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                yield json.loads(line)


def cloud_available(settings: Optional[LangSmithSettings] = None, timeout_s: float = 5.0) -> bool:
    """探测 LangSmith 云端是否可达（DNS + TCP 连接），用于决定实验执行路径。"""
    import socket

    settings = settings or load_settings()
    host = settings.endpoint.split("//", 1)[-1].split("/")[0].split(":")[0]
    try:
        with socket.create_connection((host, 443), timeout=timeout_s):
            return True
    except OSError:
        return False
