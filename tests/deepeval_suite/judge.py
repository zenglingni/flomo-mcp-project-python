"""DeepEval 判分模型适配。

DeepEval 默认使用 OpenAI 做 Judge，本项目只有 DeepSeek（OpenAI 兼容协议），
因此实现 DeepEvalBaseLLM 子类，把 generate / a_generate 映射到 DeepSeek。

两个实现：
- DeepSeekJudge：真实模型判分，temperature=0，带重试；
- OfflineJudge：不联网占位，只允许确定性指标使用（一旦被调用立即报错，
  防止"离线跑分"被误当成模型质量结论）。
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

os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "YES")


class JudgeUnavailableError(RuntimeError):
    """Judge 不可用（未配置 Key / 离线模式调用 LLM 指标）。"""


def _strip_fence(text: str) -> str:
    """去掉模型偶尔包裹的 ```json 代码块，避免 JSON 解析直接失败。"""
    cleaned = text.strip()
    if cleaned.startswith("```"):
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
        if not key or key == "sk-xxx":
            raise JudgeUnavailableError("DEEPSEEK_API_KEY 未配置，无法启用 DeepEval 真实判分")
        self._temperature = temperature
        self._max_attempts = max_attempts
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
        self.calls = 0
        super().__init__(model=self._name)

    # ---- DeepEval 约定接口 ----
    def load_model(self):
        return self._sync

    def preflight(self) -> None:
        """开跑前探测额度与鉴权，避免把环境问题算成"模型质量失败"。

        只发 1 token 的请求，成本可忽略；
        若 402/401 直接转成环境异常，CLI 以退出码 2 结束，报告不会写入任何分数。
        """
        try:
            self._sync.chat.completions.create(
                model=self._name,
                messages=[{"role": "user", "content": "ping"}],
                max_tokens=1,
                temperature=0,
            )
        except Exception as exc:  # noqa: BLE001
            text = str(exc).lower()
            if any(token in text for token in ("402", "insufficient", "401", "authentication", "invalid_api_key")):
                raise JudgeUnavailableError(f"Judge 不可用（额度或鉴权）：{exc}") from exc
            raise

    def get_model_name(self) -> str:
        return f"deepseek/{self._name}"

    def _payload(self, prompt: str, schema: type[BaseModel] | None) -> dict[str, Any]:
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
        if schema is None:
            return content
        return schema.model_validate_json(_strip_fence(content))

    def generate(self, prompt: str, schema: type[BaseModel] | None = None):
        last_error: Exception | None = None
        for attempt in range(1, self._max_attempts + 1):
            try:
                self.calls += 1
                response = self._sync.chat.completions.create(**self._payload(prompt, schema))
                content = response.choices[0].message.content or ""
                return self._parse(content, schema)
            except Exception as exc:  # noqa: BLE001 - 统一重试后抛出可读错误
                last_error = exc
                if attempt < self._max_attempts:
                    time.sleep(min(2 ** attempt, 5))
        raise RuntimeError(f"DeepSeek Judge 调用失败: {last_error}") from last_error

    async def a_generate(self, prompt: str, schema: type[BaseModel] | None = None):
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
    """

    def __init__(self):
        super().__init__(model="offline")

    def load_model(self):
        return self

    def get_model_name(self) -> str:
        return "offline/stub"

    def generate(self, prompt: str, schema: type[BaseModel] | None = None):
        raise JudgeUnavailableError("offline 模式未启用 LLM 判分指标")

    async def a_generate(self, prompt: str, schema: type[BaseModel] | None = None):
        raise JudgeUnavailableError("offline 模式未启用 LLM 判分指标")


def build_judge(mode: str):
    """按模式构造 Judge，返回 (judge, 实际模式)。"""
    if mode == "offline":
        return OfflineJudge(), "offline"
    return DeepSeekJudge(), "real"


def json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)
