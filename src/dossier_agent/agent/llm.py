"""LLM wrapper that enforces the per-run budget and request cache.

The raw client is intentionally dumb. This wrapper adds the two things
the state machine needs: a hard stop before an over-budget call, and a
request-hash cache so a resumed run does not pay for the same completion
twice.
"""

from __future__ import annotations

import hashlib
from typing import Any, Callable, Sequence

from ..llm.client import LLMError, LLMResponse, extract_json
from .state import RunContext, canonical, cost_usd


def request_hash(
    model: str,
    messages: Sequence[dict[str, str]],
    *,
    temperature: float,
    max_tokens: int,
    json_mode: bool,
) -> str:
    payload = {
        "model": model,
        "messages": list(messages),
        "temperature": temperature,
        "max_tokens": max_tokens,
        "json_mode": json_mode,
    }
    return hashlib.sha256(canonical(payload).encode("utf-8")).hexdigest()


class BudgetedLLM:
    def __init__(
        self,
        ctx: RunContext,
        client: Any,
        *,
        model: str | None = None,
        on_call: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.ctx = ctx
        self.client = client
        self.model = model or getattr(getattr(client, "config", None), "model", None) or "unknown"
        self.on_call = on_call

    @property
    def available(self) -> bool:
        return bool(getattr(self.client, "available", False))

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
        messages = list(messages)
        digest = request_hash(
            self.model,
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=json_mode,
        )
        cached = self.ctx.cached_llm(digest)
        if cached is not None:
            body = cached["response"]
            return LLMResponse(
                text=str(body.get("text") or ""),
                model=str(body.get("model") or cached["model"]),
                prompt_tokens=int(cached["prompt_tokens"] or 0),
                completion_tokens=int(cached["completion_tokens"] or 0),
                latency_ms=int(cached["latency_ms"] or 0),
                cached=True,
                finish_reason=str(body.get("finish_reason") or ""),
            )
        prompt_est = sum(len(str(item.get("content") or "")) for item in messages) // 4 + 32
        self.ctx.budget.check_call(prompt_est)
        response = self.client.chat(
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=json_mode,
        )
        cost = cost_usd(response.prompt_tokens, response.completion_tokens)
        self.ctx.record_llm(
            request_hash=digest,
            model=response.model or self.model,
            response={
                "text": response.text,
                "model": response.model,
                "prompt_tokens": response.prompt_tokens,
                "completion_tokens": response.completion_tokens,
                "latency_ms": response.latency_ms,
                "finish_reason": response.finish_reason,
            },
            prompt_tokens=response.prompt_tokens,
            completion_tokens=response.completion_tokens,
            cost_usd=cost,
            latency_ms=response.latency_ms,
        )
        if self.on_call is not None:
            try:
                self.on_call(
                    {
                        "step": self.ctx.current_step,
                        "model": response.model or self.model,
                        "tokens_in": response.prompt_tokens,
                        "tokens_out": response.completion_tokens,
                        "cost_usd": cost,
                        "latency_ms": response.latency_ms,
                        "cached": False,
                    }
                )
            except Exception:
                # Observability must never break the agent loop.
                pass
        return response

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
        if response.finish_reason == "length":
            raise LLMError("模型输出达到 max_tokens 被截断")
        try:
            return extract_json(response.text), response
        except ValueError as exc:
            raise LLMError(f"model did not return JSON: {str(exc)[:200]}") from exc
