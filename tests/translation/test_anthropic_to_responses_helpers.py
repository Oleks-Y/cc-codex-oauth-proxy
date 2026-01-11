from cc_codex_oauth_proxy.schemas.anthropic import (
    AnthropicToolChoiceAny,
    AnthropicToolChoiceAuto,
    AnthropicToolChoiceTool,
)
from cc_codex_oauth_proxy.translation.anthropic_to_responses import (
    _coerce_tools,
    _convert_messages,
    _fallback_tool_choice,
    _normalize_message_content,
    _normalize_tool_choice,
)


def test_normalize_message_content_mixed_parts() -> None:
    content = [
        {"type": "text", "text": "Hello"},
        {"type": "image", "source": {"type": "url", "url": "https://example.com"}},
    ]

    normalized = _normalize_message_content(content)

    assert normalized.startswith("Hello")
    assert '"type": "image"' in normalized
    assert "\n\n" in normalized


def test_convert_messages_skips_system_and_maps_roles() -> None:
    openai_messages = [
        {"role": "system", "content": "ignore"},
        {"role": "assistant", "content": "Hi"},
        {"role": "user", "content": "Yo"},
        {"role": "tool", "content": "fallback"},
    ]

    converted = _convert_messages(openai_messages)

    assert len(converted) == 3
    assert converted[0].role == "assistant"
    assert converted[0].content[0].type == "output_text"
    assert converted[1].role == "user"
    assert converted[2].role == "user"


def test_fallback_tool_choice_from_anthropic_types() -> None:
    assert _fallback_tool_choice(AnthropicToolChoiceAuto(type="auto")) == "auto"
    assert _fallback_tool_choice(AnthropicToolChoiceAny(type="any")) == "required"
    assert _fallback_tool_choice(AnthropicToolChoiceTool(type="tool", name="read")) == {
        "type": "function",
        "function": {"name": "read"},
    }


def test_normalize_tool_choice_accepts_supported_values() -> None:
    choice = {"type": "function", "function": {"name": "read"}}

    assert _normalize_tool_choice("auto") == "auto"
    assert _normalize_tool_choice(choice) == choice
    assert _normalize_tool_choice({"type": "any"}) is None


def test_coerce_tools_flattens_function_wrappers() -> None:
    raw_tools = [
        {
            "function": {
                "name": "read_file",
                "description": "Read file",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                },
            }
        }
    ]

    tools = _coerce_tools(raw_tools)

    assert tools is not None
    assert tools[0].type == "function"
    assert tools[0].name == "read_file"
    assert tools[0].parameters["properties"]["path"]["type"] == "string"
