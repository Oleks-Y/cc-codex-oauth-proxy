from __future__ import annotations

from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field


class ResponsesInputTextContent(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["input_text", "output_text"]
    text: str


class ResponsesInputMessage(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["message"]
    role: Literal["developer", "user", "assistant"]
    content: list[ResponsesInputTextContent]


class ResponsesOutputText(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["text"]
    text: str


class ResponsesFunctionCall(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["function_call"]
    id: str
    name: str
    arguments: dict[str, Any]


ResponsesOutputBlock = Annotated[
    Union[ResponsesOutputText, ResponsesFunctionCall],
    Field(discriminator="type"),
]


class ResponsesToolFunction(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    description: str | None = None
    parameters: dict[str, Any]


class ResponsesTool(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["function"]
    name: str | None = None
    description: str | None = None
    parameters: dict[str, Any] | None = None
    function: ResponsesToolFunction | None = None


class ResponsesToolChoiceFunction(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["function"]
    function: dict[str, str]


ResponsesToolChoice = Union[
    Literal["auto", "none", "required"],
    ResponsesToolChoiceFunction,
]


class ResponsesRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str
    instructions: str
    input: list[ResponsesInputMessage]
    tools: list[ResponsesTool] | None = None
    tool_choice: ResponsesToolChoice | None = None
    parallel_tool_calls: bool | None = None
    reasoning: dict[str, Any] | None = None
    store: bool | None = None
    stream: bool | None = None
    response_format: dict[str, Any] | None = None
    include: list[str] | None = None
    prompt_cache_key: str | None = None


class ResponsesUsage(BaseModel):
    model_config = ConfigDict(extra="allow")

    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class ResponsesResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    object: Literal["response"]
    created: int
    model: str
    output: list[ResponsesOutputBlock]
    usage: ResponsesUsage
    finish_reason: Literal["stop", "length", "tool_calls", "content_filter"] | None = None
    reasoning: dict[str, Any] | None = None


class ResponsesCreatedEvent(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["response.created"]
    response: dict[str, Any]
    sequence_number: int


class ResponsesOutputTextDeltaEvent(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["response.output_text.delta"]
    delta: str
    sequence_number: int


class ResponsesFunctionCallArgumentsDeltaEvent(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["response.function_call_arguments.delta"]
    id: str
    name: str
    delta: str
    sequence_number: int


class ResponsesCodeInterpreterCallCodeDeltaEvent(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["response.code_interpreter_call_code.delta"]
    delta: str
    sequence_number: int


class ResponsesCompletedEvent(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["response.completed"]
    response: dict[str, Any] | None = None
    sequence_number: int


class ResponsesErrorEvent(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["error"]
    error: dict[str, Any]


ResponsesStreamEvent = Annotated[
    Union[
        ResponsesCreatedEvent,
        ResponsesOutputTextDeltaEvent,
        ResponsesFunctionCallArgumentsDeltaEvent,
        ResponsesCodeInterpreterCallCodeDeltaEvent,
        ResponsesCompletedEvent,
        ResponsesErrorEvent,
    ],
    Field(discriminator="type"),
]
