from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from litellm.llms.anthropic.experimental_pass_through.adapters.transformation import (
    LiteLLMAnthropicMessagesAdapter,
)
from litellm.types.llms.anthropic import AnthropicMessagesRequest as LiteAnthropicRequest

from ..observability.logger import get_logger
from ..schemas.anthropic import AnthropicMessagesRequest
from ..schemas.responses import ResponsesInputMessage, ResponsesInputTextContent, ResponsesRequest, ResponsesTool

logger = get_logger("translate-request")

prompt_path = Path(__file__).resolve().parents[3] / "codex-system-prompt.md"
try:
    DEFAULT_CODEX_PROMPT = prompt_path.read_text(encoding="utf-8")
except Exception as exc:  # noqa: BLE001
    raise RuntimeError(
        f"Failed to load codex-system-prompt.md from {prompt_path}"
    ) from exc

if not DEFAULT_CODEX_PROMPT.strip():
    raise RuntimeError("codex-system-prompt.md is empty; cannot enforce Codex prompt")


@dataclass(frozen=True)
class ToolMetadata:
    name: str
    has_description: bool
    parameter_count: int


@dataclass(frozen=True)
class TranslationMetadata:
    source_model: str
    target_model: str
    model_mapped: bool
    instructions_length: int
    message_count: int
    tool_count: int
    tools: list[ToolMetadata]
    tool_choice: str | None


def translate_anthropic_to_responses(
    request: AnthropicMessagesRequest,
    model_mapping: dict[str, str],
    session_id: str | None = None,
) -> tuple[ResponsesRequest, TranslationMetadata]:
    logger.debug(
        "Translating Anthropic request to Responses API",
        anthropic_model=request.model,
        message_count=len(request.messages),
        has_tools=bool(request.tools),
        stream=True,
    )

    target_model = model_mapping.get(request.model, request.model)

    openai_request = _translate_with_litellm(request)
    openai_messages = openai_request.get("messages", [])

    instructions = _extract_instructions(openai_messages)
    input_messages = _convert_messages(openai_messages)

    tools = _coerce_tools(openai_request.get("tools"))
    tool_choice = _normalize_tool_choice(openai_request.get("tool_choice"))
    if tool_choice is None:
        tool_choice = _fallback_tool_choice(request.tool_choice)

    tool_metadata = []
    for tool in tools or []:
        function = tool.function
        name = function.name if function else (tool.name or "")
        description = function.description if function else tool.description
        parameters = function.parameters if function else (tool.parameters or {})
        tool_metadata.append(
            ToolMetadata(
                name=name,
                has_description=bool(description),
                parameter_count=len(parameters.get("properties", {})),
            )
        )

    responses_request = ResponsesRequest(
        model=target_model,
        instructions=instructions,
        input=input_messages,
        tools=tools,
        tool_choice=tool_choice or "auto",
        stream=True,
        parallel_tool_calls=True,
        reasoning={"effort": "high", "summary": "auto"},
        store=False,
        include=["reasoning.encrypted_content"],
        prompt_cache_key=session_id,
    )

    metadata = TranslationMetadata(
        source_model=request.model,
        target_model=target_model,
        model_mapped=target_model != request.model,
        instructions_length=len(instructions),
        message_count=len(request.messages),
        tool_count=len(tools or []),
        tools=tool_metadata,
        tool_choice=_tool_choice_label(tool_choice),
    )

    logger.debug(
        "Translated to Responses API request",
        responses_model=target_model,
        instructions_length=len(instructions),
        tool_count=len(tools or []),
    )

    return responses_request, metadata


def _translate_with_litellm(request: AnthropicMessagesRequest) -> dict[str, Any]:
    lite_request = LiteAnthropicRequest(**request.model_dump())
    return LiteLLMAnthropicMessagesAdapter().translate_anthropic_to_openai(
        anthropic_message_request=lite_request
    )


def _extract_instructions(openai_messages: list[dict[str, Any]]) -> str:
    if any(msg.get("role") == "system" for msg in openai_messages):
        logger.debug(
            "Ignoring Anthropic system prompt to enforce Codex baseline instructions"
        )
    return DEFAULT_CODEX_PROMPT


def _convert_messages(openai_messages: list[dict[str, Any]]) -> list[ResponsesInputMessage]:
    converted: list[ResponsesInputMessage] = []
    for message in openai_messages:
        role = message.get("role")
        if role == "system":
            continue

        role_value = role if role in {"developer", "user", "assistant"} else "user"
        content = message.get("content", "")
        text = _normalize_message_content(content)
        content_type = "output_text" if role_value == "assistant" else "input_text"

        converted.append(
            ResponsesInputMessage(
                type="message",
                role=role_value,
                content=[ResponsesInputTextContent(type=content_type, text=text)],
            )
        )
    return converted


def _normalize_message_content(content: Any) -> str:
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
            else:
                parts.append(json.dumps(item))
        return "\n\n".join(parts)
    return str(content)


def _coerce_tools(raw_tools: Any) -> list[ResponsesTool] | None:
    if not raw_tools:
        return None
    tools: list[ResponsesTool] = []
    for tool in raw_tools:
        if isinstance(tool, dict) and "function" in tool:
            function = tool.get("function") or {}
            tools.append(
                ResponsesTool.model_validate(
                    {
                        "type": "function",
                        "name": function.get("name"),
                        "description": function.get("description"),
                        "parameters": function.get("parameters", {}),
                    }
                )
            )
        else:
            tools.append(ResponsesTool.model_validate(tool))
    return tools


def _fallback_tool_choice(tool_choice: Any) -> str | dict[str, Any] | None:
    if not tool_choice:
        return None
    tool_type = getattr(tool_choice, "type", None)
    if tool_type == "auto":
        return "auto"
    if tool_type == "any":
        return "required"
    if tool_type == "tool":
        return {"type": "function", "function": {"name": tool_choice.name}}
    return None



def _normalize_tool_choice(tool_choice: Any) -> str | dict[str, Any] | None:
    if tool_choice is None:
        return None
    if isinstance(tool_choice, str):
        return tool_choice
    if isinstance(tool_choice, dict):
        choice_type = tool_choice.get("type")
        if choice_type in {"auto", "none", "required"}:
            return choice_type
        if choice_type == "function":
            return tool_choice
    return None


def _tool_choice_label(tool_choice: Any) -> str | None:
    if tool_choice is None:
        return None
    if isinstance(tool_choice, str):
        return tool_choice
    if isinstance(tool_choice, dict):
        return "specific"
    return None
