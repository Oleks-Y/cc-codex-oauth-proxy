from __future__ import annotations

import json
import os
import platform
import time
import uuid
from typing import Any, Awaitable, Callable, TypeVar

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError

from .auth.codex_config import CodexConfigReader
from .auth.token_manager import TokenManager
from .config import AppConfig, get_config
from .observability.logger import get_logger, initialize_logging
from .observability.tracing import WideEvent, initialize_tracing, shutdown_tracing, with_span
from .proxy.responses_client import CodexRequestContext, ResponsesAPIError, ResponsesClient
from .schemas.anthropic import AnthropicMessagesRequest
from .translation.anthropic_to_responses import translate_anthropic_to_responses
from .translation.responses_to_anthropic import translate_responses_to_anthropic

logger = get_logger("main")

T = TypeVar("T")


def create_app() -> FastAPI:
    config = get_config()
    initialize_logging(config.log_level)
    initialize_tracing(config.otel_endpoint)

    app = FastAPI()

    config_reader = CodexConfigReader(config.codex_config_path)
    token_manager = TokenManager(config_reader)

    @app.on_event("shutdown")
    async def _shutdown() -> None:
        logger.info("Shutting down gracefully")
        shutdown_tracing()

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/event_logging/batch", response_model=None)
    async def event_logging(_: Request) -> Response:
        return Response(status_code=204)

    @app.post("/v1/messages", response_model=None)
    async def messages(request: Request) -> Response:
        return await _handle_messages(request, config, token_manager)

    @app.post("/v1/messages/count_tokens", response_model=None)
    async def count_tokens(request: Request) -> Response:
        body = await request.json()
        return JSONResponse({"input_tokens": _estimate_tokens(body)}, status_code=200)

    return app


async def _handle_messages(
    request: Request,
    config: AppConfig,
    token_manager: TokenManager,
) -> Response:
    async def _run(_: Any) -> JSONResponse:
        request_id = str(uuid.uuid4())
        req_logger = logger.bind(request_id=request_id)
        request_start_time = time.time()

        wide_event = WideEvent()

        try:
            body = await request.json()
            req_logger.debug(
                "Received Anthropic Messages API request",
                method=request.method,
                url=str(request.url),
                model=body.get("model"),
                message_count=len(body.get("messages", []) or []),
            )

            try:
                anthropic_request = AnthropicMessagesRequest.model_validate(body)
            except ValidationError as exc:
                req_logger.warning("Invalid request payload", errors=exc.errors())
                return JSONResponse(
                    {
                        "type": "error",
                        "error": {
                            "type": "invalid_request_error",
                            "message": str(exc),
                        },
                    },
                    status_code=400,
                )

            wide_event.set_multiple(
                {
                    "request_id": request_id,
                    "request_method": request.method,
                    "request_path": request.url.path,
                    "request_timestamp": request_start_time * 1000,
                    "anthropic_model": anthropic_request.model,
                    "anthropic_message_count": len(anthropic_request.messages),
                    "anthropic_has_system": bool(anthropic_request.system),
                    "anthropic_has_tools": bool(anthropic_request.tools),
                    "anthropic_tool_count": len(anthropic_request.tools or []),
                    "anthropic_stream": anthropic_request.stream or False,
                    "anthropic_max_tokens": anthropic_request.max_tokens,
                    "anthropic_temperature": anthropic_request.temperature,
                    "anthropic_tools": [
                        tool.model_dump() for tool in (anthropic_request.tools or [])
                    ],
                }
            )

            try:
                access_token = await token_manager.get_valid_access_token()
            except Exception as exc:  # noqa: BLE001
                req_logger.error("Failed to get valid access token", error=str(exc))
                return JSONResponse(
                    {
                        "type": "error",
                        "error": {
                            "type": "authentication_error",
                            "message": str(exc),
                        },
                    },
                    status_code=401,
                )

            codex_session_id = str(uuid.uuid4())
            responses_request, translation_meta = translate_anthropic_to_responses(
                anthropic_request,
                config.model_mapping,
                session_id=codex_session_id,
            )

            wide_event.set_multiple(
                {
                    "translation_source_model": translation_meta.source_model,
                    "translation_target_model": translation_meta.target_model,
                    "translation_model_mapped": translation_meta.model_mapped,
                    "translation_instructions_length": translation_meta.instructions_length,
                    "translation_flattened_message_count": translation_meta.message_count,
                    "codex_model": translation_meta.target_model,
                    "codex_instructions_length": translation_meta.instructions_length,
                    "codex_tool_count": translation_meta.tool_count,
                    "codex_tools": [tool.__dict__ for tool in translation_meta.tools],
                    "codex_tool_choice": translation_meta.tool_choice,
                    "codex_stream": responses_request.stream,
                }
            )

            context = CodexRequestContext(
                session_id=codex_session_id,
                conversation_id=codex_session_id,
                originator=os.getenv("CODEX_ORIGINATOR", "codex_exec"),
                version=os.getenv("CODEX_CLI_VERSION", "0.80.0"),
                beta_features=os.getenv(
                    "CODEX_BETA_FEATURES", "unified_exec,shell_snapshot"
                ),
                chatgpt_account_id=token_manager.get_chatgpt_account_id(access_token),
                user_agent=_build_user_agent(os.getenv("CODEX_CLI_VERSION", "0.80.0")),
            )
            client = ResponsesClient(config.backend_url, access_token, context=context)

            def _select_sender(
                client: ResponsesClient,
            ) -> Callable[[Any], Awaitable[Any]]:
                return (
                    client.send_streaming_request
                    if responses_request.stream
                    else client.send_non_streaming_request
                )

            send_request = _select_sender(client)
            if responses_request.stream:
                req_logger.debug("Using streaming Codex request with SSE aggregation")

            async def attempt() -> Any:
                return await send_request(responses_request)

            async def retry_handler(error: Exception) -> Any:
                if isinstance(error, ResponsesAPIError) and error.is_token_expired():
                    req_logger.info(
                        "Token expired during request, refreshing and retrying"
                    )
                    token_manager.invalidate_cache()
                    refreshed = await token_manager.get_valid_access_token()
                    retry_context = CodexRequestContext(
                        session_id=codex_session_id,
                        conversation_id=codex_session_id,
                        originator=context.originator,
                        version=context.version,
                        beta_features=context.beta_features,
                        chatgpt_account_id=token_manager.get_chatgpt_account_id(refreshed),
                        user_agent=context.user_agent,
                    )
                    retry_client = ResponsesClient(
                        config.backend_url, refreshed, context=retry_context
                    )
                    retry_sender = _select_sender(retry_client)
                    return await retry_sender(responses_request)
                raise error

            responses_response, codex_meta = await _with_retry(attempt, retry_handler)

            wide_event.set_multiple(
                {
                    "codex_api_request_start": codex_meta.request_start_time,
                    "codex_api_request_duration_ms": codex_meta.request_duration_ms,
                    "codex_api_status_code": codex_meta.status_code,
                    "codex_response_id": codex_meta.response_id,
                    "codex_output_block_count": codex_meta.output_count,
                    "codex_finish_reason": codex_meta.finish_reason,
                    "codex_prompt_tokens": codex_meta.prompt_tokens,
                    "codex_completion_tokens": codex_meta.completion_tokens,
                    "codex_total_tokens": codex_meta.total_tokens,
                    "codex_function_calls": codex_meta.function_calls,
                }
            )

            anthropic_response, response_meta = translate_responses_to_anthropic(
                responses_response,
                anthropic_request.model,
            )

            wide_event.set_multiple(
                {
                    "anthropic_response_id": anthropic_response.id,
                    "anthropic_content_block_count": len(anthropic_response.content),
                    "anthropic_stop_reason": anthropic_response.stop_reason or "unknown",
                    "anthropic_input_tokens": anthropic_response.usage.input_tokens,
                    "anthropic_output_tokens": anthropic_response.usage.output_tokens,
                    "anthropic_tool_uses": [
                        {"id": fc["id"], "name": fc["name"]}
                        for fc in response_meta.function_calls
                    ],
                }
            )

            total_duration_ms = (time.time() - request_start_time) * 1000
            wide_event.set_multiple(
                {
                    "total_duration_ms": total_duration_ms,
                    "success": True,
                }
            )
            wide_event.emit()

            req_logger.debug(
                "Returning Anthropic Messages API response",
                response_id=anthropic_response.id,
                content_blocks=len(anthropic_response.content),
                stop_reason=anthropic_response.stop_reason,
                usage=anthropic_response.usage.model_dump(),
                total_duration_ms=total_duration_ms,
            )

            if anthropic_request.stream:
                return StreamingResponse(
                    _anthropic_sse_stream(anthropic_response),
                    media_type="text/event-stream",
                    headers={"Cache-Control": "no-cache"},
                )
            return JSONResponse(anthropic_response.model_dump(), status_code=200)
        except Exception as exc:  # noqa: BLE001
            total_duration_ms = (time.time() - request_start_time) * 1000
            wide_event.set_multiple(
                {
                    "total_duration_ms": total_duration_ms,
                    "success": False,
                    "error_message": str(exc),
                }
            )
            req_logger.error("Error handling request", error=str(exc))

            status = 500
            error_type = "api_error"
            if isinstance(exc, ResponsesAPIError):
                status = exc.status_code
                if exc.is_rate_limited():
                    error_type = "rate_limit_error"
                elif exc.is_token_expired():
                    error_type = "authentication_error"

            wide_event.set("error_type", error_type)
            wide_event.emit()

            return JSONResponse(
                {
                    "type": "error",
                    "error": {"type": error_type, "message": str(exc)},
                },
                status_code=status,
            )

    return await with_span("handle_messages_request", _run)


async def _anthropic_sse_stream(response: Any) -> Any:
    response_payload = response.model_dump()
    message_start = {
        "type": "message_start",
        "message": {
            "id": response_payload["id"],
            "type": "message",
            "role": response_payload["role"],
            "content": [],
            "model": response_payload["model"],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {
                "input_tokens": response_payload["usage"]["input_tokens"],
                "output_tokens": 0,
            },
        },
    }
    yield _format_sse("message_start", message_start)

    for index, block in enumerate(response_payload["content"]):
        if block["type"] == "text":
            yield _format_sse(
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": index,
                    "content_block": {"type": "text", "text": ""},
                },
            )
            yield _format_sse(
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": index,
                    "delta": {"type": "text_delta", "text": block["text"]},
                },
            )
            yield _format_sse(
                "content_block_stop",
                {"type": "content_block_stop", "index": index},
            )
        elif block["type"] == "tool_use":
            yield _format_sse(
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": index,
                    "content_block": {
                        "type": "tool_use",
                        "id": block["id"],
                        "name": block["name"],
                        "input": {},
                    },
                },
            )
            yield _format_sse(
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": index,
                    "delta": {
                        "type": "input_json_delta",
                        "partial_json": json.dumps(
                            block.get("input", {}), separators=(",", ":")
                        ),
                    },
                },
            )
            yield _format_sse(
                "content_block_stop",
                {"type": "content_block_stop", "index": index},
            )

    message_delta = {
        "type": "message_delta",
        "delta": {
            "stop_reason": response_payload["stop_reason"],
            "stop_sequence": response_payload["stop_sequence"],
        },
        "usage": {"output_tokens": response_payload["usage"]["output_tokens"]},
    }
    yield _format_sse("message_delta", message_delta)
    yield _format_sse("message_stop", {"type": "message_stop"})


def _format_sse(event: str, data: dict[str, Any]) -> bytes:
    payload = json.dumps(data, separators=(",", ":"))
    return f"event: {event}\ndata: {payload}\n\n".encode("utf-8")


def _estimate_tokens(body: dict[str, Any]) -> int:
    text_parts: list[str] = []

    system = body.get("system")
    if isinstance(system, str):
        text_parts.append(system)
    elif isinstance(system, list):
        for item in system:
            if isinstance(item, dict) and item.get("type") == "text":
                text_parts.append(str(item.get("text", "")))

    for message in body.get("messages", []) or []:
        content = message.get("content", "")
        if isinstance(content, str):
            text_parts.append(content)
            continue
        if isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    text_parts.append(str(item.get("text", "")))
                else:
                    text_parts.append(json.dumps(item))
        else:
            text_parts.append(str(content))

    char_count = sum(len(part) for part in text_parts)
    return max(1, char_count // 4)


async def _with_retry(
    fn: Callable[[], Awaitable[T]],
    retry_handler: Callable[[Exception], Awaitable[T]],
) -> T:
    try:
        return await fn()
    except Exception as exc:  # noqa: BLE001
        return await retry_handler(exc)


def run() -> None:
    import uvicorn

    config = get_config()
    app = create_app()
    logger.info(
        "Proxy server starting",
        port=config.port,
        host=config.host,
        backend_url=config.backend_url,
        codex_config_path=str(config.codex_config_path),
        model_mapping_count=len(config.model_mapping),
        tracing_enabled=bool(config.otel_endpoint),
    )

    uvicorn.run(
        app,
        host=config.host,
        port=config.port,
        log_config=None,
    )


def _build_user_agent(version: str) -> str:
    system = platform.system()
    machine = platform.machine()
    os_version = platform.release()
    if system == "Darwin":
        os_version = platform.mac_ver()[0] or os_version
        system = "Mac OS"

    base = f"codex_exec/{version} ({system} {os_version}; {machine})"
    term_program = os.getenv("TERM_PROGRAM")
    term_version = os.getenv("TERM_PROGRAM_VERSION")
    if term_program:
        if term_version:
            base += f" {term_program}/{term_version}"
        else:
            base += f" {term_program}"
    return base
