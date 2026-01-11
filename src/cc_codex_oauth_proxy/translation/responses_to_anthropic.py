from __future__ import annotations

from dataclasses import dataclass

from ..observability.logger import get_logger
from ..schemas.anthropic import AnthropicContentBlock, AnthropicMessagesResponse, AnthropicUsage
from ..schemas.responses import ResponsesResponse

logger = get_logger("translate-response")


@dataclass(frozen=True)
class ResponseTranslationMetadata:
    content_block_count: int
    has_function_calls: bool
    function_calls: list[dict[str, object]]


def translate_responses_to_anthropic(
    responses_response: ResponsesResponse,
    original_model: str,
) -> tuple[AnthropicMessagesResponse, ResponseTranslationMetadata]:
    logger.debug(
        "Translating Responses API response to Anthropic",
        response_id=responses_response.id,
        output_count=len(responses_response.output),
        model=responses_response.model,
    )

    content: list[AnthropicContentBlock] = []
    function_calls: list[dict[str, object]] = []

    reasoning_summary = _extract_reasoning_summary(responses_response)
    if reasoning_summary:
        content.append({"type": "thinking", "thinking": reasoning_summary})

    for output_block in responses_response.output:
        if output_block.type == "text":
            content.append({"type": "text", "text": output_block.text})
        elif output_block.type == "function_call":
            tool_use_id = _convert_id_to_anthropic(output_block.id)
            content.append(
                {
                    "type": "tool_use",
                    "id": tool_use_id,
                    "name": output_block.name,
                    "input": output_block.arguments,
                }
            )
            function_calls.append(
                {
                    "id": tool_use_id,
                    "name": output_block.name,
                    "arguments": output_block.arguments,
                }
            )

    stop_reason = _map_finish_reason(responses_response.finish_reason)
    usage = AnthropicUsage(
        input_tokens=responses_response.usage.prompt_tokens,
        output_tokens=responses_response.usage.completion_tokens,
    )

    anthropic_response = AnthropicMessagesResponse(
        id=_convert_id_to_anthropic(responses_response.id),
        type="message",
        role="assistant",
        content=content,
        model=original_model,
        stop_reason=stop_reason,
        stop_sequence=None,
        usage=usage,
    )

    metadata = ResponseTranslationMetadata(
        content_block_count=len(content),
        has_function_calls=bool(function_calls),
        function_calls=function_calls,
    )

    logger.debug(
        "Translated to Anthropic response",
        message_id=anthropic_response.id,
        content_blocks=len(content),
        stop_reason=stop_reason,
        tokens=usage.model_dump(),
    )

    return anthropic_response, metadata


def _map_finish_reason(reason: str | None) -> str | None:
    if not reason:
        return "end_turn"
    mapping = {
        "stop": "end_turn",
        "length": "max_tokens",
        "tool_calls": "tool_use",
        "content_filter": "end_turn",
    }
    return mapping.get(reason, "end_turn")


def _convert_id_to_anthropic(responses_id: str) -> str:
    if responses_id.startswith("resp_"):
        return "msg_" + responses_id[5:]
    if responses_id.startswith("call_"):
        return "toolu_" + responses_id[5:]
    return responses_id


def _extract_reasoning_summary(responses_response: ResponsesResponse) -> str | None:
    reasoning = responses_response.reasoning
    if reasoning is None:
        extra = getattr(responses_response, "model_extra", None) or {}
        reasoning = extra.get("reasoning")
    if not isinstance(reasoning, dict):
        return None
    summary = reasoning.get("summary")
    if isinstance(summary, str):
        summary = summary.strip()
        return summary or None
    if isinstance(summary, dict):
        text = summary.get("text")
        if isinstance(text, str):
            text = text.strip()
            return text or None
    return None
