# 09 — API Contracts

## 1. The Internal Normalised Format

Every provider must produce / consume this shape regardless of the wire protocol:

### Inbound to a provider (request)

```python
await provider.complete(
    messages: list[dict],             # OpenAI-style: [{"role":"system|user|assistant","content":"…"}]
    model: str,                       # Bare model name; provider may strip/remap
    max_tokens: int = 2048,
    temperature: float = 0.2,
    response_format: dict | None = None,   # {"type":"json_object"} when JSON desired; widely ignored
    **kwargs,
) -> CompletionResult
```

### Outbound from a provider (response)

```python
@dataclass
class CompletionResult:
    content: str                      # Plain text (any JSON is embedded as a string)
    usage: TokenUsage                 # prompt_tokens, completion_tokens, total_tokens
    success: bool                     # False on HTTP error or empty content
    model: str                        # Echo of model used (post-remap)
    error: str | None = None          # Human-readable message on failure
    raw: dict | None = None           # Original provider payload (optional)
```

`TokenUsage` is a Pydantic / dataclass with `prompt_tokens: int`, `completion_tokens: int`, `total_tokens: int`. Missing fields default to 0.

## 2. Provider-Level Wire Formats

### OpenAI / OpenAI-compatible (Groq, Gemini-shim, Mistral, OpenCode, OpenAI, OpenRouter)

**Request body** sent by `OpenAICompatProvider.complete`:
```json
{
  "model": "llama-3.3-70b-versatile",
  "messages": [
    {"role": "system", "content": "You are a planner agent…"},
    {"role": "user", "content": "Task goal: build a calculator…"}
  ],
  "max_tokens": 2048,
  "temperature": 0.2,
  "response_format": {"type": "json_object"}   // optional, ignored by most
}
```
Endpoint: `POST {base_url}/{completions_path}` (default `/chat/completions`; Cohere overrides to `/chat`).
Headers: `Authorization: Bearer <api_key>`, `Content-Type: application/json` (+ provider-specific extras).

**Response body**:
```json
{
  "id": "chatcmpl-…",
  "object": "chat.completion",
  "model": "llama-3.3-70b-versatile",
  "choices": [{
    "index": 0,
    "message": {"role":"assistant","content":"…"},
    "finish_reason": "stop"
  }],
  "usage": {"prompt_tokens":123,"completion_tokens":456,"total_tokens":579}
}
```

Parsed by `OpenAICompatProvider._parse_response`:
- `content = choices[0].message.content`
- `usage = {prompt,completion,total}_tokens`
- success if HTTP 2xx + `choices[0].message.content` non-empty.

### OpenRouter

Same as OpenAI-compatible, plus:
- Optional `transforms`, `route` body fields (not currently set).
- Response includes `cost: number` (USD, parsed by `openrouter.py:_parse_response`).
- Headers: `HTTP-Referer: <openrouter_app_name>`, `X-Title: <openrouter_app_name>`.
- `:free` model suffix permitted in `model` field.

### Cohere v2

Endpoint: `POST https://api.cohere.com/v2/chat`. Cohere actually accepts a partially OpenAI-compatible payload but **response format diverges**:
```json
{
  "id": "…",
  "message": {
    "role":"assistant",
    "content": [{"type":"text","text":"…"}]
  },
  "usage": {
    "tokens": {"input_tokens":123,"output_tokens":456}
  }
}
```
**Current code does NOT override `_parse_response`** — see KI-013.

### Gemini (via OpenAI-shim)

Uses `https://generativelanguage.googleapis.com/v1beta/openai/chat/completions`. Google maintains this proxy to translate between OpenAI's schema and Gemini's native protocol. Request/response identical to OpenAI's, with caveats:
- Some OpenAI fields (like `logit_bias`) silently dropped.
- `response_format` partially honoured.
- Native multimodal not exposed via this shim.

**Native Gemini** (`generativelanguage.googleapis.com/v1beta/models/<model>:generateContent`) uses a totally different schema:
```json
// Request
{
  "contents": [{"role":"user","parts":[{"text":"…"}]}],
  "generationConfig": {"maxOutputTokens":2048,"temperature":0.2}
}
// Response
{
  "candidates": [{
    "content": {"role":"model","parts":[{"text":"…"}]},
    "finishReason": "STOP"
  }],
  "usageMetadata": {"promptTokenCount":123,"candidatesTokenCount":456,"totalTokenCount":579}
}
```
**Not currently used** — RelayCoder talks to Google through the OpenAI shim.

### Anthropic Messages API (direct)

`POST https://api.anthropic.com/v1/messages`
Headers: `x-api-key: <key>`, `anthropic-version: 2023-06-01`.

**Request**:
```json
{
  "model": "claude-sonnet-4-20250514",
  "system": "You are a coder agent…",
  "messages": [
    {"role":"user","content":"…"},
    {"role":"assistant","content":"…"}
  ],
  "max_tokens": 4096,
  "temperature": 0.2
}
```
Note `system` is **top-level**, not in `messages`. `AnthropicProvider._convert_messages` extracts it.

**Response**:
```json
{
  "id": "msg_…",
  "type": "message",
  "role": "assistant",
  "model": "claude-sonnet-4-20250514",
  "content": [
    {"type":"text","text":"…"},
    {"type":"tool_use","id":"…","name":"…","input":{…}}
  ],
  "stop_reason": "end_turn",
  "usage": {"input_tokens":123,"output_tokens":456}
}
```
`AnthropicProvider._parse_response` walks `content[]` collecting `type=="text"` blocks and maps `input_tokens → prompt_tokens`, `output_tokens → completion_tokens`.

**No tool-call handling** — `tool_use` content blocks would be dropped by current parser.

## 3. Internal Agent Output Contracts

These are the *expected* LLM output shapes; no provider enforces them. Agents parse via regex/JSON and tolerate failure.

### PlannerAgent expected output
```json
{
  "plan_steps": ["Step 1 …", "Step 2 …", "Step 3 …"],
  "questions_for_user": ["Should it persist results?"],
  "next_action": "start_coding",
  "rationale": "…"
}
```
Fallback: numbered list `^\s*\d+\.\s+(.+)$` → `plan_steps`; `questions_for_user` lost.

### CoderAgent / DebuggerAgent expected output (Strategy 1)
```json
{
  "explanation": "Plain-English summary of changes",
  "patches": [
    {
      "filename": "app/routes.py",
      "search_text": "def index():\n    return \"Hello\"",
      "replace_text": "def index():\n    return render_template('calculator.html')"
    }
  ],
  "new_files": [
    {"filename": "app/static/script.js", "content": "// JS code…"}
  ]
}
```

### CoderAgent / DebuggerAgent fallback output (Strategy 2)
Either SEARCH/REPLACE blocks:
```
<<<<PATCH app/routes.py
<<<<SEARCH
def index():
    return "Hello"
====
def index():
    return render_template('calculator.html')
>>>>REPLACE
```
Or fenced full-file blocks:
````
```python app/static/script.js
// full file content
```
````

### ReviewerAgent expected output
```json
{
  "passed": true,
  "score": 85,
  "issues": ["JS class names don't match HTML IDs", "templates/ in wrong directory"],
  "security_flags": [],
  "recommendations": ["Add input validation"]
}
```
Fallback heuristic: `passed = "pass" in content.lower() and "fail" not in content.lower()` with `score=75`.

## 4. Tool-Calling Format (NOT IMPLEMENTED)

For reference if you add it. OpenAI / Groq / Anthropic all support tool-calling. The intended internal shape would be:

```python
tools = [
    {
        "type": "function",
        "function": {
            "name": "apply_patch",
            "description": "Edit a file via search/replace",
            "parameters": {
                "type": "object",
                "properties": {
                    "filename": {"type":"string"},
                    "search_text": {"type":"string"},
                    "replace_text": {"type":"string"},
                },
                "required": ["filename","search_text","replace_text"],
            },
        },
    },
    {"type":"function","function":{"name":"write_file","parameters":{...}}},
]
```
And the provider response would include `choices[0].message.tool_calls[]` (OpenAI) or `content[].type=="tool_use"` (Anthropic). Currently zero of this is wired.

## 5. Streaming (NOT IMPLEMENTED)

Reference for future. SSE format from OpenAI-compat:
```
data: {"id":"…","choices":[{"delta":{"content":"He"},"index":0}]}
data: {"id":"…","choices":[{"delta":{"content":"llo"},"index":0}]}
data: [DONE]
```
`OpenAICompatProvider.complete` currently sets no `stream:true`; all responses are buffered.

## 6. Error Handling Contracts

All providers must produce `CompletionResult(success=False, error=…)` rather than raising for these HTTP categories:

| HTTP status | Action |
|-------------|--------|
| 200 | Parse; success = (content non-empty) |
| 400 | Bad request; surface message in `error` |
| 401 | Auth failure; record_failure; do not retry |
| 402 | Out of credits (OpenRouter); record_failure; **do not retry on same key** |
| 403 | Forbidden; record_failure; do not retry |
| 404 | Wrong model alias; record_failure; do not retry (KI-008) |
| 429 | Rate-limited; parse `retry-after` (default 10s), sleep up to 30s, then retry |
| 5xx | Transient; retry with exponential backoff (`retry_delay * 2^attempt`, capped) |
| `httpx.RequestError` | Network failure; retry; record on final failure |

Retry budget: `max_retries=3` per request (`Settings.max_retries`, env `MAX_RETRIES`). On retry exhaustion the provider returns `success=False`; `ProviderManager.complete` moves to next candidate.

## 7. Internal State Contract — TaskState

`relaycoder/core/state.py`. The full schema (paraphrased):

```python
class TaskStatus(Enum): PENDING, PLANNING, IN_PROGRESS, HANDED_OFF, REVIEWING, COMPLETED, FAILED, PAUSED
class AgentRole(Enum): PLANNER, CODER, DEBUGGER, REVIEWER, SUMMARY
class HandoffReason(Enum): TOKEN_LIMIT, RATE_LIMIT, ERROR, EXPLICIT
class StepStatus(Enum): PENDING, IN_PROGRESS, COMPLETED, FAILED, SKIPPED

class TaskState(BaseModel):
    task_id: str = uuid.uuid4().hex[:12]
    session_id: str
    task_goal: str
    task_description: str = ""
    status: TaskStatus = TaskStatus.PENDING
    current_model: str = ""
    plan_steps: list[str] = []
    pending_tasks: list[str] = []
    completed_steps: list[StepResult] = []
    current_step: StepResult | None = None
    current_agent: AgentRole | None = None
    current_files: dict[str, str] = {}     # rel_path → SHA-256 hex prefix
    file_contents: dict[str, str] = {}      # rel_path → content (rarely populated)
    known_errors: list[ErrorRecord] = []
    agent_history: list[AgentHandoff] = []
    clarification_questions: list[str] = []
    user_answers: dict[str, str] = {}
    next_recommended_action: str | None = None
    started_at: datetime
    updated_at: datetime
    metadata: dict = {}

class StepResult(BaseModel):
    step_number: int = 0
    description: str
    status: StepStatus = StepStatus.PENDING
    agent_role: AgentRole | None = None
    output: str = ""
    files_created: list[str] = []
    files_modified: list[str] = []
    errors: list[str] = []
    token_usage: TokenUsageSnapshot | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None

class AgentResult(BaseModel):
    success: bool = False
    output: str = ""
    code_blocks: list[dict] = []
    plan_steps: list[str] = []
    questions_for_user: list[str] = []
    files_created: list[str] = []
    files_modified: list[str] = []
    errors: list[str] = []
    next_action: str | None = None
    handoff_needed: bool = False
    handoff_reason: HandoffReason | None = None
    token_usage: TokenUsageSnapshot | None = None

class AgentHandoff(BaseModel):
    from_agent: AgentRole
    to_agent: AgentRole
    reason: HandoffReason
    summary: str
    context_for_next: str
    timestamp: datetime
    token_usage: TokenUsageSnapshot | None = None
```

`TaskState` is serialised to JSON via `model_dump_json()` into `task_states.state_json` column.

## 8. SkillRegistry YAML Schema

`relaycoder/skills/<category>/skill.yaml`:

```yaml
name: backend_development
category: backend
description: Backend service patterns for Flask/Django/FastAPI
priority: 5
triggers:
  - flask
  - django
  - api
  - database
tags: [server, http, sql]
agent_prompts:
  coder: |
    For Flask apps, place templates in <package>/templates/ and static files in <package>/static/.
    Always declare requirements.txt with pinned versions.
  reviewer: |
    Check that templates and static files are resolvable from the configured Flask root.
workflow:
  - Define route handlers in routes.py
  - Place templates in app/templates/
  - Place static assets in app/static/
validation_criteria:
  - app starts without error
  - routes respond with expected status
tools: []
```

`SkillRegistry._load_skill_file` parses YAML (PyYAML preferred; JSON fallback; brittle regex fallback for missing PyYAML).

## 9. CLI Output Contract

`relaycoder run` exit codes:
- `0` — task ran (regardless of reviewer verdict; see KI-001).
- `1` — fatal Python exception during run.
- `130` — KeyboardInterrupt.

`relaycoder status <sid>` returns JSON-ish to stdout via Rich panel; exits 1 if session not found.

`relaycoder providers` exits 0 unconditionally.

## 10. Log Schema

Each log line (JSON-Lines) carries at minimum:
- `timestamp` (ISO 8601 UTC)
- `level` (debug|info|warning|error|critical)
- `logger` (named after the module emitting)
- `event` (short snake_case identifier — the primary grep target)
- Arbitrary extras passed as kwargs to the structlog call

There is **no schema enforcement** for the extras. New events can be added freely; consumers must be lenient.
