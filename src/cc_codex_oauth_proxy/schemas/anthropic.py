from __future__ import annotations

from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field


class AnthropicTextBlock(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["text"]
    text: str


class AnthropicImageSourceBase64(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["base64"]
    media_type: str
    data: str


class AnthropicImageSourceUrl(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["url"]
    url: str


class AnthropicImageBlock(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["image"]
    source: Union[AnthropicImageSourceBase64, AnthropicImageSourceUrl]


class AnthropicToolUseBlock(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["tool_use"]
    id: str
    name: str
    input: dict[str, Any]


class AnthropicToolResultBlock(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["tool_result"]
    tool_use_id: str
    content: Union[str, list[Union[AnthropicTextBlock, AnthropicImageBlock]]]
    is_error: bool | None = None


class AnthropicThinkingBlock(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["thinking"]
    thinking: str | None = None


class AnthropicRedactedThinkingBlock(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["redacted_thinking"]
    data: str | None = None


AnthropicContentBlock = Annotated[
    Union[
        AnthropicTextBlock,
        AnthropicImageBlock,
        AnthropicToolUseBlock,
        AnthropicToolResultBlock,
        AnthropicThinkingBlock,
        AnthropicRedactedThinkingBlock,
    ],
    Field(discriminator="type"),
]


class AnthropicMessage(BaseModel):
    model_config = ConfigDict(extra="allow")

    role: Literal["user", "assistant"]
    content: Union[str, list[AnthropicContentBlock]]


class AnthropicTool(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    description: str | None = None
    input_schema: dict[str, Any]


class AnthropicToolChoiceAuto(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["auto"]


class AnthropicToolChoiceAny(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["any"]


class AnthropicToolChoiceTool(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["tool"]
    name: str


AnthropicToolChoice = Annotated[
    Union[AnthropicToolChoiceAuto, AnthropicToolChoiceAny, AnthropicToolChoiceTool],
    Field(discriminator="type"),
]


class AnthropicMessagesRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str
    messages: list[AnthropicMessage]
    system: str | list[AnthropicTextBlock] | None = None
    max_tokens: int | None = None
    temperature: float | None = None
    top_p: float | None = None
    top_k: int | None = None
    stop_sequences: list[str] | None = None
    stream: bool | None = None
    tools: list[AnthropicTool] | None = None
    tool_choice: AnthropicToolChoice | None = None
    metadata: dict[str, Any] | None = None


class AnthropicUsage(BaseModel):
    model_config = ConfigDict(extra="allow")

    input_tokens: int
    output_tokens: int


class AnthropicMessagesResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    type: Literal["message"]
    role: Literal["assistant"]
    content: list[AnthropicContentBlock]
    model: str
    stop_reason: Literal["end_turn", "max_tokens", "stop_sequence", "tool_use"] | None
    stop_sequence: str | None
    usage: AnthropicUsage


class AnthropicMessageStartEvent(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["message_start"]
    message: AnthropicMessagesResponse


class AnthropicContentBlockStartEvent(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["content_block_start"]
    index: int
    content_block: AnthropicContentBlock


class AnthropicContentBlockDeltaEvent(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["content_block_delta"]
    index: int
    delta: dict[str, Any]


class AnthropicContentBlockStopEvent(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["content_block_stop"]
    index: int


class AnthropicMessageDeltaEvent(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["message_delta"]
    delta: dict[str, Any]
    usage: dict[str, int]


class AnthropicMessageStopEvent(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["message_stop"]
