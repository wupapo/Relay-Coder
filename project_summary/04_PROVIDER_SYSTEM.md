# 04 — Provider System

## 1. Provider Roster

| # | Provider | Priority | Module | Key env var | Base URL | Native API? | Status |
|---|----------|---------:|--------|-------------|----------|-------------|--------|
| 1 | **Groq** | 1 | `groq.py` | `GROQ_API_KEY` | `https://api.groq.com/openai/v1` | OpenAI-compat (LPU inference) | Working; aggressive rate limits |
| 2 | **Gemini** | 2 | `gemini.py` | `GEMINI_API_KEY` | `https://generativelanguage.googleapis.com/v1beta/openai` | OpenAI-compat shim | Rate-limited within seconds on free tier |
| 3 | **Mistral** | 3 | `mistral.py` | `MISTRAL_API_KEY` | `https://codestral.mistral.ai/v1` | OpenAI-compat | **Key currently INVALID in `.env`** |
| 4 | **Cohere** | 4 | `cohere.py` | `COHERE_API_KEY` | `https://api.cohere.com/v2` | OpenAI-compat-ish (custom `/chat` path) | Endpoint reachable; response-format compatibility unverified |
| 5 | **Anthropic** | 5 | `anthropic.py` | `ANTHROPIC_API_KEY` | `https://api.anthropic.com` | **Native Messages API** (not OpenAI-compat) | Not configured in `.env` |
| 6 | **OpenAI** | 6 | `openai_compat.py` (direct use) | `OPENAI_API_KEY` | `https://api.openai.com/v1` | OpenAI native | Not configured |
| 90 | **OpenRouter** | 90 | `openrouter.py` | `OPENROUTER_API_KEYS` (comma-separated) | `https://openrouter.ai/api/v1` | OpenAI-compat aggregator | **HTTP 402 — credits exhausted** |
| 95 | **OpenCode (MiniMax)** | 95 | `opencode.py` | `OPENCODE_API_KEY` | `https://api.minimax.io/v1` | OpenAI-compat shim → `MiniMax-M2.5` native names | Configured |

Provider registration occurs in `relaycoder/core/relay_manager.py:56` (`_build_provider_manager`). A provider is only registered if its API key is non-empty in `Settings`.

## 2. Class Hierarchy

```
                    LLMProvider (ABC, providers/base.py:106)
                    │  complete()  health_check()  supports_model()
                    │  get_available_models()  close()
                    │  is_enabled  is_available  health (ProviderHealth)
                    │
        ┌───────────┴────────────────────────────────────────┐
        │                                                    │
OpenAICompatProvider (providers/openai_compat.py:35)    AnthropicProvider
        │  shared HTTP (httpx.AsyncClient),                  │  reimplements complete()
        │  retry + exponential backoff,                      │  _convert_messages (system → top-level)
        │  rate-limit parsing (retry-after header),          │  _parse_response (content[].type == "text")
        │  optional completions_path override,               │
        │  _build_headers, _parse_response                   │
        │                                                    │
   ┌────┼──────┬───────┬──────┬──────────┬────────────┐
   ▼    ▼      ▼       ▼      ▼          ▼            ▼
  Groq Gemini Mistral Cohere OpenAI(*) OpenRouter   OpenCode
                                       (multi-key,  (model
                                        rotation)    name remap)

(*) OpenAI uses OpenAICompatProvider directly via instantiation in _build_provider_manager.
```

## 3. Provider Interface

```python
class LLMProvider(ABC):
    name: str
    display_name: str
    supported_models: list[str]
    health: ProviderHealth
    is_enabled: bool
    is_available: bool   # respects health status + cooldown timer

    async def complete(
        self,
        messages: list[dict],         # OpenAI message format
        model: str,
        max_tokens: int = 2048,
        temperature: float = 0.2,
        response_format: dict | None = None,
        **kwargs,
    ) -> CompletionResult: ...

    async def health_check(self) -> bool: ...
    def supports_model(self, model: str) -> bool: ...
    def get_available_models(self) -> list[str]: ...
    async def close(self) -> None: ...
```

`CompletionResult` (in `providers/base.py` or close to it):
```python
@dataclass
class CompletionResult:
    content: str
    usage: TokenUsage            # prompt_tokens, completion_tokens, total_tokens
    success: bool
    model: str
    error: str | None = None
    raw: dict | None = None
```

## 4. ProviderManager — Multi-Provider Dispatch

`providers/provider_manager.py:complete()`:

```
ProviderManager.complete(messages, model, …)
   ├── candidates = _get_providers_for_request(model)
   │      For each registered provider (priority-sorted):
   │         skip if not is_enabled
   │         if supports_model(model):
   │            if is_available: append to candidates
   │            elif status == COOLDOWN:
   │               if cooldown expired (health.is_available is True): append to candidates
   │               else: skip
   │      return candidates + fallback   ← fallback list is currently always empty
   │
   ├── if not candidates: return CompletionResult(success=False, error="No providers available")
   │
   ├── for provider in candidates:
   │      try: result = await provider.complete(messages, model, …)
   │      if result.success: return result
   │      else: log "provider_failed_trying_next", continue
   │
   └── return last failed result
```

### Health & Cooldown Mechanics

`ProviderHealth` (`base.py:31`):
- `status ∈ {HEALTHY, DEGRADED, RATE_LIMITED, COOLDOWN, DISABLED, UNKNOWN}`
- `consecutive_failures: int`
- `cooldown_until: float` (Unix timestamp)
- `is_available` property: `False` if DISABLED or COOLDOWN with `time.time() < cooldown_until`; auto-resets COOLDOWN if timer expired.
- `record_failure(is_rate_limit=False)`: increments counters. After ≥5 consecutive failures → `COOLDOWN` for 60s. If rate-limit detected, status → `RATE_LIMITED`.
- `record_success()`: resets `consecutive_failures` to 0; promotes UNKNOWN/DEGRADED → HEALTHY.

## 5. ModelRouter — Role-Based Routing

`providers/model_router.py`. The router is **advisory** — it returns a `RoutingDecision(model, provider_hint, reason, complexity, fallback_models)`. `ProviderManager` then independently resolves which provider actually serves the model.

### `ROLE_PROVIDER_MAP` (lines 44–75) — paraphrased

| Role | Preferred Model | Provider Hint | Reason |
|------|------------------|----------------|--------|
| `PLANNER` | gemini-2.5-pro → llama-3.3-70b-versatile → command-a-03-2025 | gemini → groq → cohere | Reasoning, large context |
| `CODER` | codestral-latest → llama-3.3-70b-versatile → gemini-2.5-pro | mistral → groq → gemini | Code precision, 256K context |
| `DEBUGGER` | llama-3.3-70b-versatile → codestral-latest → gemini-2.5-flash-lite | groq → mistral → gemini | Speed, ultra-low latency |
| `REVIEWER` | gemini-2.5-flash-lite → command-r-08-2024 → llama-3.1-8b-instant | gemini → cohere → groq | Cheap, structured output |
| `SUMMARY` | command-r-08-2024 → gemini-2.5-flash-lite → llama-3.1-8b-instant | cohere → gemini → groq | Compression |

`route(role, task_description, complexity)` priority:
1. User override from env (`ROUTING_PLANNER` etc.).
2. Role-based selection — pick first available provider in the ROLE_PROVIDER_MAP for that role, skipping ones with ≥3 recorded failures.
3. Complexity-based fallback — `MODEL_TIERS[complexity]` for a tier.
4. Last resort — `_default_model` with `provider_hint="openrouter"`.

### Routing Decision Mismatch — The Quiet Failure

`route()` does **not** verify that any registered provider actually supports the chosen model. Common path:

- Router returns `model="codestral-latest", provider_hint="mistral"`.
- `Settings.mistral_api_key` is set but **invalid** (live observation).
- `ProviderManager.complete()`:
  - `MistralProvider.supports_model("codestral-latest")` → True.
  - `MistralProvider.complete(…)` → HTTP 401 "API key invalid" → `record_failure`.
  - Next candidate: `OpenRouterProvider.supports_model("codestral-latest")` → True (after model remap).
  - `OpenRouterProvider.complete(…)` → HTTP 404 (`mistralai/codestral-2501` no endpoints).
  - No more candidates.
- `CompletionResult(success=False, error="All providers failed…")` bubbles up.
- `BaseAgent.call_llm` iterates `fallback_models`: tries `llama-3.3-70b-versatile`.
- Provider chain: `GroqProvider.supports_model("llama-3.3-70b-versatile")` → True → success.
- **End result**: Coder, originally routed to Mistral Codestral, ends up answered by Groq Llama. The role-specialised model strategy degrades to "everyone gets llama-3.3-70b-versatile" — explaining why all four agents appear to be the "same agent."

## 6. Per-Provider Notes

### Groq (`providers/groq.py`)

- 5 supported models including `llama-3.3-70b-versatile`, `llama-3.1-8b-instant`, `meta-llama/llama-4-scout-17b-16e-instruct`.
- Uses bare model names (no prefix).
- **Rate limits (free tier)**: ~30 RPM, ~6000 TPM, ~14400 RPD. A single bad task can trip a multi-thousand-second cooldown (observed `Rate limited (2172.0s)` in `logs/relaycoder_06bce7671215.log`).

### Gemini (`providers/gemini.py`)

- Despite docstring claims, **uses Google's OpenAI-compat shim** (`/v1beta/openai`), not the native `generativelanguage.googleapis.com/v1beta/models/<model>:generateContent` endpoint.
- 4 supported models: `gemini-2.5-pro`, `gemini-2.5-flash`, `gemini-2.5-flash-lite`, `gemini-2.0-flash`.
- 1M-token context window (huge advantage for planner).
- **Free tier RPM ~10–15** depending on model. Trips within the first few requests on a non-trivial run.

### Mistral (`providers/mistral.py`)

- 3 supported models: `codestral-latest`, `codestral-2508`, `mistral-large-latest`.
- 256K context for Codestral.
- **`.env` key in repo is currently rejected with HTTP 401 "API key invalid."** Either expired or scoped wrong. This is the #1 thing to fix to restore role-specialised routing.

### Cohere (`providers/cohere.py`)

- 4 supported models: `command-a-03-2025`, `command-r-plus-08-2024`, `command-r-08-2024`, `command-r7b-12-2024`.
- **Custom `completions_path = "/chat"`** to match Cohere v2's `/v2/chat` endpoint (base_url already `/v2`).
- **Response parsing inherits the OpenAI format** from `OpenAICompatProvider._parse_response`. Cohere v2's actual response shape uses `message.content[0].text` (a list of content parts), not `choices[0].message.content`. If Cohere replies, parsing likely returns empty/failure silently. **Untested in the current configuration** — no log line shows Cohere being invoked. Needs verification.

### Anthropic (`providers/anthropic.py`)

- Reimplements `complete()` because Anthropic API differs structurally:
  - `system` is a top-level request field, not a message role.
  - Response is `content[]` (list of typed blocks: `text`, `tool_use`, etc.), not `choices[].message`.
  - Usage uses `input_tokens` / `output_tokens` (mapped to OpenAI names in `_parse_response`).
- `response_format` is accepted but **silently dropped** — Anthropic uses tool-call structured output, which isn't implemented here.
- Currently inactive (no `ANTHROPIC_API_KEY` in `.env`).

### OpenRouter (`providers/openrouter.py`)

- Multi-key rotation via `_APIKeyState` (per-key state: requests, rate-limit, disabled).
- Model name remapping: `llama-3.3-70b-versatile` → `meta-llama/llama-3.3-70b-instruct`, etc.
- **Auto-fallback model chain** after consecutive 429s: pops current model, tries next in `fallback_models`.
- Dry-run mode generates context-aware mock responses if no API keys provided.
- **Currently HTTP 402** with the configured key (`This request requires more credits, or fewer max_tokens.`).

### OpenCode / MiniMax (`providers/opencode.py`)

- 3 supported models: `minimax/minimax-m2.5:free`, `:m2.5-free`, `m2.5`.
- `_strip_model_prefix` maps to MiniMax-native name `MiniMax-M2.5`.
- Bottom of priority chain (95) — absolute last resort.

## 7. The Provider-Side `complete()` Path (OpenAI-Compat)

`providers/openai_compat.py:complete()` (lines 93–168) — the path most requests take:

```
async with httpx.AsyncClient(base_url=self.base_url, timeout=…) as client:
    payload = {
        "model": stripped_model_name,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    if response_format:
        payload["response_format"] = response_format

    completions_path = getattr(self, "completions_path", "/chat/completions")

    for attempt in range(max_retries):
        try:
            resp = await client.post(completions_path, json=payload, headers=self._build_headers())
            if resp.status_code == 429:
                # parse retry-after, sleep, retry
            if resp.status_code >= 400:
                # record failure, retry or break
            return _parse_response(resp.json())
        except httpx.RequestError as e:
            # network failure → retry with exponential backoff
```

## 8. Streaming, JSON Mode, Tool Calling — Status

| Capability | Plumbed? | Used? | Notes |
|------------|----------|-------|-------|
| **Streaming** | No | No | Agents await full response. |
| **JSON mode (`response_format`)** | Plumbed in `BaseAgent.call_llm` | Mostly dropped by providers | OpenAI-compat passes it through, but parsing always assumes plain text. |
| **Tool calling / function calling** | No | No | Agents prompt-engineer JSON. |
| **Vision / multimodal** | No | No | Text only. |
| **Embeddings** | No | No | No retrieval/vector layer. |

This is the single biggest architectural debt — see `12_FUTURE_ROADMAP.md` § "Provider redesign."

## 9. Free-Tier Reality (live observations)

From `logs/relaycoder_06bce7671215.log` and the live reproduction `reproX01`:

| Provider | Observed behaviour | Implication |
|----------|--------------------|-------------|
| Groq | Hit `Rate limited (2172.0s)` mid-task (36 min cooldown). Cooldown triggered after handful of requests because `max_tokens=6000` blows past per-minute TPM. | Lower `max_tokens`, throttle calls, or shard across models. |
| Gemini | `Retries exhausted: Rate limited (10.0s)` repeatedly. | Reduce planner concurrency; consider Gemini Flash-Lite for cheaper roles. |
| Mistral | `API key invalid` (HTTP 401) every attempt. | Rotate the `.env` key. |
| Cohere | Not invoked once in observed logs. Routing avoids it because no role currently routes to Cohere as primary, and fallbacks die before reaching it. | Need to verify Cohere v2 response parsing. |
| OpenRouter | `HTTP 402 "This request requires more credits"` every attempt. | Top up or remove from fallback chain. |
| MiniMax/OpenCode | Never invoked (priority 95). | Untested in this workload. |

**Net effect**: under current `.env`, only Groq llama-3.3-70b-versatile reliably answers. Every role degrades to that model, which has 128K context but is not specialised for any of {planning, coding, review}.

## 10. Provider Risks Going Forward

1. **Single-model convergence** (above).
2. **No tool-call abstraction** — Groq, OpenAI, Anthropic, OpenRouter all support tool calling; using it would eliminate the JSON-parsing regex bugs entirely.
3. **Cohere v2 parser drift** — `_parse_response` inherits OpenAI format; if/when Cohere is actually used, results will likely be empty content + accidental success=True path.
4. **Rate-limit storms** — `OpenRouterProvider` retries up to 8 times on `:free` models (one of which is `google/gemma-4-31b-it:free`). Successive 429s burn through retry budget quickly.
5. **Health resurrection timer** — a provider goes COOLDOWN for 60s. If the cooldown timer hasn't expired but the system has been idle 120s, the provider is still marked COOLDOWN until next request — leading to "available but treated as down" inconsistencies.
6. **Key masking incomplete** — `utils/logger.py` masking historically didn't cover Groq (`gsk_`) or Gemini (`AIzaSy`) formats. Verify before shipping logs anywhere.
7. **Model-to-provider mapping not enforced** — see `07_KNOWN_ISSUES.md`. Renaming a model in `ROLE_PROVIDER_MAP` without checking `supported_models` lists is a silent footgun.
