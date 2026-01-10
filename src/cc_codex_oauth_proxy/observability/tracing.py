from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, TypeVar

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Span, Status, StatusCode, INVALID_SPAN

from .logger import get_logger

logger = get_logger("tracing")

_tracing_enabled = False
_provider: TracerProvider | None = None

T = TypeVar("T")


def initialize_tracing(endpoint: str | None) -> None:
    global _tracing_enabled, _provider

    if not endpoint:
        logger.info("OpenTelemetry endpoint not configured, tracing disabled")
        return

    service_name = os.getenv("OTEL_SERVICE_NAME", "cc-codex-oauth-proxy")
    resource = Resource.create({"service.name": service_name, "service.version": "0.1.0"})

    exporter_endpoint = endpoint
    if not exporter_endpoint.endswith("/v1/traces"):
        exporter_endpoint = f"{endpoint}/v1/traces"

    exporter = OTLPSpanExporter(endpoint=exporter_endpoint)
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(BatchSpanProcessor(exporter))

    trace.set_tracer_provider(provider)
    _provider = provider
    _tracing_enabled = True

    logger.info(
        "OpenTelemetry tracing initialized",
        endpoint=exporter_endpoint,
        service_name=service_name,
    )


def shutdown_tracing() -> None:
    if _provider is None:
        return
    _provider.shutdown()
    logger.info("OpenTelemetry SDK shut down successfully")


def is_tracing_enabled() -> bool:
    return _tracing_enabled


def get_tracer(name: str = "cc-codex-oauth-proxy"):
    return trace.get_tracer(name)


async def with_span(
    name: str,
    fn: Callable[[Span], Awaitable[T]],
    attributes: dict[str, str | int | float | bool] | None = None,
) -> T:
    if not _tracing_enabled:
        return await fn(INVALID_SPAN)

    tracer = get_tracer()
    span = tracer.start_span(name)

    if attributes:
        for key, value in attributes.items():
            span.set_attribute(key, value)

    try:
        with trace.use_span(span, end_on_exit=False):
            result = await fn(span)
            span.set_status(Status(StatusCode.OK))
            return result
    except Exception as exc:
        span.record_exception(exc)
        span.set_status(Status(StatusCode.ERROR, str(exc)))
        raise
    finally:
        span.end()


def record_span_event(name: str, attributes: dict[str, Any] | None = None) -> None:
    if not _tracing_enabled:
        return
    span = trace.get_current_span()
    if span:
        span.add_event(name, attributes)


def set_span_attributes(attributes: dict[str, str | int | float | bool]) -> None:
    if not _tracing_enabled:
        return
    span = trace.get_current_span()
    if span:
        for key, value in attributes.items():
            span.set_attribute(key, value)


@dataclass
class WideEventContext:
    request_id: str | None = None
    request_method: str | None = None
    request_path: str | None = None
    request_timestamp: float | None = None
    anthropic_model: str | None = None
    anthropic_message_count: int | None = None
    anthropic_has_system: bool | None = None
    anthropic_has_tools: bool | None = None
    anthropic_tool_count: int | None = None
    anthropic_stream: bool | None = None
    anthropic_max_tokens: int | None = None
    anthropic_temperature: float | None = None
    anthropic_tools: str | None = None
    translation_source_model: str | None = None
    translation_target_model: str | None = None
    translation_model_mapped: bool | None = None
    translation_instructions_length: int | None = None
    translation_flattened_message_count: int | None = None
    codex_model: str | None = None
    codex_instructions_length: int | None = None
    codex_tool_count: int | None = None
    codex_tools: str | None = None
    codex_tool_choice: str | None = None
    codex_stream: bool | None = None
    codex_api_request_start: float | None = None
    codex_api_request_duration_ms: float | None = None
    codex_api_status_code: int | None = None
    codex_api_error: str | None = None
    codex_response_id: str | None = None
    codex_output_block_count: int | None = None
    codex_finish_reason: str | None = None
    codex_prompt_tokens: int | None = None
    codex_completion_tokens: int | None = None
    codex_total_tokens: int | None = None
    codex_function_calls: str | None = None
    anthropic_response_id: str | None = None
    anthropic_content_block_count: int | None = None
    anthropic_stop_reason: str | None = None
    anthropic_input_tokens: int | None = None
    anthropic_output_tokens: int | None = None
    anthropic_tool_uses: str | None = None
    total_duration_ms: float | None = None
    success: bool | None = None
    error_type: str | None = None
    error_message: str | None = None


@dataclass
class WideEvent:
    context: WideEventContext = field(default_factory=WideEventContext)

    def set(self, key: str, value: Any) -> None:
        if isinstance(value, (dict, list)):
            setattr(self.context, key, json.dumps(value))
        else:
            setattr(self.context, key, value)

    def set_multiple(self, attributes: dict[str, Any]) -> None:
        for key, value in attributes.items():
            self.set(key, value)

    def emit(self) -> None:
        if not _tracing_enabled:
            return
        span = trace.get_current_span()
        if not span:
            return
        for key, value in self.context.__dict__.items():
            if value is not None:
                span.set_attribute(key, value)
        logger.debug("Wide event emitted", attribute_count=len(self.context.__dict__))

    def to_object(self) -> dict[str, Any]:
        return dict(self.context.__dict__)
