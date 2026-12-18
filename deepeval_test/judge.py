"""DeepEval 判分模型适配层：把 DeepEval 的判分请求接到 DeepSeek（或离线占位）。

在评测链路中的位置
------------------
本模块只被 ``evaluate_cases.build_metrics``（作为 ``model=`` 参数）和
``run_deepeval.main``（构造 / 预检 / 统计调用次数）使用，是链路中的「判分执行者」：

    cases → runner → evaluate_cases ──(model=judge)──> judge → DeepSeek HTTP
                                     └→ report 记录 judge.get_model_name() 与 calls

设计边界
--------
DeepEval 默认用 OpenAI 做 Judge，本项目只有 DeepSeek（OpenAI 兼容协议），
因此实现 ``DeepEvalBaseLLM`` 子类，把 generate / a_generate 映射到 DeepSeek，
从而不要求环境里存在 ``OPENAI_API_KEY``。

两个实现：
- ``DeepSeekJudge``：真实模型判分，temperature=0，带有限重试；
- ``OfflineJudge``：不联网占位，只允许确定性指标使用；一旦被指标调用立即抛
  ``JudgeUnavailableError``，从机制上保证「离线跑分」不会被误当成模型质量结论。

为什么 offline 不联网
---------------------
offline 模式的目标是「验证测试链路本身可跑、可复现」，不是评价模型。
若离线态返回假分数（例如固定 1.0），报告里会出现一个看起来很高的通过率，
读者很难区分它是模型能力还是占位值，因此这里选择「调用即报错」。
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Any

from deepeval.models import DeepEvalBaseLLM
from openai import AsyncOpenAI, OpenAI
from pydantic import BaseModel

# DeepEval 默认会上报匿名使用数据；评测机多为离线/内网环境，这里默认关闭遥测。
# 用 setdefault 是为了不覆盖 CI 或用户显式传入的取值。
os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "YES")


class JudgeUnavailableError(RuntimeError):
    """Judge 不可用（未配置 Key / 离线模式调用 LLM 指标 / 额度或鉴权失败）。

    语义上属于**环境问题**而不是模型质量问题：CLI 捕获后以退出码 2 结束，
    且不会写出任何分数，避免"环境坏了"被记成"模型不行"。
    """


def _strip_fence(text: str) -> str:
    """去掉模型偶尔包裹的 ```json 代码块，避免 JSON 解析直接失败。

    只处理后缀形态（首行 ``` 开头、末尾 ``` 结尾）；没有围栏时原样返回 strip 结果。
    解析失败仍会抛 pydantic 的 ValidationError，交给上层重试逻辑处理。

    :param text: 模型返回的原始文本
    :return: 去掉围栏与首尾空白后的文本
    """
    cleaned = text.strip()
    if cleaned.startswith("```"):
        # 丢掉围栏首行（可能是 ``` 或 ```json），保留正文
        cleaned = cleaned.split("\n", 1)[-1]
        if cleaned.rstrip().endswith("```"):
            cleaned = cleaned.rstrip()[: -len("```")]
    return cleaned.strip()


class DeepSeekJudge(DeepEvalBaseLLM):
    """把 DeepEval 的判分请求转发给 DeepSeek。

    关键设计：
    1. 指标模板会把「评分标准 + 用例」拼成一段 prompt，并要求返回 JSON；
       DeepEval 通过 ``schema`` 传入 pydantic 模型，因此这里统一用
       ``response_format=json_object`` + ``model_validate_json`` 完成结构化解析。
    2. temperature 固定为 0，尽量降低同一用例跨轮次的分数漂移；
       但大模型仍非确定性，报告必须保留多轮结果而不是只报一次。
    3. 不依赖 DeepEval 内置的 OpenAI 客户端，避免额外要求 OPENAI_API_KEY。

    :param model: 模型名；缺省读 ``DEEPSEEK_MODEL``，再缺省为 ``deepseek-chat``
    :param api_key: API Key；缺省读 ``DEEPSEEK_API_KEY``；为空或等于占位符 ``sk-xxx`` 时
        构造即抛 ``JudgeUnavailableError``
    :param base_url: 兼容端点；缺省读 ``DEEPSEEK_BASE_URL``，再缺省为官方地址
    :param temperature: 采样温度，默认 0.0，用于压制跨轮次分数漂移
    :param timeout: 单次 HTTP 请求超时（秒），默认 60
    :param max_attempts: 单次 generate 的最大尝试次数（含首次），默认 2
    :param client: 可注入的同步客户端（单测用假客户端替换，避免真实出网）
    :param async_client: 可注入的异步客户端，语义同上
    :raises JudgeUnavailableError: 未配置有效 API Key 时
    """

    def __init__(
        self,
        model: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        temperature: float = 0.0,
        timeout: float = 60.0,
        max_attempts: int = 2,
        client: Any | None = None,
        async_client: Any | None = None,
    ):
        self._name = model or os.getenv("DEEPSEEK_MODEL", "deepseek-chat")
        key = api_key or os.getenv("DEEPSEEK_API_KEY", "")
        # 「无 Key」与「Key 仍是模板占位符」都算环境未就绪：提前失败比逐用例失败更省时间
        if not key or key == "sk-xxx":
            raise JudgeUnavailableError("DEEPSEEK_API_KEY 未配置，无法启用 DeepEval 真实判分")
        self._temperature = temperature
        self._max_attempts = max_attempts
        # max_retries=0：把重试统一收在本类的 generate/a_generate 里，
        # 否则 SDK 内部重试与业务重试叠加，实际调用次数不可预期
        self._sync = client or OpenAI(
            api_key=key,
            base_url=base_url or os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
            timeout=timeout,
            max_retries=0,
        )
        self._async = async_client or AsyncOpenAI(
            api_key=key,
            base_url=base_url or os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
            timeout=timeout,
            max_retries=0,
        )
        # 累计判分调用次数（含重试），用于报告尾部打印成本量级；不做持久化
        self.calls = 0
        super().__init__(model=self._name)

    # ---- DeepEval 约定接口 ----
    def load_model(self):
        """返回底层同步客户端，供 DeepEval 在需要时直接调用。

        :return: 同步 OpenAI 兼容客户端（本类是 DeepEvalBaseLLM 的子类，必须实现该方法）
        """
        return self._sync

    def preflight(self) -> None:
        """开跑前探测额度与鉴权，避免把环境问题算成"模型质量失败"。

        只发 1 token 的请求，成本可忽略；
        若 402/401 直接转成环境异常，CLI 以退出码 2 结束，报告不会写入任何分数。

        :raises JudgeUnavailableError: 命中额度/鉴权类错误（402、insufficient、
            401、authentication、invalid_api_key）
        :raises Exception: 其他网络/服务端错误原样抛出，不臆断为额度问题
        """
        try:
            self._sync.chat.completions.create(
                model=self._name,
                messages=[{"role": "user", "content": "ping"}],
                max_tokens=1,
                temperature=0,
            )
        except Exception as exc:  # noqa: BLE001
            # 按错误文本做保守分类：只有确定性属于额度/鉴权的才归为环境不可用。
            # 其余（超时、5xx、DNS）向上抛出，交由调用方决定，避免把偶发抖动误判成缺 Key。
            text = str(exc).lower()
            if any(token in text for token in ("402", "insufficient", "401", "authentication", "invalid_api_key")):
                raise JudgeUnavailableError(f"Judge 不可用（额度或鉴权）：{exc}") from exc
            raise

    def get_model_name(self) -> str:
        """返回写进报告的 Judge 标识，格式为 ``deepseek/<模型名>``。

        :return: 带厂商前缀的模型名，保证报告里能区分本地 stub 与真实模型
        """
        return f"deepseek/{self._name}"

    def _payload(self, prompt: str, schema: type[BaseModel] | None) -> dict[str, Any]:
        """组装 OpenAI 兼容请求体。

        :param prompt: 指标模板拼出的完整提示词（可能很长，不截断）
        :param schema: 需要结构化结果时的 pydantic 模型；None 表示要纯文本
        :return: 可直接展开传给 ``chat.completions.create`` 的请求参数字典
        """
        payload: dict[str, Any] = {
            "model": self._name,
            "messages": [{"role": "user", "content": str(prompt)}],
            "temperature": self._temperature,
        }
        if schema is not None:
            # 仅在需要结构化结果时开 JSON 模式：
            # 普通文本请求强制 JSON 会改变模型输出风格，影响判分措辞。
            payload["response_format"] = {"type": "json_object"}
        return payload

    @staticmethod
    def _parse(content: str, schema: type[BaseModel] | None):
        """把模型文本解析成 schema 实例或原样文本。

        :param content: 模型返回的 message.content（可能为空串，由上层按空文本处理）
        :param schema: 目标 pydantic 模型；None 时直接返回文本
        :return: schema 实例（schema 非 None）或原始文本
        :raises pydantic.ValidationError: 文本不是合法 JSON 或字段缺失/类型不符，
            该异常会被 generate 的重试分支捕获
        """
        if schema is None:
            return content
        return schema.model_validate_json(_strip_fence(content))

    def generate(self, prompt: str, schema: type[BaseModel] | None = None):
        """同步判分调用，带有限重试。

        重试策略：共 ``max_attempts`` 次（默认 2，即最多重试 1 次），
        第 n 次失败后等待 ``min(2**n, 5)`` 秒（2s、4s，封顶 5s）。

        :param prompt: 判分提示词
        :param schema: 期望的结构化结果模型；None 时返回纯文本
        :return: schema 实例或文本
        :raises RuntimeError: 所有尝试都失败时抛出，原始异常挂在 ``__cause__`` 上，
            便于在报告/日志里看到真实原因
        """
        last_error: Exception | None = None
        for attempt in range(1, self._max_attempts + 1):
            try:
                self.calls += 1
                response = self._sync.chat.completions.create(**self._payload(prompt, schema))
                content = response.choices[0].message.content or ""
                return self._parse(content, schema)
            except Exception as exc:  # noqa: BLE001 - 统一重试后抛出可读错误
                last_error = exc
                # 最后一次失败不再 sleep：省掉无意义的等待，直接抛给调用方
                if attempt < self._max_attempts:
                    time.sleep(min(2 ** attempt, 5))
        raise RuntimeError(f"DeepSeek Judge 调用失败: {last_error}") from last_error

    async def a_generate(self, prompt: str, schema: type[BaseModel] | None = None):
        """异步判分调用，语义与 ``generate`` 完全一致（重试次数、退避上限、异常包装）。

        评测主流程以 ``run_async=False`` 串行执行，因此本方法在当前配置下不会被用到；
        保留它是 DeepEvalBaseLLM 的接口约定，避免指标内部走异步路径时报未实现。

        :param prompt: 判分提示词
        :param schema: 期望的结构化结果模型；None 时返回纯文本
        :return: schema 实例或文本
        :raises RuntimeError: 所有尝试都失败时抛出
        """
        last_error: Exception | None = None
        for attempt in range(1, self._max_attempts + 1):
            try:
                self.calls += 1
                response = await self._async.chat.completions.create(**self._payload(prompt, schema))
                content = response.choices[0].message.content or ""
                return self._parse(content, schema)
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                if attempt < self._max_attempts:
                    await asyncio.sleep(min(2 ** attempt, 5))
        raise RuntimeError(f"DeepSeek Judge 调用失败: {last_error}") from last_error


class OfflineJudge(DeepEvalBaseLLM):
    """离线占位 Judge：确定性指标不需要调用它，LLM 指标调用即失败。

    为什么不让它返回假分数：离线跑分一旦产出数字，很容易被误读成模型质量。
    这里选择"调用即报错"，从机制上保证 offline 报告只能包含确定性指标。

    注意 ``get_model_name`` 返回 ``offline/stub``，会原样写进报告 meta，
    读者据此可以确认本次没有真实模型参与判分。
    """

    def __init__(self):
        super().__init__(model="offline")

    def load_model(self):
        """离线模式没有底层客户端，返回自身以满足基类约定。

        :return: 当前 OfflineJudge 实例
        """
        return self

    def get_model_name(self) -> str:
        """返回写进报告的 Judge 标识。

        :return: 固定字符串 ``offline/stub``
        """
        return "offline/stub"

    def generate(self, prompt: str, schema: type[BaseModel] | None = None):
        """任何同步判分请求都直接拒绝。

        :raises JudgeUnavailableError: 恒定抛出；offline 模式不应触发 LLM 指标
        """
        raise JudgeUnavailableError("offline 模式未启用 LLM 判分指标")

    async def a_generate(self, prompt: str, schema: type[BaseModel] | None = None):
        """任何异步判分请求都直接拒绝。

        :raises JudgeUnavailableError: 恒定抛出；offline 模式不应触发 LLM 指标
        """
        raise JudgeUnavailableError("offline 模式未启用 LLM 判分指标")


def build_judge(mode: str):
    """按模式构造 Judge，返回 (judge, 实际模式)。

    当前 CLI 自行按 mode 构造 Judge（需要单独处理 preflight 与异常），
    本函数作为可复用的轻量封装保留，语义与 CLI 一致。

    :param mode: ``offline`` 或任意其他值（视为 ``real``）
    :return: ``(OfflineJudge(), "offline")`` 或 ``(DeepSeekJudge(), "real")``
    :raises JudgeUnavailableError: mode 非 offline 且未配置有效 API Key
    """
    if mode == "offline":
        return OfflineJudge(), "offline"
    return DeepSeekJudge(), "real"


def json_dumps(value: Any) -> str:
    """统一的中文友好 JSON 序列化（不转义非 ASCII、缩进 2、未知对象退化为 str）。

    :param value: 任意可序列化对象
    :return: 便于人工阅读的 JSON 字符串
    """
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)
