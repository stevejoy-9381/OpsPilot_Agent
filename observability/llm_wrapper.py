"""Traced LLMClient adapter wrapper recording LLMCallRecord and llm.call spans."""

from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from typing import TypeVar
from uuid import UUID

from pydantic import BaseModel

from agent.llm.interface import (
    LLMClient,
    Message,
    StructuredResult,
    ToolCallResult,
    ToolSpec,
)
from observability.tracer import LLMCallRecord, Tracer, get_tracer

T = TypeVar("T", bound=BaseModel)


def _hash_messages(messages: list[Message]) -> tuple[str, str]:
    joined = "\n".join(f"[{m.role}] {m.content}" for m in messages)
    digest = hashlib.sha256(joined.encode("utf-8")).hexdigest()
    return digest, joined


class TracedLLMClient(LLMClient):
    """Wraps any LLMClient to emit llm.call spans and LLMCallRecord rows."""

    def __init__(
        self,
        inner: LLMClient,
        *,
        tracer: Tracer | None = None,
        run_id: str | UUID | None = None,
        tenant_id: str | UUID | None = None,
        node: str = "plan_step",
        step_index: int = 0,
        purpose: str = "investigate",
        provider: str = "google_genai",
        prompt_version: str = "v1",
        temperature: float = 0.0,
    ) -> None:
        self._inner = inner
        self._tracer = tracer
        self._run_id = run_id
        self._tenant_id = tenant_id
        self._node = node
        self._step_index = step_index
        self._purpose = purpose
        self._provider = provider
        self._prompt_version = prompt_version
        self._temperature = temperature

    def _active_tracer(self) -> Tracer:
        return self._tracer if self._tracer is not None else get_tracer()

    def generate_structured(
        self,
        messages: list[Message],
        response_schema: type[T],
        *,
        max_output_tokens: int = 2048,
        timeout_s: float = 30.0,
    ) -> StructuredResult[T]:
        tracer = self._active_tracer()
        prompt_hash, prompt_joined = _hash_messages(messages)
        started_at = datetime.now(timezone.utc)
        t0 = time.perf_counter()

        with tracer.start_span(
            "llm.call",
            kind="llm",
            run_id=self._run_id,
            tenant_id=self._tenant_id,
            attributes={
                "node": self._node,
                "step_index": self._step_index,
                "prompt_version": self._prompt_version,
                "prompt_hash": prompt_hash,
            },
        ) as span:
            result = self._inner.generate_structured(
                messages,
                response_schema,
                max_output_tokens=max_output_tokens,
                timeout_s=timeout_s,
            )
            ended_at = datetime.now(timezone.utc)
            latency_ms = result.latency_ms or round((time.perf_counter() - t0) * 1000.0, 3)
            attempts = getattr(result, "attempts", 1)

            span.set_attributes(
                {
                    "model": result.model or getattr(self._inner, "model_name", "unknown"),
                    "tokens_in": result.token_usage.input_tokens,
                    "tokens_out": result.token_usage.output_tokens,
                    "tokens_thinking": getattr(result.token_usage, "thinking_tokens", 0),
                    "tokens_cached": getattr(result.token_usage, "cached_tokens", 0),
                    "latency_ms": latency_ms,
                    "attempt": attempts,
                }
            )
            if result.error is not None:
                span.set_error(result.error.error_type)

            if self._run_id is not None and self._tenant_id is not None:
                tracer.record_llm_call(
                    LLMCallRecord(
                        run_id=self._run_id,
                        tenant_id=self._tenant_id,
                        node=self._node,
                        step_index=self._step_index,
                        purpose=self._purpose,
                        provider=self._provider,
                        model=result.model or getattr(self._inner, "model_name", "unknown"),
                        model_version=getattr(result, "model_version", None),
                        settings={
                            "temperature": self._temperature,
                            "max_output_tokens": max_output_tokens,
                            "timeout_s": timeout_s,
                        },
                        prompt_version=self._prompt_version,
                        prompt_hash=prompt_hash,
                        input_tokens=result.token_usage.input_tokens,
                        output_tokens=result.token_usage.output_tokens,
                        thinking_tokens=result.token_usage.thinking_tokens,
                        cached_tokens=result.token_usage.cached_tokens,
                        usage_incomplete=result.token_usage.usage_incomplete,
                        latency_ms=latency_ms,
                        attempt=attempts,
                        finish_reason=getattr(result, "finish_reason", None),
                        error_type=result.error.error_type if result.error else None,
                        error_detail=result.error.message if result.error else None,
                        request_id=result.provider_request_id,
                        started_at=started_at,
                        ended_at=ended_at,
                        prompt_redacted=prompt_joined,
                        response_redacted=result.raw_text,
                    )
                )
            return result

    def generate_with_tools(
        self,
        messages: list[Message],
        tools: list[ToolSpec],
        *,
        max_output_tokens: int = 2048,
        timeout_s: float = 30.0,
    ) -> ToolCallResult:
        tracer = self._active_tracer()
        prompt_hash, prompt_joined = _hash_messages(messages)
        started_at = datetime.now(timezone.utc)
        t0 = time.perf_counter()

        with tracer.start_span(
            "llm.call",
            kind="llm",
            run_id=self._run_id,
            tenant_id=self._tenant_id,
            attributes={
                "node": self._node,
                "step_index": self._step_index,
                "prompt_version": self._prompt_version,
                "prompt_hash": prompt_hash,
            },
        ) as span:
            result = self._inner.generate_with_tools(
                messages,
                tools,
                max_output_tokens=max_output_tokens,
                timeout_s=timeout_s,
            )
            ended_at = datetime.now(timezone.utc)
            latency_ms = result.latency_ms or round((time.perf_counter() - t0) * 1000.0, 3)
            attempts = getattr(result, "attempts", 1)

            span.set_attributes(
                {
                    "model": result.model or getattr(self._inner, "model_name", "unknown"),
                    "tokens_in": result.token_usage.input_tokens,
                    "tokens_out": result.token_usage.output_tokens,
                    "tokens_thinking": getattr(result.token_usage, "thinking_tokens", 0),
                    "tokens_cached": getattr(result.token_usage, "cached_tokens", 0),
                    "latency_ms": latency_ms,
                    "attempt": attempts,
                }
            )
            if result.error is not None:
                span.set_error(result.error.error_type)

            if self._run_id is not None and self._tenant_id is not None:
                resp_text = result.raw_text or (
                    json.dumps([tc.model_dump() for tc in result.tool_calls])
                    if result.tool_calls
                    else None
                )
                tracer.record_llm_call(
                    LLMCallRecord(
                        run_id=self._run_id,
                        tenant_id=self._tenant_id,
                        node=self._node,
                        step_index=self._step_index,
                        purpose=self._purpose,
                        provider=self._provider,
                        model=result.model or getattr(self._inner, "model_name", "unknown"),
                        model_version=getattr(result, "model_version", None),
                        settings={
                            "temperature": self._temperature,
                            "max_output_tokens": max_output_tokens,
                            "timeout_s": timeout_s,
                        },
                        prompt_version=self._prompt_version,
                        prompt_hash=prompt_hash,
                        input_tokens=result.token_usage.input_tokens,
                        output_tokens=result.token_usage.output_tokens,
                        thinking_tokens=result.token_usage.thinking_tokens,
                        cached_tokens=result.token_usage.cached_tokens,
                        usage_incomplete=result.token_usage.usage_incomplete,
                        latency_ms=latency_ms,
                        attempt=attempts,
                        finish_reason=getattr(result, "finish_reason", None),
                        error_type=result.error.error_type if result.error else None,
                        error_detail=result.error.message if result.error else None,
                        request_id=result.provider_request_id,
                        started_at=started_at,
                        ended_at=ended_at,
                        prompt_redacted=prompt_joined,
                        response_redacted=resp_text,
                    )
                )
            return result
