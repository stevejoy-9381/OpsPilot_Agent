"""Core Tracer protocol, OTel context propagation, NoopTracer, PostgresTracer, and factory."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import queue
import secrets
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Protocol, runtime_checkable
from uuid import NAMESPACE_OID, UUID, uuid4, uuid5

from opentelemetry import context as otel_context
from opentelemetry import trace as otel_trace
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags
from pydantic import BaseModel, ConfigDict, Field

from observability.attributes import (
    MAX_ERROR_DETAIL_LEN,
    MAX_REDACTED_TEXT_LEN,
    sanitize_attributes,
    sanitize_text,
)
from observability.policy import ObservabilityPolicy, get_policy

logger = logging.getLogger("opspilot.observability")

SpanWriterFn = Callable[[list[dict[str, Any]], list[dict[str, Any]]], None]


def derive_trace_id(run_id: str | UUID) -> int:
    """Derives a deterministic non-zero 128-bit OpenTelemetry trace_id from run_id."""
    digest = hashlib.sha256(f"opspilot-run:{run_id}".encode("utf-8")).hexdigest()
    val = int(digest[:32], 16)
    return val if val != 0 else 1


def format_trace_id(trace_id_int: int) -> str:
    """Formats a 128-bit trace_id integer as 32-char lowercase hex."""
    return f"{trace_id_int:032x}"


def new_span_id_hex() -> str:
    """Generates a non-zero 16-char lowercase hex 64-bit OTel span_id."""
    return secrets.token_hex(8)


def _to_uuid_str(val: str | UUID | None) -> str | None:
    if val is None:
        return None
    return str(val)


def _safe_uuid(val: str | UUID | None) -> UUID | None:
    if val is None:
        return None
    if isinstance(val, UUID):
        return val
    try:
        return UUID(str(val))
    except ValueError:
        return None


class LLMCallRecord(BaseModel):
    """Structured record persisted to app.llm_calls."""

    model_config = ConfigDict(extra="forbid")

    id: UUID = Field(default_factory=uuid4)
    run_id: str | UUID
    tenant_id: str | UUID
    node: str
    step_index: int = 0
    purpose: str = "investigate"
    provider: str = "google_genai"
    model: str
    model_version: str | None = None
    settings: dict[str, Any] = Field(default_factory=dict)
    prompt_version: str = "v1"
    prompt_hash: str
    input_tokens: int | None = 0
    output_tokens: int | None = 0
    thinking_tokens: int | None = None
    cached_tokens: int | None = None
    usage_incomplete: bool = False
    latency_ms: float = 0.0
    attempt: int = 1
    finish_reason: str | None = None
    error_type: str | None = None
    error_detail: str | None = None
    request_id: str | None = None
    started_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    ended_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    prompt_redacted: str | None = None
    response_redacted: str | None = None
    content_hash: str = ""

    def sanitized_copy(self, *, store_prompts: bool = True) -> dict[str, Any]:
        """Returns a sanitized dictionary ready for DB insertion."""
        p_red = (
            sanitize_text(self.prompt_redacted, max_len=MAX_REDACTED_TEXT_LEN)
            if (store_prompts and self.prompt_redacted is not None)
            else None
        )
        r_red = (
            sanitize_text(self.response_redacted, max_len=MAX_REDACTED_TEXT_LEN)
            if (store_prompts and self.response_redacted is not None)
            else None
        )
        err_det = (
            sanitize_text(self.error_detail, max_len=MAX_ERROR_DETAIL_LEN)
            if self.error_detail is not None
            else None
        )
        c_hash = self.content_hash
        if not c_hash or len(c_hash) != 64:
            payload = f"{self.prompt_hash}:{r_red or ''}:{self.error_type or ''}"
            c_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()

        det_id = str(
            uuid5(
                NAMESPACE_OID,
                f"{self.run_id}:{self.node}:{self.step_index}:{self.attempt}",
            )
        )
        return {
            "id": det_id,
            "run_id": str(self.run_id),
            "tenant_id": str(self.tenant_id),
            "node": self.node[:32],
            "step_index": max(0, int(self.step_index)),
            "purpose": self.purpose,
            "provider": self.provider[:32],
            "model": self.model[:64],
            "model_version": self.model_version[:64] if self.model_version else None,
            "settings": self.settings,
            "prompt_version": self.prompt_version[:64],
            "prompt_hash": self.prompt_hash[:64].ljust(64, "0"),
            "input_tokens": max(0, int(self.input_tokens)) if self.input_tokens is not None else 0,
            "output_tokens": max(0, int(self.output_tokens)) if self.output_tokens is not None else 0,
            "thinking_tokens": max(0, int(self.thinking_tokens)) if self.thinking_tokens is not None else 0,
            "cached_tokens": max(0, int(self.cached_tokens)) if self.cached_tokens is not None else 0,
            "usage_incomplete": self.usage_incomplete or self.input_tokens is None or self.output_tokens is None,
            "raw_input_tokens": self.input_tokens,
            "raw_output_tokens": self.output_tokens,
            "raw_thinking_tokens": self.thinking_tokens,
            "raw_cached_tokens": self.cached_tokens,
            "latency_ms": max(0.0, float(self.latency_ms)),
            "attempt": max(1, int(self.attempt)),
            "finish_reason": self.finish_reason[:32] if self.finish_reason else None,
            "error_type": self.error_type[:32] if self.error_type else None,
            "error_detail": err_det,
            "request_id": self.request_id[:128] if self.request_id else None,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "prompt_redacted": p_red,
            "response_redacted": r_red,
            "content_hash": c_hash,
        }


class SpanHandle:
    """Mutable handle yielded by Tracer.start_span()."""

    def __init__(
        self,
        *,
        trace_id: str,
        span_id: str,
        parent_span_id: str | None,
        name: str,
        kind: str,
        run_id: str | None,
        execution_id: str | None,
        tenant_id: str | None,
        attributes: dict[str, Any] | None = None,
    ) -> None:
        self.trace_id = trace_id
        self.span_id = span_id
        self.parent_span_id = parent_span_id
        self.name = name
        self.kind = kind
        self.run_id = run_id
        self.execution_id = execution_id
        self.tenant_id = tenant_id
        self.started_at = datetime.now(timezone.utc)
        self._start_mono = time.perf_counter()
        self.ended_at: datetime | None = None
        self.duration_ms: float = 0.0
        self.status: str = "ok"
        self.error_code: str | None = None
        self.attributes: dict[str, Any] = dict(attributes or {})
        self.dropped_attributes: int = 0

    def set_attribute(self, key: str, value: Any) -> None:
        sanitized, dropped = sanitize_attributes({key: value})
        self.dropped_attributes += dropped
        self.attributes.update(sanitized)

    def set_attributes(self, attrs: Mapping[str, Any]) -> None:
        sanitized, dropped = sanitize_attributes(attrs)
        self.dropped_attributes += dropped
        self.attributes.update(sanitized)

    def set_error(self, error_code: str) -> None:
        self.status = "error"
        self.error_code = sanitize_text(error_code, max_len=64)
        self.set_attribute("error_code", self.error_code)

    def finish(self) -> None:
        if self.ended_at is None:
            self.ended_at = datetime.now(timezone.utc)
            self.duration_ms = round((time.perf_counter() - self._start_mono) * 1000.0, 3)


@runtime_checkable
class Tracer(Protocol):
    """Observability tracer protocol."""

    def start_span(
        self,
        name: str,
        *,
        kind: str = "node",
        run_id: str | UUID | None = None,
        tenant_id: str | UUID | None = None,
        execution_id: str | UUID | None = None,
        trace_id: str | None = None,
        parent_span_id: str | None = None,
        linked_trace_id: str | None = None,
        attributes: Mapping[str, Any] | None = None,
    ) -> Any: ...

    def record_llm_call(self, record: LLMCallRecord) -> None: ...

    def record_event(
        self,
        name: str,
        *,
        run_id: str | UUID | None = None,
        tenant_id: str | UUID | None = None,
        attributes: Mapping[str, Any] | None = None,
    ) -> None: ...

    def flush(self, timeout_s: float = 2.0) -> None: ...

    def shutdown(self, timeout_s: float = 2.0) -> None: ...

    def metrics(self) -> dict[str, int]: ...


class NoopTracer:
    """Zero-overhead no-op tracer."""

    @contextmanager
    def start_span(
        self,
        name: str,
        *,
        kind: str = "node",
        run_id: str | UUID | None = None,
        tenant_id: str | UUID | None = None,
        execution_id: str | UUID | None = None,
        trace_id: str | None = None,
        parent_span_id: str | None = None,
        linked_trace_id: str | None = None,
        attributes: Mapping[str, Any] | None = None,
    ) -> Iterator[SpanHandle]:
        yield SpanHandle(
            trace_id="0" * 32,
            span_id="0" * 16,
            parent_span_id=None,
            name=name,
            kind=kind,
            run_id=_to_uuid_str(run_id),
            execution_id=_to_uuid_str(execution_id),
            tenant_id=_to_uuid_str(tenant_id),
        )

    def record_llm_call(self, record: LLMCallRecord) -> None:
        return None

    def record_event(
        self,
        name: str,
        *,
        run_id: str | UUID | None = None,
        tenant_id: str | UUID | None = None,
        attributes: Mapping[str, Any] | None = None,
    ) -> None:
        return None

    def flush(self, timeout_s: float = 2.0) -> None:
        return None

    def shutdown(self, timeout_s: float = 2.0) -> None:
        return None

    def metrics(self) -> dict[str, int]:
        return {
            "dropped_spans": 0,
            "dropped_llm_calls": 0,
            "dropped_attributes": 0,
            "export_errors": 0,
            "queue_depth": 0,
        }


def _default_pg_writer(database_url: str) -> SpanWriterFn:
    """Creates a synchronous psycopg batch writer for app.trace_spans and app.llm_calls."""
    import psycopg

    clean_url = database_url.replace("postgresql+psycopg://", "postgresql://")

    def _write_batch(spans: list[dict[str, Any]], llm_calls: list[dict[str, Any]]) -> None:
        if not spans and not llm_calls:
            return
        with psycopg.connect(clean_url, connect_timeout=3) as conn:
            with conn.cursor() as cur:
                for sp in spans:
                    cur.execute("SELECT set_config('app.tenant_id', %s, true)", (sp["tenant_id"],))
                    cur.execute(
                        """
                        INSERT INTO app.trace_spans (
                            trace_id, span_id, parent_span_id, run_id, execution_id,
                            tenant_id, kind, name, started_at, ended_at, status, attributes, error_code
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s)
                        ON CONFLICT (trace_id, span_id) DO NOTHING
                        """,
                        (
                            sp["trace_id"],
                            sp["span_id"],
                            sp["parent_span_id"],
                            sp["run_id"],
                            sp["execution_id"],
                            sp["tenant_id"],
                            sp["kind"],
                            sp["name"],
                            sp["started_at"],
                            sp["ended_at"],
                            sp["status"],
                            json.dumps(sp["attributes"]),
                            sp["error_code"],
                        ),
                    )
                for lc in llm_calls:
                    cur.execute("SELECT set_config('app.tenant_id', %s, true)", (lc["tenant_id"],))
                    cur.execute(
                        """
                        INSERT INTO app.llm_calls (
                            id, run_id, tenant_id, node, step_index, purpose, provider, model,
                            model_version, settings, prompt_version, prompt_hash,
                            input_tokens, output_tokens, thinking_tokens, cached_tokens,
                            latency_ms, attempt, finish_reason, error_type, error_detail,
                            request_id, started_at, ended_at, prompt_redacted, response_redacted,
                            content_hash
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s::jsonb, %s, %s,
                            %s, %s, %s, %s,
                            %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s,
                            %s
                        )
                        ON CONFLICT (id) DO NOTHING
                        """,
                        (
                            lc["id"],
                            lc["run_id"],
                            lc["tenant_id"],
                            lc["node"],
                            lc["step_index"],
                            lc["purpose"],
                            lc["provider"],
                            lc["model"],
                            lc["model_version"],
                            json.dumps(lc["settings"]),
                            lc["prompt_version"],
                            lc["prompt_hash"],
                            lc["input_tokens"],
                            lc["output_tokens"],
                            lc["thinking_tokens"],
                            lc["cached_tokens"],
                            lc["latency_ms"],
                            lc["attempt"],
                            lc["finish_reason"],
                            lc["error_type"],
                            lc["error_detail"],
                            lc["request_id"],
                            lc["started_at"],
                            lc["ended_at"],
                            lc["prompt_redacted"],
                            lc["response_redacted"],
                            lc["content_hash"],
                        ),
                    )
            conn.commit()

    return _write_batch


class PostgresTracer:
    """Off-hot-path bounded-queue tracer writing batches to PostgreSQL (drops newest on overflow)."""

    def __init__(
        self,
        *,
        database_url: str | None = None,
        writer_fn: SpanWriterFn | None = None,
        queue_maxsize: int = 2048,
        batch_size: int = 64,
        flush_interval_s: float = 0.25,
        store_prompts: bool | None = None,
        policy: ObservabilityPolicy | None = None,
        capture_in_memory: bool = False,
        start_worker: bool = True,
    ) -> None:
        self._queue: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue(maxsize=queue_maxsize)
        self._batch_size = max(1, batch_size)
        self._flush_interval_s = max(0.05, flush_interval_s)
        if policy is not None:
            self._policy = policy
        elif store_prompts is not None:
            base_pol = get_policy()
            self._policy = ObservabilityPolicy(
                store_prompts="redacted" if store_prompts else "none",
                max_stored_chars=base_pol.max_stored_chars,
                export_prompts=base_pol.export_prompts,
            )
        else:
            self._policy = get_policy()
        self._store_prompts = self._policy.store_prompts == "redacted"
        self._capture_in_memory = capture_in_memory
        self.captured_spans: list[dict[str, Any]] = []
        self.captured_llm_calls: list[dict[str, Any]] = []

        if writer_fn is not None:
            self._writer_fn: SpanWriterFn | None = writer_fn
        elif database_url:
            self._writer_fn = _default_pg_writer(database_url)
        else:
            env_url = os.getenv("DATABASE_URL")
            self._writer_fn = _default_pg_writer(env_url) if env_url else None

        self._lock = threading.Lock()
        self._dropped_spans = 0
        self._dropped_llm_calls = 0
        self._dropped_attributes = 0
        self._export_errors = 0

        self._stop_event = threading.Event()
        self._flush_event = threading.Event()
        self._drained_event = threading.Event()
        self._worker: threading.Thread | None = None
        if start_worker:
            self._worker = threading.Thread(
                target=self._run_worker, name="opspilot-tracer-flush", daemon=True
            )
            self._worker.start()

    @contextmanager
    def start_span(
        self,
        name: str,
        *,
        kind: str = "node",
        run_id: str | UUID | None = None,
        tenant_id: str | UUID | None = None,
        execution_id: str | UUID | None = None,
        trace_id: str | None = None,
        parent_span_id: str | None = None,
        linked_trace_id: str | None = None,
        attributes: Mapping[str, Any] | None = None,
    ) -> Iterator[SpanHandle]:
        token = None
        handle: SpanHandle | None = None
        try:
            current_span = otel_trace.get_current_span()
            current_ctx = current_span.get_span_context()

            if trace_id is not None:
                resolved_trace_id = trace_id
                trace_id_int = int(trace_id, 16)
            elif current_ctx.is_valid:
                trace_id_int = current_ctx.trace_id
                resolved_trace_id = format_trace_id(trace_id_int)
            elif run_id is not None:
                trace_id_int = derive_trace_id(run_id)
                resolved_trace_id = format_trace_id(trace_id_int)
            else:
                trace_id_int = int(secrets.token_hex(16), 16) or 1
                resolved_trace_id = format_trace_id(trace_id_int)

            resolved_parent_id = parent_span_id
            if resolved_parent_id is None and current_ctx.is_valid:
                # Only attach parent_span_id if same trace
                if format_trace_id(current_ctx.trace_id) == resolved_trace_id:
                    resolved_parent_id = f"{current_ctx.span_id:016x}"

            span_id_hex = new_span_id_hex()
            span_id_int = int(span_id_hex, 16) or 1
            otel_sc = SpanContext(
                trace_id=trace_id_int,
                span_id=span_id_int,
                is_remote=False,
                trace_flags=TraceFlags(TraceFlags.SAMPLED),
            )
            new_ctx = otel_trace.set_span_in_context(NonRecordingSpan(otel_sc))
            token = otel_context.attach(new_ctx)

            sanitized_attrs, dropped_attrs = sanitize_attributes(attributes)
            if linked_trace_id and "run_id" not in sanitized_attrs and run_id is not None:
                sanitized_attrs["run_id"] = str(run_id)
            if execution_id is not None and "execution_id" not in sanitized_attrs:
                sanitized_attrs["execution_id"] = str(execution_id)

            handle = SpanHandle(
                trace_id=resolved_trace_id,
                span_id=span_id_hex,
                parent_span_id=resolved_parent_id,
                name=name[:64],
                kind=kind,
                run_id=_to_uuid_str(run_id),
                execution_id=_to_uuid_str(execution_id),
                tenant_id=_to_uuid_str(tenant_id),
                attributes=sanitized_attrs,
            )
            handle.dropped_attributes += dropped_attrs
        except Exception as exc:
            logger.debug("tracer_start_span_failed", extra={"error": str(exc)})
            if handle is None:
                handle = SpanHandle(
                    trace_id="0" * 32,
                    span_id="0" * 16,
                    parent_span_id=None,
                    name=name[:64],
                    kind=kind,
                    run_id=_to_uuid_str(run_id),
                    execution_id=_to_uuid_str(execution_id),
                    tenant_id=_to_uuid_str(tenant_id),
                )

        try:
            yield handle
        except Exception as exc:
            try:
                if handle.status != "error":
                    handle.set_error(type(exc).__name__)
            except Exception:
                pass
            raise
        finally:
            try:
                if token is not None:
                    otel_context.detach(token)
            except Exception:
                pass
            try:
                handle.finish()
                self._enqueue_span(handle)
            except Exception as exc:
                logger.debug("tracer_finish_span_failed", extra={"error": str(exc)})

    def _enqueue_span(self, handle: SpanHandle) -> None:
        if handle.dropped_attributes:
            with self._lock:
                self._dropped_attributes += handle.dropped_attributes

        # Only persist/enqueue if run_id and tenant_id are valid UUIDs (or in-memory capture)
        if not self._capture_in_memory and (
            _safe_uuid(handle.run_id) is None or _safe_uuid(handle.tenant_id) is None
        ):
            return

        ended_at = handle.ended_at or datetime.now(timezone.utc)
        duration_ms = handle.duration_ms
        attrs = dict(handle.attributes)
        if ended_at < handle.started_at:
            ended_at = handle.started_at
            duration_ms = 0.0
            attrs["clock_skew_clamped"] = True

        payload = {
            "trace_id": handle.trace_id,
            "span_id": handle.span_id,
            "parent_span_id": handle.parent_span_id,
            "run_id": handle.run_id,
            "execution_id": handle.execution_id,
            "tenant_id": handle.tenant_id,
            "kind": handle.kind,
            "name": handle.name,
            "started_at": handle.started_at,
            "ended_at": ended_at,
            "duration_ms": duration_ms,
            "status": handle.status,
            "attributes": attrs,
            "error_code": handle.error_code,
        }
        try:
            self._queue.put_nowait(("span", payload))
        except queue.Full:
            # Drop newest on overflow
            with self._lock:
                self._dropped_spans += 1

    def record_llm_call(self, record: LLMCallRecord) -> None:
        try:
            payload = record.sanitized_copy(store_prompts=self._store_prompts)
            if self._store_prompts:
                payload["prompt_redacted"] = self._policy.sanitize_prompt_text(
                    payload.get("prompt_redacted")
                )
                payload["response_redacted"] = self._policy.sanitize_prompt_text(
                    payload.get("response_redacted")
                )
            self._queue.put_nowait(("llm", payload))
        except queue.Full:
            with self._lock:
                self._dropped_llm_calls += 1
        except Exception as exc:
            with self._lock:
                self._export_errors += 1
            logger.debug("tracer_record_llm_call_failed", extra={"error": str(exc)})

    def record_event(
        self,
        name: str,
        *,
        run_id: str | UUID | None = None,
        tenant_id: str | UUID | None = None,
        attributes: Mapping[str, Any] | None = None,
    ) -> None:
        try:
            with self.start_span(
                name, kind="node", run_id=run_id, tenant_id=tenant_id, attributes=attributes
            ):
                pass
        except Exception:
            pass

    def _drain_once(self) -> int:
        spans: list[dict[str, Any]] = []
        llm_calls: list[dict[str, Any]] = []
        count = 0
        while count < self._batch_size:
            try:
                item_kind, item = self._queue.get_nowait()
            except queue.Empty:
                break
            count += 1
            if item_kind == "span":
                spans.append(item)
            elif item_kind == "llm":
                llm_calls.append(item)

        if not spans and not llm_calls:
            return 0

        if self._capture_in_memory:
            with self._lock:
                self.captured_spans.extend(spans)
                self.captured_llm_calls.extend(llm_calls)

        if self._writer_fn is not None:
            pg_spans = [
                s
                for s in spans
                if _safe_uuid(s.get("run_id")) is not None
                and _safe_uuid(s.get("tenant_id")) is not None
            ]
            pg_llms = [
                c
                for c in llm_calls
                if _safe_uuid(c.get("run_id")) is not None
                and _safe_uuid(c.get("tenant_id")) is not None
            ]
            if pg_spans or pg_llms:
                try:
                    self._writer_fn(pg_spans, pg_llms)
                except Exception as exc:
                    with self._lock:
                        self._export_errors += 1
                    logger.warning("tracer_export_failed", extra={"error": str(exc)})
        return count

    def _run_worker(self) -> None:
        while not self._stop_event.is_set():
            try:
                drained = self._drain_once()
                if drained == 0:
                    if self._flush_event.is_set():
                        self._drained_event.set()
                        self._flush_event.clear()
                    self._stop_event.wait(self._flush_interval_s)
            except Exception:
                with self._lock:
                    self._export_errors += 1
        # Final drain on shutdown
        while self._drain_once() > 0:
            pass
        self._drained_event.set()

    def flush(self, timeout_s: float = 2.0) -> None:
        try:
            if self._worker is None or not self._worker.is_alive():
                while self._drain_once() > 0:
                    pass
                return
            self._drained_event.clear()
            self._flush_event.set()
            self._drained_event.wait(timeout=timeout_s)
        except Exception:
            with self._lock:
                self._export_errors += 1

    def shutdown(self, timeout_s: float = 2.0) -> None:
        try:
            self.flush(timeout_s=timeout_s)
            self._stop_event.set()
            if self._worker is not None and self._worker.is_alive():
                self._worker.join(timeout=timeout_s)
        except Exception:
            pass

    def metrics(self) -> dict[str, int]:
        try:
            with self._lock:
                return {
                    "dropped_spans": self._dropped_spans,
                    "dropped_llm_calls": self._dropped_llm_calls,
                    "dropped_attributes": self._dropped_attributes,
                    "export_errors": self._export_errors,
                    "queue_depth": self._queue.qsize(),
                }
        except Exception:
            return {
                "dropped_spans": 0,
                "dropped_llm_calls": 0,
                "dropped_attributes": 0,
                "export_errors": 0,
                "queue_depth": 0,
            }


_GLOBAL_TRACER_LOCK = threading.Lock()
_GLOBAL_TRACER: Tracer | None = None


def create_tracer_from_env() -> Tracer:
    """Factory selecting NoopTracer or PostgresTracer based on OBS_BACKEND."""
    if (
        os.getenv("OBSERVABILITY_ENABLED", "true").lower() == "false"
        or os.getenv("OTEL_SDK_DISABLED", "false").lower() == "true"
    ):
        return NoopTracer()

    backend = os.getenv("OBS_BACKEND", "postgres").strip().lower()
    if backend == "noop":
        return NoopTracer()
    if backend in ("postgres", "postgres+langfuse"):
        return PostgresTracer(database_url=os.getenv("DATABASE_URL"))
    logger.warning("Unknown OBS_BACKEND=%r; falling back to NoopTracer", backend)
    return NoopTracer()


def get_tracer() -> Tracer:
    """Returns the process-wide Tracer singleton (lazy-initialized from env)."""
    global _GLOBAL_TRACER
    with _GLOBAL_TRACER_LOCK:
        if _GLOBAL_TRACER is None:
            _GLOBAL_TRACER = create_tracer_from_env()
        return _GLOBAL_TRACER


def set_tracer(tracer: Tracer) -> None:
    """Sets the process-wide Tracer singleton (primarily for tests/startup)."""
    global _GLOBAL_TRACER
    with _GLOBAL_TRACER_LOCK:
        _GLOBAL_TRACER = tracer


def reset_tracer() -> None:
    """Shuts down and clears the process-wide Tracer singleton."""
    global _GLOBAL_TRACER
    with _GLOBAL_TRACER_LOCK:
        if _GLOBAL_TRACER is not None:
            _GLOBAL_TRACER.shutdown(timeout_s=1.0)
            _GLOBAL_TRACER = None
