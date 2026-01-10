from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any

import httpx

from ..observability.logger import get_logger
from ..observability.tracing import set_span_attributes, with_span
from ..schemas.responses import ResponsesRequest, ResponsesResponse

logger = get_logger("responses-client")


@dataclass(frozen=True)
class CodexRequestContext:
    session_id: str
    conversation_id: str
    originator: str = "codex_exec"
    version: str = "0.80.0"
    beta_features: str = "unified_exec,shell_snapshot"
    chatgpt_account_id: str | None = None
    user_agent: str | None = None


@dataclass(frozen=True)
class CodexApiMetadata:
    request_start_time: float
    request_duration_ms: float
    status_code: int
    response_id: str
    output_count: int
    finish_reason: str | None
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    function_calls: list[dict[str, Any]]


class ResponsesClient:
    def __init__(
        self,
        backend_url: str,
        access_token: str,
        context: CodexRequestContext | None = None,
    ) -> None:
        self._backend_url = backend_url.rstrip("/")
        self._access_token = access_token
        self._context = context

    async def send_request(self, request: ResponsesRequest) -> httpx.Response:
        url = f"{self._backend_url}/responses"

        async def _send(_: Any) -> httpx.Response:
            start_time = time.time()
            set_span_attributes({"http.method": "POST", "http.url": url})

            tool_choice = request.tool_choice
            if hasattr(tool_choice, "model_dump"):
                tool_choice = tool_choice.model_dump()

            request_body = {
                "model": request.model,
                "instructions": request.instructions,
                "input": [msg.model_dump() for msg in request.input],
                **({"tools": [_serialize_tool(tool) for tool in request.tools]}
                   if request.tools else {}),
                **({"tool_choice": tool_choice} if tool_choice else {}),
                **({"parallel_tool_calls": request.parallel_tool_calls}
                   if request.parallel_tool_calls is not None else {}),
                **({"reasoning": request.reasoning} if request.reasoning is not None else {}),
                **({"store": request.store} if request.store is not None else {}),
                **({"stream": request.stream} if request.stream is not None else {}),
                **({"response_format": request.response_format} if request.response_format else {}),
                **({"include": request.include} if request.include else {}),
                **({"prompt_cache_key": request.prompt_cache_key} if request.prompt_cache_key else {}),
            }

            logger.debug(
                "Sending request to Codex Responses API",
                url=url,
                model=request.model,
                stream=request.stream,
                tool_count=len(request.tools or []),
                instructions_length=len(request.instructions),
                input_message_count=len(request.input),
                request_body_keys=list(request_body.keys()),
            )

            try:
                headers = {
                    "Authorization": f"Bearer {self._access_token}",
                    "Content-Type": "application/json",
                    "Accept": "text/event-stream" if request.stream else "application/json",
                }
                if self._context:
                    headers.update(
                        {
                            "version": self._context.version,
                            "x-codex-beta-features": self._context.beta_features,
                            "conversation_id": self._context.conversation_id,
                            "session_id": self._context.session_id,
                            "originator": self._context.originator,
                        }
                    )
                    if self._context.chatgpt_account_id:
                        headers["chatgpt-account-id"] = self._context.chatgpt_account_id
                    if self._context.user_agent:
                        headers["User-Agent"] = self._context.user_agent

                async with httpx.AsyncClient(timeout=60) as client:
                    response = await client.post(
                        url,
                        headers=headers,
                        json=request_body,
                    )

                response_time_ms = (time.time() - start_time) * 1000
                set_span_attributes(
                    {
                        "http.status_code": response.status_code,
                        "http.response_time_ms": response_time_ms,
                    }
                )

                if response.status_code >= 400:
                    logger.error(
                        "Codex API request failed",
                        status=response.status_code,
                        error=response.text,
                        response_time_ms=response_time_ms,
                        request_model=request.model,
                    )
                    raise ResponsesAPIError(
                        f"API request failed: {response.status_code}",
                        response.status_code,
                        response.text,
                    )

                logger.debug(
                    "Received response from Codex API",
                    status=response.status_code,
                    response_time_ms=response_time_ms,
                    content_type=response.headers.get("content-type"),
                )
                return response
            except ResponsesAPIError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.error("Network error when calling Codex API", error=str(exc), url=url)
                raise RuntimeError(f"Network error: {exc}") from exc

        return await with_span("codex_api_request", _send, {"service.name": "codex-api"})

    async def send_non_streaming_request(
        self, request: ResponsesRequest
    ) -> tuple[ResponsesResponse, CodexApiMetadata]:
        start_time = time.time()
        response = await self.send_request(request.model_copy(update={"stream": False}))
        data = _normalize_response_payload(response.json())
        request_duration_ms = (time.time() - start_time) * 1000

        function_calls = [
            block for block in data.get("output", []) if block.get("type") == "function_call"
        ]

        metadata = CodexApiMetadata(
            request_start_time=start_time,
            request_duration_ms=request_duration_ms,
            status_code=response.status_code,
            response_id=data.get("id", ""),
            output_count=len(data.get("output", []) or []),
            finish_reason=data.get("finish_reason"),
            prompt_tokens=data.get("usage", {}).get("prompt_tokens", 0),
            completion_tokens=data.get("usage", {}).get("completion_tokens", 0),
            total_tokens=data.get("usage", {}).get("total_tokens", 0),
            function_calls=[
                {
                    "id": fc.get("id"),
                    "name": fc.get("name"),
                    "arguments": fc.get("arguments"),
                }
                for fc in function_calls
            ],
        )

        logger.debug(
            "Parsed non-streaming response",
            response_id=metadata.response_id,
            output_count=metadata.output_count,
        )

        return ResponsesResponse.model_validate(data), metadata

    async def send_streaming_request(
        self, request: ResponsesRequest
    ) -> tuple[ResponsesResponse, CodexApiMetadata]:
        start_time = time.time()
        response = await self.send_request(request.model_copy(update={"stream": True}))
        payload = _normalize_response_payload(
            _parse_stream_response_text(response.text, request.model)
        )
        request_duration_ms = (time.time() - start_time) * 1000

        function_calls = [
            block for block in payload.get("output", []) if block.get("type") == "function_call"
        ]

        metadata = CodexApiMetadata(
            request_start_time=start_time,
            request_duration_ms=request_duration_ms,
            status_code=response.status_code,
            response_id=payload.get("id", ""),
            output_count=len(payload.get("output", []) or []),
            finish_reason=payload.get("finish_reason"),
            prompt_tokens=payload.get("usage", {}).get("prompt_tokens", 0),
            completion_tokens=payload.get("usage", {}).get("completion_tokens", 0),
            total_tokens=payload.get("usage", {}).get("total_tokens", 0),
            function_calls=[
                {
                    "id": fc.get("id"),
                    "name": fc.get("name"),
                    "arguments": fc.get("arguments"),
                }
                for fc in function_calls
            ],
        )

        logger.debug(
            "Parsed streaming response",
            response_id=metadata.response_id,
            output_count=metadata.output_count,
        )

        return ResponsesResponse.model_validate(payload), metadata


def _parse_stream_response_text(raw_text: str, model: str) -> dict[str, Any]:
    completed: dict[str, Any] | None = None
    created: dict[str, Any] | None = None
    output_text_parts: list[str] = []
    function_calls: dict[str, dict[str, Any]] = {}

    for line in raw_text.splitlines():
        line = line.strip()
        if not line or line.startswith(":"):
            continue
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        try:
            payload = json.loads(data)
        except json.JSONDecodeError:
            continue

        event_type = payload.get("type")
        if event_type == "response.completed":
            completed = payload.get("response") or payload.get("data")
            continue
        if event_type == "response.created":
            created = payload.get("response")
            continue
        if event_type == "response.output_text.delta":
            output_text_parts.append(payload.get("delta", ""))
            continue
        if event_type == "response.function_call_arguments.delta":
            call_id = payload.get("id")
            if not call_id:
                continue
            entry = function_calls.setdefault(
                call_id,
                {
                    "type": "function_call",
                    "id": call_id,
                    "name": payload.get("name", ""),
                    "arguments": "",
                },
            )
            entry["arguments"] += payload.get("delta", "")
            continue

    if completed:
        return completed

    output: list[dict[str, Any]] = []
    if output_text_parts:
        output.append({"type": "text", "text": "".join(output_text_parts)})

    for entry in function_calls.values():
        raw_args = entry.get("arguments", "")
        parsed_args: dict[str, Any]
        if raw_args:
            try:
                parsed_args = json.loads(raw_args)
            except json.JSONDecodeError:
                parsed_args = {"raw": raw_args}
        else:
            parsed_args = {}
        output.append(
            {
                "type": "function_call",
                "id": entry.get("id", ""),
                "name": entry.get("name", ""),
                "arguments": parsed_args,
            }
        )

    if created:
        created.setdefault("output", output)
        created.setdefault(
            "usage", {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        )
        return created

    return {
        "id": "resp_unknown",
        "object": "response",
        "created": int(time.time()),
        "model": model,
        "output": output,
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        "finish_reason": None,
    }


def _normalize_response_payload(payload: dict[str, Any]) -> dict[str, Any]:
    if "created" not in payload:
        payload["created"] = int(time.time())
    payload.setdefault("object", "response")

    usage = payload.get("usage") or {}
    if "prompt_tokens" not in usage and "input_tokens" in usage:
        usage["prompt_tokens"] = usage.get("input_tokens", 0)
    if "completion_tokens" not in usage and "output_tokens" in usage:
        usage["completion_tokens"] = usage.get("output_tokens", 0)
    if "total_tokens" not in usage:
        usage["total_tokens"] = usage.get("prompt_tokens", 0) + usage.get(
            "completion_tokens", 0
        )
    payload["usage"] = usage

    raw_output = payload.get("output") or []
    normalized_output: list[dict[str, Any]] = []
    for block in raw_output:
        block_type = block.get("type")
        if block_type == "text":
            normalized_output.append(
                {"type": "text", "text": block.get("text", "")}
            )
        elif block_type == "function_call":
            arguments = block.get("arguments") or {}
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except json.JSONDecodeError:
                    arguments = {"raw": arguments}
            normalized_output.append(
                {
                    "type": "function_call",
                    "id": block.get("id", ""),
                    "name": block.get("name", ""),
                    "arguments": arguments,
                }
            )
        elif block_type == "message":
            text_parts: list[str] = []
            for part in block.get("content", []) or []:
                part_type = part.get("type")
                if part_type in {"output_text", "text"}:
                    text_parts.append(part.get("text", ""))
            if text_parts:
                normalized_output.append(
                    {"type": "text", "text": "".join(text_parts)}
                )
        elif block_type == "output_text":
            normalized_output.append(
                {"type": "text", "text": block.get("text", "")}
            )

    payload["output"] = normalized_output
    return payload


def _serialize_tool(tool: Any) -> dict[str, Any]:
    if hasattr(tool, "model_dump"):
        data = tool.model_dump()
    elif isinstance(tool, dict):
        data = tool
    else:
        data = {}

    if data.get("function"):
        function = data.get("function") or {}
        return {
            "type": "function",
            "name": function.get("name"),
            "description": function.get("description"),
            "parameters": function.get("parameters", {}),
        }

    return {
        "type": data.get("type", "function"),
        "name": data.get("name"),
        "description": data.get("description"),
        "parameters": data.get("parameters", {}),
    }


class ResponsesAPIError(RuntimeError):
    def __init__(self, message: str, status_code: int, response_body: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.response_body = response_body

    def is_token_expired(self) -> bool:
        return self.status_code == 401

    def is_rate_limited(self) -> bool:
        return self.status_code == 429
