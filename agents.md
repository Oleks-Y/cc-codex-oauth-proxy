# Agents Architecture

This document describes the architectural patterns and component interactions in the Claude Code → Codex OAuth Proxy.

## Overview

The proxy acts as a translation layer between Claude Code (which uses Anthropic's Messages API) and ChatGPT's Codex backend (which uses OpenAI's Responses API). It handles:

1. **Authentication** - OAuth token management with automatic refresh
2. **API Translation** - Bidirectional format conversion
3. **Request Routing** - Forwarding to appropriate backend
4. **Observability** - Structured logging and distributed tracing

## Component Architecture

```
┌─────────────┐
│ Claude Code │
└──────┬──────┘
       │ Anthropic Messages API
       │ POST /v1/messages
       ▼
┌─────────────────────────────────────────────┐
│           OAuth Proxy Server                │
│  ┌─────────────────────────────────────┐   │
│  │   1. Request Handler (app.py)       │   │
│  │      - Parse Anthropic request      │   │
│  │      - Validate with Pydantic       │   │
│  │      - Start OpenTelemetry span     │   │
│  └───────────────┬─────────────────────┘   │
│                  │                          │
│  ┌───────────────▼─────────────────────┐   │
│  │   2. Token Manager                  │   │
│  │      - Read ~/.codex/auth.json      │   │
│  │      - Validate JWT expiration      │   │
│  │      - Auto-refresh if needed       │   │
│  └───────────────┬─────────────────────┘   │
│                  │                          │
│  ┌───────────────▼─────────────────────┐   │
│  │   3. Request Translator             │   │
│  │      - Flatten conversation         │   │
│  │      - Map model names              │   │
│  │      - Translate tools/tool_choice  │   │
│  │      - Validate with Pydantic       │   │
│  └───────────────┬─────────────────────┘   │
│                  │                          │
│  ┌───────────────▼─────────────────────┐   │
│  │   4. Responses Client               │   │
│  │      - Send to Codex backend        │   │
│  │      - Handle HTTP errors           │   │
│  │      - Retry on 401 (token expired) │   │
│  └───────────────┬─────────────────────┘   │
│                  │                          │
│  ┌───────────────▼─────────────────────┐   │
│  │   5. Response Translator            │   │
│  │      - Map output → content blocks  │   │
│  │      - Convert function_call        │   │
│  │      - Map finish_reason            │   │
│  │      - Validate with Pydantic       │   │
│  └───────────────┬─────────────────────┘   │
│                  │                          │
│  ┌───────────────▼─────────────────────┐   │
│  │   6. Response Handler               │   │
│  │      - Return Anthropic response    │   │
│  │      - Log with structlog           │   │
│  │      - End OpenTelemetry span       │   │
│  └─────────────────────────────────────┘   │
└─────────────────────────────────────────────┘
       │ OpenAI Responses API
       │ POST /codex/responses
       ▼
┌──────────────────┐
│ ChatGPT Backend  │
│ (Codex API)      │
└──────────────────┘
```

## Core Agents

### 1. Request Handler (src/cc_codex_oauth_proxy/app.py)

**Responsibility:** Main entry point for all API requests.

**Key Functions:**
- Parse incoming HTTP requests
- Route to appropriate handler
- Orchestrate the request/response flow
- Handle errors and return appropriate status codes

**Flow:**
```python
async def handle_messages(request: Request) -> Response:
  1. Parse and validate Anthropic request (Pydantic)
  2. Get valid OAuth token (TokenManager)
  3. Translate request (RequestTranslator)
  4. Send to backend (ResponsesClient)
  5. Translate response (ResponseTranslator)
  6. Return Anthropic response
```

**Error Handling:**
- 401 → Trigger token refresh and retry once
- 429 → Return rate limit error to client
- 500 → Log error and return internal server error

### 2. Token Manager (src/cc_codex_oauth_proxy/auth/token_manager.py)

**Responsibility:** Manage OAuth tokens with automatic refresh.

**Key Features:**
- **Token Validation:** Decode JWT and check expiration
- **5-Minute Buffer:** Refresh tokens 5 minutes before expiry
- **In-Memory Cache:** 60-second TTL to avoid repeated file reads
- **Automatic Refresh:** Call OpenAI OAuth endpoint to get new token
- **Graceful Degradation:** Clear error messages if refresh fails

**Token Refresh Flow:**
```typescript
1. Detect token expired or expiring soon
2. Read refresh_token from ~/.codex/auth.json
3. POST https://auth.openai.com/oauth/token
   - grant_type: refresh_token
   - refresh_token: <token>
   - client_id: app_EMoamEEZ73f0CkXaXp7hrann
4. Receive new access_token, id_token, (optional) refresh_token
5. Update ~/.codex/auth.json
6. Update in-memory cache
7. Return new access_token
```

**Cache Strategy:**
- Cache auth.json contents for 60 seconds
- Invalidate on 401 error
- Re-read from disk if cache expired

### 3. Request Translator (src/cc_codex_oauth_proxy/translation/anthropic_to_responses.py)

**Responsibility:** Convert Anthropic Messages API format to OpenAI Responses API format.

**Key Transformations:**

#### A. Message Conversion (LiteLLM)
Anthropic messages are converted via LiteLLM's Anthropic adapter to OpenAI-style messages, then mapped to Responses API fields:
- `system` → `instructions`
- remaining messages → `input[]` message blocks

```json
// Input: Anthropic format
{
  "system": "You are helpful",
  "messages": [
    { "role": "user", "content": "What is 2+2?" },
    { "role": "assistant", "content": "It's 4." },
    { "role": "user", "content": "What about 3+3?" }
  ]
}

// Output: Responses format
{
  "instructions": "You are helpful",
  "input": [
    { "type": "message", "role": "user", "content": [{"type": "input_text", "text": "What is 2+2?"}] },
    { "type": "message", "role": "assistant", "content": [{"type": "input_text", "text": "It's 4."}] },
    { "type": "message", "role": "user", "content": [{"type": "input_text", "text": "What about 3+3?"}] }
  ]
}
```

#### B. Model Mapping
Configurable via CLI or environment:

```typescript
{
  'claude-3-5-sonnet-20241022': 'gpt-5.2-codex',
  'claude-3-5-haiku-20241022': 'gpt-5.1-codex-mini',
  'claude-sonnet-4-5-20250929': 'gpt-5.2-codex',
  'claude-haiku-4-5-20250929': 'gpt-5.1-codex-mini',
}
```

#### C. Tool Translation
Tools are mostly compatible, just rename `input_schema` → `parameters`:

```typescript
// Anthropic
{
  tools: [{
    name: "read_file",
    input_schema: { type: "object", properties: {...} }
  }]
}

// Responses API
{
  tools: [{
    type: "function",
    function: {
      name: "read_file",
      parameters: { type: "object", properties: {...} }
    }
  }]
}
```

#### D. Tool Choice Translation
```typescript
{ type: "auto" }    → "auto"
{ type: "any" }     → "required"
{ type: "tool", name: "x" } → { type: "function", function: { name: "x" } }
```

### 4. Responses Client (src/cc_codex_oauth_proxy/proxy/responses_client.py)

**Responsibility:** HTTP client for ChatGPT Codex backend.

**Key Features:**
- **OpenTelemetry Integration:** Wrap requests in spans
- **Error Classification:** Detect 401, 429, 5xx
- **Response Time Tracking:** Log request duration
- **Streaming Support:** Handle SSE (implemented in Phase 3)

**Request Headers:**
```typescript
{
  'Authorization': `Bearer ${accessToken}`,
  'Content-Type': 'application/json',
  'Accept': 'text/event-stream'  // For streaming
}
```

**Backend Endpoints:**
- ChatGPT OAuth: `https://chatgpt.com/backend-api/codex/responses`
- API Key: `https://api.openai.com/v1/responses`

### 5. Response Translator (src/cc_codex_oauth_proxy/translation/responses_to_anthropic.py)

**Responsibility:** Convert OpenAI Responses API format to Anthropic Messages API format.

**Key Transformations:**

#### A. Output to Content Blocks
```typescript
// Responses API
{
  output: [
    { type: "text", text: "Hello!" },
    { type: "function_call", id: "call_123", name: "read_file", arguments: {...} }
  ]
}

// Anthropic
{
  content: [
    { type: "text", text: "Hello!" },
    { type: "tool_use", id: "toolu_123", name: "read_file", input: {...} }
  ]
}
```

#### B. Finish Reason Mapping
```typescript
"stop"          → "end_turn"
"length"        → "max_tokens"
"tool_calls"    → "tool_use"
"content_filter" → "end_turn"
```

#### C. Usage Statistics
```typescript
{
  prompt_tokens: 10,
  completion_tokens: 5
}
→
{
  input_tokens: 10,
  output_tokens: 5
}
```

#### D. ID Format Conversion
```typescript
"resp_xyz789" → "msg_xyz789"
"call_abc123" → "toolu_abc123"
```

## Observability Agents

### Logging (src/cc_codex_oauth_proxy/observability/logger.py)

**Technology:** structlog (structured JSON logging)

**Features:**
- Context propagation (component, request_id)
- Log level filtering (trace, debug, info, warn, error)
- Sensitive data redaction (tokens show only last 8 chars)
- JSON output for easy parsing

**Usage:**
```python
import structlog

logger = structlog.get_logger().bind(component="my-component")
logger.info("Processing request", request_id="123", model="gpt-5.2-codex")
```

**Viewing Logs:**
```bash
LOG_LEVEL=debug uv run cc-codex-oauth-proxy
```

### Tracing (src/cc_codex_oauth_proxy/observability/tracing.py)

**Technology:** OpenTelemetry

**Features:**
- Distributed tracing across requests
- Span attributes (model, status_code, response_time_ms)
- Event recording (token_refresh, api_call)
- OTLP export to Jaeger/Grafana

**Usage:**
```python
from cc_codex_oauth_proxy.observability.tracing import with_span

async def handler():
    async def work(span):
        span.set_attribute("key", "value")
        # Do work

    await with_span("operation_name", work, {"service.name": "codex-api"})
```

**Setup:**
```bash
# Start Jaeger
docker run -d -p 4318:4318 -p 16686:16686 jaegertracing/all-in-one

# Run proxy with tracing
uv run cc-codex-oauth-proxy --otel-endpoint http://localhost:4318

# View traces
open http://localhost:16686
```

## Data Flow Examples

### Example 1: Simple Text Request

```
1. Claude Code sends:
   POST /v1/messages
   {
     "model": "claude-3-5-sonnet-20241022",
     "messages": [{"role": "user", "content": "Hello"}]
   }

2. Proxy validates with Pydantic ✓

3. Token Manager provides valid access_token

4. Request Translator creates:
   {
     "model": "gpt-5.2-codex",
     "instructions": "User: Hello"
   }

5. Responses Client sends to:
   POST https://chatgpt.com/backend-api/codex/responses

6. Codex responds:
   {
     "id": "resp_123",
     "output": [{"type": "text", "text": "Hi there!"}],
     "usage": {"prompt_tokens": 5, "completion_tokens": 3}
   }

7. Response Translator creates:
   {
     "id": "msg_123",
     "content": [{"type": "text", "text": "Hi there!"}],
     "usage": {"input_tokens": 5, "output_tokens": 3}
   }

8. Proxy returns to Claude Code ✓
```

### Example 2: Tool Use Request

```
1. Claude Code sends:
   {
     "model": "claude-3-5-sonnet-20241022",
     "messages": [{"role": "user", "content": "Read /test.txt"}],
     "tools": [{"name": "read_file", "input_schema": {...}}]
   }

2. Request Translator flattens and translates tools

3. Codex responds with function_call:
   {
     "output": [
       {"type": "text", "text": "Let me read that."},
       {"type": "function_call", "id": "call_1", "name": "read_file", "arguments": {"path": "/test.txt"}}
     ]
   }

4. Response Translator converts:
   {
     "content": [
       {"type": "text", "text": "Let me read that."},
       {"type": "tool_use", "id": "toolu_1", "name": "read_file", "input": {"path": "/test.txt"}}
     ]
   }

5. Claude Code executes tool and sends result back
```

### Example 3: Token Refresh

```
1. Request arrives, token is expired (checked via JWT decode)

2. Token Manager:
   - Reads refresh_token from ~/.codex/auth.json
   - POSTs to https://auth.openai.com/oauth/token
   - Receives new access_token
   - Updates ~/.codex/auth.json
   - Returns new token

3. Request proceeds with fresh token

4. If 401 occurs during request:
   - Invalidate cache
   - Trigger refresh
   - Retry request once
```

## Configuration Agents

### CLI Parser (src/cc_codex_oauth_proxy/cli.py)

**Priority Order:**
1. Defaults (lowest)
2. Environment variables
3. CLI arguments (highest)

**Key Arguments:**
- `--port <number>` - Server port
- `--host <string>` - Bind address
- `--model-mapping <key=value>` - Model mappings (repeatable)
- `--codex-config <path>` - Auth file location
- `--backend-url <url>` - Backend endpoint
- `--log-level <level>` - Logging verbosity
- `--otel-endpoint <url>` - Tracing endpoint

### Pydantic Schemas (src/cc_codex_oauth_proxy/schemas/)

**Purpose:** Runtime type validation and type inference

**Schema Files:**
- `anthropic.py` - Anthropic Messages API schemas
- `responses.py` - OpenAI Responses API schemas

**Usage:**
```typescript
import { AnthropicMessagesRequest } from './schemas/anthropic';

const parsed = AnthropicMessagesRequest.parse(requestBody);
// TypeScript now knows the exact type
// Runtime validation ensures data integrity
```

## Error Handling Strategy

### Classification

| Error Type | HTTP Status | Action |
|------------|-------------|--------|
| Invalid request | 400 | Return validation error |
| Token expired | 401 | Refresh token, retry once |
| Rate limited | 429 | Return rate limit error |
| Backend error | 500-599 | Log and return error |
| Network error | N/A | Log and return 500 |

### Retry Logic

Only retry on **401 (token expired)**:
1. Invalidate token cache
2. Refresh token
3. Retry request once
4. If still fails, return error

Do **NOT** retry on:
- 429 (rate limit) - would make it worse
- 5xx (backend error) - unlikely to succeed
- 400 (bad request) - permanent error

## Testing Strategy

### Unit Tests

**Coverage:**
- CLI argument parsing (82 tests)
- API translation (bidirectional)
- Token management (expiration, refresh)
- Pydantic schema validation

**Run tests:**
```bash
uv run pytest         # Run once
```

### Integration Tests

**Manual Testing:**
1. Start proxy: `uv run cc-codex-oauth-proxy`
2. Configure Claude Code: `export ANTHROPIC_BASE_URL=http://localhost:8082`
3. Test simple request: `claude "Hello"`
4. Test tool use: `claude "Read package.json"`
5. Test token refresh: Manually expire token, make request

## Security Considerations

### Token Protection
- Tokens stored in `~/.codex/auth.json` with 600 permissions
- Never log full tokens (only last 8 chars)
- Tokens cached in memory only (not persisted)

### Network Security
- Bind to `127.0.0.1` by default (localhost only)
- Use HTTPS for external endpoints
- Validate all inputs with Pydantic

### Data Privacy
- No request/response data persisted to disk
- Logs can be disabled or filtered
- Sensitive fields redacted in logs

## Performance Optimizations

### Token Caching
- In-memory cache with 60s TTL
- Avoids repeated file I/O
- Invalidates on error

### Connection Reuse
- httpx uses HTTP keep-alive by default
- Connection pooling automatic

### Lazy Loading
- OpenTelemetry initialized only if endpoint configured
- Tracing disabled if no endpoint

## Future Enhancements (Not Yet Implemented)

### Phase 2: Streaming Support
- SSE event parsing
- Event mapping (response.output_text.delta → content_block_delta)
- Real-time token streaming

### Phase 3: Advanced Tool Calling
- Streaming tool arguments
- Multi-turn tool conversations
- Parallel tool calls

### Phase 4: Production Features
- Rate limiting
- Request/response caching
- Metrics export (Prometheus)
- Health checks with detailed status

## Troubleshooting

### "Failed to read Codex auth"
- Check `~/.codex/auth.json` exists
- Run `codex login` to authenticate

### "Token refresh failed"
- Refresh token may be expired
- Re-run `codex login`

### "Model not found"
- Check model mapping configuration
- Verify subscription includes requested model

### Logs not appearing
- Set `ROARR_LOG=true`
- Check log level: `LOG_LEVEL=debug`

### Traces not appearing in Jaeger
- Verify Jaeger is running: `docker ps`
- Check endpoint: `--otel-endpoint http://localhost:4318`
- Ensure requests are being made

## Conclusion

This architecture provides a clean separation of concerns:
- **Authentication** isolated in TokenManager
- **Translation** separated from business logic
- **Observability** as cross-cutting concern
- **Configuration** centralized and hierarchical

Each agent/component has a single responsibility and can be tested independently. The data flow is unidirectional and easy to trace through logs and spans.
