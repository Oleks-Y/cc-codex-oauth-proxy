from cc_codex_oauth_proxy.schemas.responses import ResponsesResponse
from cc_codex_oauth_proxy.translation.responses_to_anthropic import (
    translate_responses_to_anthropic,
)


def test_translate_responses_text_and_tool() -> None:
    responses = ResponsesResponse(
        id="resp_123",
        object="response",
        created=1710000000,
        model="gpt-5.2-codex",
        output=[
            {"type": "text", "text": "Hello"},
            {
                "type": "function_call",
                "id": "call_1",
                "name": "read_file",
                "arguments": {"path": "/tmp/a.txt"},
            },
        ],
        usage={"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
        finish_reason="tool_calls",
    )

    anthropic, metadata = translate_responses_to_anthropic(
        responses,
        original_model="claude-3-5-sonnet-20241022",
    )

    assert anthropic.id == "msg_123"
    assert anthropic.model == "claude-3-5-sonnet-20241022"
    assert anthropic.stop_reason == "tool_use"
    assert anthropic.usage.input_tokens == 3
    assert anthropic.usage.output_tokens == 2
    assert anthropic.content[0].type == "text"
    assert anthropic.content[0].text == "Hello"
    assert anthropic.content[1].type == "tool_use"
    assert anthropic.content[1].id == "toolu_1"
    assert anthropic.content[1].name == "read_file"
    assert anthropic.content[1].input == {"path": "/tmp/a.txt"}
    assert metadata.has_function_calls is True
    assert metadata.content_block_count == 2
    assert metadata.function_calls == [
        {
            "id": "toolu_1",
            "name": "read_file",
            "arguments": {"path": "/tmp/a.txt"},
        }
    ]


def test_translate_responses_default_stop_reason() -> None:
    responses = ResponsesResponse(
        id="resp_999",
        object="response",
        created=1710000001,
        model="gpt-5.2-codex",
        output=[{"type": "text", "text": "Done"}],
        usage={"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        finish_reason=None,
    )

    anthropic, _metadata = translate_responses_to_anthropic(
        responses,
        original_model="claude-3-5-sonnet-20241022",
    )

    assert anthropic.stop_reason == "end_turn"


def test_translate_reasoning_summary_to_thinking_block() -> None:
    responses = ResponsesResponse(
        id="resp_555",
        object="response",
        created=1710000002,
        model="gpt-5.2-codex",
        output=[{"type": "text", "text": "Answer"}],
        usage={"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        finish_reason="stop",
        reasoning={"summary": "Short reasoning summary."},
    )

    anthropic, _metadata = translate_responses_to_anthropic(
        responses,
        original_model="claude-3-5-sonnet-20241022",
    )

    assert anthropic.content[0].type == "thinking"
    assert anthropic.content[0].thinking == "Short reasoning summary."
