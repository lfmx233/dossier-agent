"""Minimal OpenAI-compatible client for DeepSeek.

No key means no calls: callers get a clear "not configured" answer and
degrade to lexical retrieval. The client deliberately does not retry;
budgets, retries and caching belong to the agent loop in W2.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Sequence

import httpx

DEFAULT_BASE_URL = "https://api.deepseek.com/v1"
DEFAULT_MODEL = "deepseek-chat"


class LLMError(RuntimeError):
    """A transport or protocol error from the model endpoint."""


@dataclass(frozen=True)
class LLMConfig:
    api_key: str | None
    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    timeout_s: float = 60.0

    @classmethod
    def from_env(cls) -> "LLMConfig":
        return cls(
            api_key=os.getenv("DEEPSEEK_API_KEY") or None,
            base_url=os.getenv("DEEPSEEK_BASE_URL") or DEFAULT_BASE_URL,
            model=os.getenv("DOSSIER_LLM_MODEL") or DEFAULT_MODEL,
            timeout_s=float(os.getenv("DOSSIER_LLM_TIMEOUT_S") or 60),
        )

    @property
    def configured(self) -> bool:
        return bool(self.api_key)


@dataclass
class LLMResponse:
    text: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0
    raw: dict[str, Any] = field(default_factory=dict, repr=False)
    cached: bool = False
    finish_reason: str = ""

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class LLMClient:
    def __init__(
        self,
        config: LLMConfig | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.config = config or LLMConfig.from_env()
        self._http = http_client or httpx.Client(timeout=self.config.timeout_s)

    @property
    def available(self) -> bool:
        return self.config.configured

    def close(self) -> None:
        """Abort an in-flight request and release the connection pool.

        Closing httpx.Client from another thread makes a blocked read fail
        immediately; the runner uses this for cancellation.
        """
        self._http.close()

    def chat(
        self,
        messages: Sequence[dict[str, str]],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
        json_mode: bool = False,
    ) -> LLMResponse:
        if not self.available:
            raise LLMError("DEEPSEEK_API_KEY is not set")
        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": list(messages),
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        started = time.monotonic()
        try:
            response = self._http.post(
                self.config.base_url.rstrip("/") + "/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.config.api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
        except httpx.HTTPError as exc:
            raise LLMError(f"request failed: {exc}") from exc
        if response.status_code >= 400:
            body = response.text[:300].replace("\n", " ")
            raise LLMError(f"DeepSeek HTTP {response.status_code}: {body}")
        try:
            data = response.json()
            content = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"malformed response: {response.text[:300]}") from exc
        usage = data.get("usage") or {}
        choice = data["choices"][0]
        finish_reason = str(choice.get("finish_reason") or "")
        return LLMResponse(
            text=content,
            model=data.get("model") or self.config.model,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            latency_ms=int((time.monotonic() - started) * 1000),
            raw=data,
            finish_reason=finish_reason,
        )

    def chat_json(
        self,
        messages: Sequence[dict[str, str]],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> tuple[Any, LLMResponse]:
        response = self.chat(
            messages, temperature=temperature, max_tokens=max_tokens, json_mode=True
        )
        # extract_json can salvage a complete inner object from a truncated
        # outer object. That is useful for prose, but here it would turn a
        # cut-off answer into a plausible-looking empty result. Refuse it.
        if response.finish_reason == "length":
            raise LLMError("模型输出达到 max_tokens 被截断")
        return extract_json(response.text), response


def extract_json(text: str) -> Any:
    """Parse the first JSON object/array in a model reply.

    DeepSeek usually honours json_object, but fences and a short preface
    still show up in practice. Raise ValueError when nothing parses.
    """
    candidate = text.strip()
    if candidate.startswith("```"):
        lines = candidate.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        candidate = "\n".join(lines).strip()
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    for index, char in enumerate(candidate):
        if char not in "{[":
            continue
        try:
            value, _ = decoder.raw_decode(candidate[index:])
        except json.JSONDecodeError:
            continue
        return value
    raise ValueError("no JSON value found in model reply")
