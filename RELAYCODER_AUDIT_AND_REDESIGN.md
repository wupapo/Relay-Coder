# RelayCoder — Root-Cause Analysis & Architecture Redesign

**Author**: Principal AI infrastructure engineer review
**Date**: 2026-05-27
**Subject project**: RelayCoder at `/Users/user1/agentic_system/`
**Reference session**: `06bce7671215` (user-reported failure) + live reproduction `reproX01`
**Companion documentation**: `/project_summary/` (15-file compressed project intelligence — read alongside this)

---

## 0. TL;DR

**Verdict**: The root cause of RelayCoder's degraded behaviour is **E — all of the above**, with weighting:

| Cause | Weight | Why |
|-------|-------:|-----|
| **B — API/provider incompatibilities** | **40%** | 4 of 6 providers are effectively dead (Mistral key invalid, OpenRouter HTTP 402, Gemini rate-locked in seconds, Cohere v2 response-parsing unverified). Everything degrades to Groq Llama-3.3-70b for every role. |
| **A — Architecture/codebase problems** | **30%** | Regex-based code/patch parsing produces phantom files and `SyntaxError`-bearing patches; reviewer-output parser default-passes on malformed JSON; orchestrator silently overrides reviewer; multiple orphaned modules increase cognitive load. |
| **C — Orchestration failures** | **20%** | `MAX_REVIEW_RETRIES → accept-as-is` marks broken tasks COMPLETED; `_decide_next_action` does not gate on review verdict; debugger marks ALL unresolved errors fixed on any success. |
| **D — Memory/context problems** | **10%** | Coder's file-selection fallback loads arbitrary files; Reviewer reads full files instead of diffs; no semantic retrieval. |

The user-facing complaint *"only the Coder agent appeared active"* is **diagnostically misleading** — all four agents actually run, but they all converge on the same Groq model (because every other provider fails), so their outputs sound identical. The "Planner produced no questions / Reviewer produced no objections" feeling stems from `_parse_plan` silently dropping Grill-Me questions on JSON failure (KI-015) and `_parse_review` defaulting to `passed=True, score=75` on JSON failure (KI-002).

---

## 1. Evidence Base

### 1.1 What was generated

`relaycoder run "make a calculator on web using flask use html css and javascript made proper buttons that works" --session 06bce7671215`

Files produced in `workspace/session_06bce7671215/`:

```
.calculator {                                  ← phantom file (CSS rule as filename)
calculator_project/app/__init__.py
calculator_project/app/routes.py               ← returns "Hello, World!" (no calculator logic)
calculator_project/app/templates/base.html
calculator_project/app/templates/index.html    ← just an <h2> "Welcome to the Calculator!"
calculator_project/config.py
calculator_project/run.py                      ← imports config.Config that won't resolve
test_cross_browser.py                          ← Selenium tests for buttons that don't exist
test_calculator.py
test_responsive_design.py
```

Final CLI panel: **✅ COMPLETED** — 14 steps, 35,822 tokens, 9 files.

### 1.2 Live reproduction `reproX01` (2026-05-27)

Identical prompt, identical orchestration. Produced 8 files in `workspace/session_reproX01/`:

```
app/__init__.py
app/routes.py                                  ← contains: return render_template('calculator.html')from . import app
                                                 ↑ Python SyntaxError — patch concatenated without newline
app/static/script.js                           ← queries .number-button / .operator-button classes
                                                 that don't exist in the HTML; no equals handler
app/static/style.css
requirements.txt
run.py
templates/calculator.html                      ← in WRONG directory; Flask won't find it
test_calculator.py
```

Reviewer voted FAIL three times (issues=0/0/10, score=50/50/65) — orchestrator marked task COMPLETED anyway.

### 1.3 Log forensics (session 06bce7671215)

```
T+30.997s   Gemini rate-limited (10s cooldown)
T+31.501s   OpenRouter HTTP 402 (3× retry × 4s exponential backoff = 13s wasted)
T+38.638s   FALLBACK: gemini-2.5-pro → llama-3.3-70b-versatile (Groq) ← Planner
T+38.639s   plan_created steps=7 questions=3
T+55.580s   planning_done (after 17s of Grill Me input waiting / skipping)
T+57.108s   Mistral HTTP 401 API key invalid
T+57.108s   OpenRouter HTTP 404 mistralai/codestral-2501 no endpoints (3× retry)
T+66.390s   FALLBACK: codestral-latest → llama-3.3-70b-versatile (Groq) ← Coder
T+66.390s   structured_response_parsed patches=0 new_files=6
T+68.440s   file_written path=".calculator {" size=715      ← KI-003 phantom file
T+9 steps   Groq rate-limited Rate limited (2172.0s) — 36-minute cooldown
T+13 steps  reviewer × 3, all passed=False
T+13.5s    max_review_retries warning
T+13.5s    task_finished status=completed total_tokens=35822 writes_total=0
```

`writes_total=0, writes_skipped=0` despite 9 file writes — `WorkspaceTracker` is disconnected from `FileManager` (KI-009).

---

## 2. Root-Cause Analysis

### 2.1 Categorical Verdict — Answer to A/B/C/D/E

**E — all of the above.**

The system fails simultaneously at four layers:

```
   ┌─────────────────────────────────────────────────────────────────┐
   │ B — Provider/API layer (40% of failure)                         │
   │   Mistral key invalid → 401                                     │
   │   OpenRouter no credits → 402                                   │
   │   Gemini free-tier rate-locked in seconds                       │
   │   Cohere v2 response-format inheritance unverified              │
   │   → ALL roles converge on Groq Llama-3.3-70b                    │
   └──────────────────────────┬──────────────────────────────────────┘
                              ▼
   ┌─────────────────────────────────────────────────────────────────┐
   │ A — Architecture / parsing layer (30% of failure)               │
   │   Regex-based code extraction → phantom files                   │
   │   Regex-based patch application → SyntaxError concatenation     │
   │   Reviewer parser defaults to PASS on JSON parse failure        │
   │   No JSON-mode / tool-call enforcement at provider level        │
   └──────────────────────────┬──────────────────────────────────────┘
                              ▼
   ┌─────────────────────────────────────────────────────────────────┐
   │ C — Orchestration layer (20% of failure)                        │
   │   MAX_REVIEW_RETRIES → accept-as-is silently completes broken   │
   │   Debugger marks ALL errors resolved on ANY success             │
   │   _decide_next_action doesn't gate on review verdict            │
   │   _next_model rotates blindly into models nobody can serve      │
   └──────────────────────────┬──────────────────────────────────────┘
                              ▼
   ┌─────────────────────────────────────────────────────────────────┐
   │ D — Memory / context layer (10% of failure)                     │
   │   Coder._select_relevant_files loads arbitrary file as fallback │
   │   Reviewer reads full files, not diffs                          │
   │   No semantic retrieval; no AST-based file graph                │
   │   EngineeringMemory provides text-only context                  │
   └─────────────────────────────────────────────────────────────────┘
```

### 2.2 The Failure Cascade — Why "Only Coder Appears Active"

The user's intuition that "only Coder works" reflects **four overlapping signals**, none of which is literally "Planner/Debugger/Reviewer were skipped":

1. **Single-model convergence (KI-005).** With Mistral 401, OpenRouter 402, Gemini rate-locked, Cohere unused, **every role lands on Groq llama-3.3-70b-versatile**. The four agents speak in the same model's voice. The user sees "one model is doing everything" and interprets it as "only one agent."

2. **Planner silently drops Grill-Me questions on JSON parse failure (KI-015).** `_parse_plan` fallback regex extracts plan steps from a numbered list but **does not** scrape questions in the fallback branch. The CLI shows plan steps but no clarifying questions → feels like Planning was minimal.

3. **Reviewer default-passes on JSON parse failure (KI-002).** When the reviewer's LLM output is malformed JSON, the heuristic fallback returns `passed=True, score=75` if the text contains "pass." Reviewer feels invisible because its negative feedback never reaches the user.

4. **Orchestrator silently completes broken tasks (KI-001).** `MAX_REVIEW_RETRIES (=2)` exceeded → `state.status = TaskStatus.COMPLETED` "Accept as-is" — but logged only as a `warning`, not surfaced in the CLI summary. User sees ✅ COMPLETED.

The aggregate experience: "Coder generated files, no questions were asked, no objections were raised, task succeeded — but the code doesn't work." Exactly what a system that **runs every agent but discards three of their outputs** would look like.

### 2.3 Per-Subsystem Root Causes

#### 2.3.1 Provider integration failures (B — 40%)

| Provider | Root cause | Evidence |
|----------|-----------|----------|
| Mistral | `MISTRAL_API_KEY` in `.env` returns HTTP 401 every attempt. Expired or wrong scopes. | `logs/relaycoder_06bce7671215.log:39` |
| OpenRouter | Free credits exhausted; every request → HTTP 402. | `logs/relaycoder_06bce7671215.log:21–27` |
| Gemini | Free-tier RPM ~10–15; planner trips within seconds. | `logs/relaycoder_06bce7671215.log:20` |
| Cohere | Response-format inheritance from `OpenAICompatProvider` doesn't match Cohere v2's `message.content[0].text` shape. Untested in production — never invoked in observed logs. | `relaycoder/providers/cohere.py` lacks `_parse_response` override |
| Groq | Healthy — until rate-limited (`Rate limited (2172.0s)` = 36 min) mid-task. | `logs/relaycoder_06bce7671215.log:96, 103` |

**Underlying architectural cause**: `ModelRouter.route()` does not check `ProviderManager` health before returning a routing decision. It returns "Codestral via Mistral," ProviderManager tries Mistral → 401, falls back through OpenRouter → 404, ends up on Groq with a wrong-role model.

#### 2.3.2 Architecture / parsing weaknesses (A — 30%)

| Defect | Component | Effect |
|--------|-----------|--------|
| `extract_code_blocks` regex too permissive on filename capture | `agents/base.py` | Phantom files like `.calculator {` (CSS rule as filename) (KI-003) |
| `apply_patch` doesn't normalise boundary newlines | `workspace/file_manager.py` | `return X)from Y import Z` Python SyntaxError (KI-004) |
| `_parse_review` defaults to `passed=True/False with score=75/50` on JSON parse failure | `agents/reviewer.py` | Silent fail-open at the parser level (KI-002) |
| No JSON-mode enforcement | `providers/openai_compat.py` | `response_format` is plumbed but mostly dropped; agents rely on prompt-only JSON (KI-016) |
| `extract_patches` regex requires exact `<<<<PATCH/SEARCH/====/>>>>REPLACE` format | `agents/base.py` | Weaker models break the format → silent zero-patch result |
| Strategy-1 → Strategy-2 fallback masks failures | `agents/coder.py, debugger.py` | Even when both strategies fail, agent returns `success=True` with empty files |

#### 2.3.3 Orchestration failures (C — 20%)

| Defect | Location | Effect |
|--------|----------|--------|
| `MAX_REVIEW_RETRIES → accept-as-is` | `relay_manager.py:514–516` | Marks broken tasks `COMPLETED` (KI-001) |
| `_decide_next_action` decides only by "are there pending tasks?" | `relay_manager.py:874` | Once the planner's plan_steps are exhausted, the loop reviews even if quality is bad; no escalation path |
| Debugger marks ALL unresolved errors resolved on ANY success | `relay_manager.py:731–735` | Coarse-grained resolution silently drops real bugs (KI-012) |
| `_perform_handoff` always sets `to_agent=CODER` | `relay_manager.py:833` | Handoff logs are noise (KI-023) |
| `_next_model` rotates among `[default, fallback, budget]` blindly | `relay_manager.py:326–342` | Can rotate INTO a provider that's down (KI-028) |
| No task-level timeout | `relay_manager._run_loop` | Tasks can spin 50 steps × ~30s = 25 minutes without user awareness (KI-025) |

#### 2.3.4 Memory / context weaknesses (D — 10%)

| Defect | Location | Effect |
|--------|----------|--------|
| `_select_relevant_files` arbitrary first-file fallback | `agents/coder.py:241–264, ~line 269` | Wrong files included in prompt (KI-006) |
| Reviewer reads full files, not diffs | `agents/reviewer.py:117–153` | Token waste; truncated mid-function (KI-007) |
| No semantic retrieval | (everywhere) | Multi-file projects degrade |
| No file-relationship graph | `ProjectMapper` is defined but unwired | EngineeringMemory `file_relationships` always empty (KI-030) |

---

## 3. Generated Calculator Project — Architectural Critique

### 3.1 What the system produced vs. what a production-quality output looks like

**RelayCoder produced** (session 06bce7671215):

```
calculator_project/
├── app/
│   ├── __init__.py    # creates Flask app, imports routes
│   ├── routes.py      # returns "Hello, World!" — NO CALCULATOR LOGIC
│   └── templates/
│       ├── base.html  # tiny stub template
│       └── index.html # just a <h2> "Welcome to the Calculator!"
├── config.py          # one-class Config(DEBUG=True)
└── run.py             # from app import app; from config import Config; app.run()
+ test_calculator.py            # Selenium tests for buttons that don't exist
+ test_cross_browser.py
+ test_responsive_design.py
+ .calculator {                 # ← phantom file
```

**What a production-quality output looks like**:

```
calculator/
├── app/
│   ├── __init__.py       # create_app() factory, blueprint registration, config loading
│   ├── routes.py         # GET / renders calculator.html; POST /calc accepts {expr}, returns {result}
│   ├── templates/
│   │   ├── base.html     # head/body/nav scaffolding
│   │   └── calculator.html  # full button grid (0-9, +-*/, =, C, ., backspace)
│   └── static/
│       ├── style.css     # grid layout, button styling, mobile-responsive
│       └── script.js     # button event handlers, expression evaluation, error display
├── tests/
│   ├── test_routes.py    # pytest + requests against test client
│   └── test_evaluator.py # unit tests for backend evaluator
├── requirements.txt      # pinned versions
├── README.md             # how to run, test
└── .gitignore
```

### 3.2 What's architecturally wrong with RelayCoder's output

| Defect | Severity |
|--------|----------|
| `routes.py` is `return "Hello, World!"` — completely ignores the calculator goal | CRITICAL |
| No JS to handle button clicks → calculator is non-functional | CRITICAL |
| No CSS / minimal CSS → cannot be styled |  HIGH |
| `test_calculator.py` uses Selenium and assumes UI elements (`button[@value='2']`) that don't exist in `index.html` | CRITICAL |
| `run.py` imports `from app import app` and `from config import Config` — but the package layout means `config` resolves only if PYTHONPATH includes `calculator_project/`; running from elsewhere breaks | HIGH |
| Phantom file `.calculator {` includes CSS that's never referenced | MED |
| No `requirements.txt` listing Flask + Selenium versions | MED |
| No `if __name__` guard in `routes.py`; no error handling; no input validation | MED |

In the reproduction `reproX01`, several of these are partly addressed (real HTML buttons, real CSS, more substantial JS) — but new failures appeared:

- `app/routes.py` has a literal Python `SyntaxError` (KI-004: patch concatenation).
- `script.js` queries CSS classes that don't exist in the HTML.
- `script.js` has no `=` (equals) button handler — no result computation.
- `templates/` is at workspace root, not inside the Flask `app/` package → `TemplateNotFound` at runtime.
- `app/__init__.py` doesn't register a `/calculator` blueprint correctly.

### 3.3 Indicators of orchestration degradation visible in the output

| Indicator | What it tells us about orchestration |
|-----------|--------------------------------------|
| Phantom `.calculator {` file | Code-block extractor regex is unsafe (KI-003) |
| `routes.py` returns "Hello, World!" but tests expect calculator | Step-1 Coder produced boilerplate, subsequent steps never amended it; Reviewer's "issues" were ignored by orchestrator (KI-001) |
| Selenium tests reference UI not in HTML | Test-generation step ran in isolation, with no awareness of what HTML was already written (KI-006 — wrong files in context) |
| `templates/` at root vs inside `app/` | No Flask convention knowledge; `backend_development` skill isn't injecting framework-aware constraints |
| Empty `script.js` then patched to 1067 bytes | Coder split file creation across multiple turns wastefully (KI-010) |
| `writes_total=0` final summary | Telemetry disconnected (KI-009) — operators can't measure efficiency |

---

## 4. Architecture Redesign (Sustainable, Production-Grade)

> Goal: same product idea (multi-agent autonomous coder, free-tier-first), refactored so every failure surfaces, every provider is interchangeable, and quality is verifiable.

### 4.1 Layered architecture (proposed)

```
┌─────────────────────────────────────────────────────────────────────────────┐
│ INTERFACE LAYER                                                             │
│   • CLI (click)                                                             │
│   • HTTP API (FastAPI)  ── new, for multi-session multiplexing               │
│   • Web UI (Textual/React)  ── future                                       │
└────────────────────────┬────────────────────────────────────────────────────┘
                         │
┌────────────────────────▼────────────────────────────────────────────────────┐
│ ORCHESTRATION LAYER (per session)                                            │
│   • Session                                                                  │
│       ├── State machine (Planner → Coder/Debugger ↔ Reviewer → Completed)   │
│       ├── Decision engine (DAG-aware, not linear queue)                      │
│       ├── Budget guard (tokens, wall-clock, retry caps)                      │
│       └── Health-aware router                                                │
│   • Handoff manager                                                          │
│       ├── Triggered by: token threshold, retry exhaustion, role-degradation │
│       └── Always checkpoints, never overrides reviewer                      │
└────────────────────────┬────────────────────────────────────────────────────┘
                         │
┌────────────────────────▼────────────────────────────────────────────────────┐
│ AGENT LAYER                                                                  │
│   • Pluggable agents (entry_points)                                          │
│   • Each agent: SystemPrompt + ToolSchema + ResultValidator                  │
│   • All I/O via TOOL CALLS (apply_patch, write_file, read_file, ask_user)   │
│   • No regex parsing                                                         │
│   • Built-in: planner, coder, debugger, reviewer                            │
│   • Optional: security_reviewer, accessibility_auditor, perf_profiler       │
└────────────────────────┬────────────────────────────────────────────────────┘
                         │
┌────────────────────────▼────────────────────────────────────────────────────┐
│ PROVIDER LAYER                                                               │
│   • Universal LLM interface with first-class:                                │
│       - Structured output (Pydantic schema → JSON mode or tool call)         │
│       - Tool calling                                                         │
│       - Streaming (optional)                                                 │
│       - Vision / multimodal (optional)                                       │
│   • Per-provider adapters (Groq, Gemini, Mistral, Cohere, Anthropic, OpenAI)│
│   • Health gating in router                                                  │
│   • Cost / latency / quality scoring per (provider, model, role)            │
└────────────────────────┬────────────────────────────────────────────────────┘
                         │
┌────────────────────────▼────────────────────────────────────────────────────┐
│ INFRASTRUCTURE LAYER                                                         │
│   • Workspace (per session, sandboxed executor: Docker/gVisor)               │
│   • Persistence (Postgres or SQLite + migrations)                            │
│   • Vector store (sqlite-vec / lancedb) for semantic retrieval               │
│   • Telemetry (structlog + Prometheus + OTEL)                                │
│   • Secrets management (mounted secrets, no .env in repo)                   │
└─────────────────────────────────────────────────────────────────────────────┘
```

### 4.2 Module map (proposed package layout)

```
relaycoder/
├── interfaces/
│   ├── cli.py               # click commands
│   └── api.py               # FastAPI app (future)
├── orchestration/
│   ├── session.py           # Session lifecycle, state machine
│   ├── decision.py          # _decide_next_action equivalent (now DAG-aware)
│   ├── handoff.py           # Token / health / retry handoff triggers
│   ├── budget.py            # token + time guards
│   └── router.py            # health-aware ModelRouter
├── agents/
│   ├── base.py              # BaseAgent — schema validation, tool execution
│   ├── planner.py           # planner agent
│   ├── coder.py
│   ├── debugger.py
│   ├── reviewer.py
│   ├── tools/
│   │   ├── apply_patch.py   # Pydantic-validated tool
│   │   ├── write_file.py
│   │   ├── read_file.py
│   │   ├── run_command.py
│   │   └── ask_user.py
│   └── schemas.py           # Pydantic models for every agent output
├── providers/
│   ├── base.py              # abstract LLMProvider + capabilities (json_mode, tools, streaming)
│   ├── adapters/
│   │   ├── openai_compat.py
│   │   ├── anthropic.py
│   │   ├── groq.py
│   │   ├── gemini.py        # native API (not OpenAI shim)
│   │   ├── mistral.py
│   │   ├── cohere.py        # v2-correct response parsing
│   │   ├── openrouter.py
│   │   └── opencode.py
│   ├── manager.py           # ProviderManager with health gating
│   └── scoring.py           # per-(provider, model, role) score table
├── memory/
│   ├── store.py             # abstract store
│   ├── sqlite_store.py
│   ├── postgres_store.py    # new
│   └── migrations/          # numbered .sql or .py migrations
├── intelligence/            # renamed engineering/
│   ├── project_state.py
│   ├── memory.py            # EngineeringMemory (per-session)
│   ├── retrieval/
│   │   ├── keyword.py       # baseline file selector
│   │   ├── graph.py         # ProjectMapper-based dependency graph
│   │   └── semantic.py      # vector retrieval
│   └── context_assembler.py
├── skills/
│   ├── registry.py
│   ├── loader.py
│   └── <cat>/skill.yaml
├── workspace/
│   ├── file_manager.py      # AST-aware patcher for Python via libcst
│   ├── checkpoint.py
│   ├── executor.py          # Docker-based sandbox
│   └── snapshot.py          # split from FileManager
├── telemetry/
│   ├── logger.py            # structlog with redaction
│   ├── metrics.py           # Prometheus client
│   └── tracing.py           # OpenTelemetry
└── utils/
    └── secrets.py           # secret scrubbing helpers
```

### 4.3 Critical design decisions

#### D1. Tool-calling everywhere
Every code-generating agent (Coder, Debugger) emits **tool calls**, not free text. Each tool is a Pydantic model + a Python function that executes deterministically.

```python
class ApplyPatchTool(BaseTool):
    name = "apply_patch"
    description = "Apply a search/replace patch to a file"
    args_schema = ApplyPatchArgs
    
    class ApplyPatchArgs(BaseModel):
        filename: str = Field(..., regex=r"^[A-Za-z0-9_/.-]+$")  # ← rejects ".calculator {"
        search_text: str
        replace_text: str
    
    async def execute(self, args: ApplyPatchArgs, ctx: ExecutionContext):
        # 1. read file
        # 2. apply patch
        # 3. validate (ast.parse for .py)
        # 4. atomic write
        # 5. return result with affected line range
```

This eliminates KI-002, KI-003, KI-004, KI-015, KI-016 in one stroke.

#### D2. Provider capability negotiation
```python
class ProviderCapabilities(BaseModel):
    json_mode: bool
    tool_calling: bool
    streaming: bool
    vision: bool
    max_context: int
    cost_per_1k_tokens: float

# at agent.execute time:
if not provider.capabilities.tool_calling:
    raise IncompatibleProviderError(...)
```
Router picks providers that support the agent's requirements. Eliminates KI-008.

#### D3. Reviewer is authoritative
Orchestrator may *re-request* review with explicit feedback, but never overrides. After N failures → `NEEDS_REWORK` state, non-zero exit code, CLI surfaces concrete issues. Eliminates KI-001.

#### D4. Per-error fix attribution
`DebuggerAgent` declares which errors it intended to fix; orchestrator marks only those resolved. Eliminates KI-012.

#### D5. Diff-based reviews
Reviewer prompt receives a unified diff + minimal surrounding context, not full files. Eliminates KI-007.

#### D6. Health-aware routing
`ModelRouter.route(role, complexity, provider_manager)` consults live health. Refuses to return a model whose only provider is COOLDOWN/DISABLED. Eliminates KI-005, KI-008.

#### D7. Sandboxed execution
`ALLOW_CODE_EXECUTION=false` default. Real execution requires Docker:
```yaml
docker run --rm --network=none --cpus=1 --memory=512m \
  -v <workspace>:/work:ro -w /work python:3.11-slim python <script>
```
Eliminates KI-019.

#### D8. Telemetry reconciliation
Every `FileManager.write_file` and `apply_patch` calls `metrics.record_write(rel_path, was_skipped)`. Final task summary shows true counts. Eliminates KI-009.

#### D9. DAG-aware planner
Planner returns:
```python
class PlanStep(BaseModel):
    id: str
    description: str
    depends_on: list[str] = []      # IDs of prerequisite steps
    parallelisable: bool = False
```
Orchestrator can parallelise independent steps when concurrency is enabled.

#### D10. Budget guards
- `--budget-tokens N` (default 200K)
- `--max-runtime 600s` (default 10 min)
- Each agent invocation checks remaining budget; near-limit → handoff to cheaper model or halt.

### 4.4 Data flow (proposed)

```
                 ┌──────────────────────────────────────────────┐
                 │  Session (per task)                          │
                 │                                              │
   Request ─────►│    ┌──── Planner ───► PlanGraph             │
                 │    │       │                                  │
                 │    │       ▼                                  │
                 │    │  Decision Engine ──► next step / parallel│
                 │    │       │                                  │
                 │    │       ▼                                  │
                 │    │   Agent A (Coder)                        │
                 │    │     │   tools:                           │
                 │    │     │     apply_patch ───┐               │
                 │    │     │     write_file ───┤               │
                 │    │     │     read_file  ───┤── Workspace    │
                 │    │     │     run_command───┤   (sandboxed)  │
                 │    │     │     ask_user   ───┘                │
                 │    │     │                                    │
                 │    │     ▼                                    │
                 │    │  Health-aware Router                     │
                 │    │     │                                    │
                 │    │     ▼                                    │
                 │    │   Provider                               │
                 │    │     │                                    │
                 │    │     ▼ (tool-call response)               │
                 │    │   ToolExecutor (deterministic)           │
                 │    │     │                                    │
                 │    └─────┴──► State + EngineeringMemory       │
                 │                  │                            │
                 │                  ▼                            │
                 │           Vector + Graph Retrieval            │
                 │                  │                            │
                 │                  ▼                            │
                 │           Persistence (SQLite/Postgres)       │
                 │                  │                            │
                 │                  ▼                            │
                 │            Telemetry (metrics + traces)       │
                 │                                              │
                 └──────────────────────────────────────────────┘
```

### 4.5 Provider routing flow (proposed)

```
agent.execute(role=CODER, schema=CoderResponse)
   │
   ▼
ModelRouter.route(
    role=CODER,
    complexity=COMPLEX,
    required_caps={tool_calling: True, json_mode: True},
    provider_health=ProviderManager.health_snapshot(),
)
   │
   ▼ Routing decision: [Mistral codestral-latest, Groq llama-3.3-70b, Gemini 2.5 Pro]
   │ (filtered to providers that:
   │   - support the required model
   │   - are HEALTHY or recovering from short cooldown
   │   - support tool_calling)
   │
   ▼
ProviderManager.complete(messages, tools=[apply_patch, write_file, ask_user])
   │
   ▼ Walks candidates; per-provider:
   │   1. health check before sending (skip if degraded)
   │   2. POST request
   │   3. record latency, tokens, success
   │   4. update score
   │
   ▼ CompletionResult(tool_calls=[ApplyPatchToolCall(...), WriteFileToolCall(...)])
   │
   ▼
ToolExecutor.execute_all(tool_calls)
   │
   ▼ Returns list[ToolResult] with side effects already applied
```

### 4.6 Memory flow (proposed)

```
                            (per session)
                                │
   ┌────────────────────────────▼────────────────────────────┐
   │ Three retrieval tiers, fused by ContextAssembler        │
   │                                                          │
   │ Tier 1: KEYWORD (current behaviour, fixed)               │
   │   _select_relevant_files via TF-IDF over filename tokens │
   │                                                          │
   │ Tier 2: GRAPH (new, ProjectMapper finally wired)         │
   │   Pull dependees + dependents of explicitly-mentioned    │
   │   files via the AST import graph                         │
   │                                                          │
   │ Tier 3: SEMANTIC (new, sqlite-vec)                       │
   │   Embed each file chunk at write time                    │
   │   Vector search the step description against chunks      │
   │                                                          │
   │ Fusion: union → rank by combined score → cap at budget   │
   └─────────────────────────────────────────────────────────┘
```

### 4.7 Debugging flow (proposed)

```
   1. structlog with bind_contextvars(session_id, task_id) at session start
   2. Per agent: span (OTEL) start
   3. Per provider request: span + tracking of (model, tokens, latency, status)
   4. Per file write: metrics counter (success / skipped / blocked)
   5. Per review: metrics counter (passed / failed / needs_rework / accept_as_is)
   6. Per task: final metrics push (duration, tokens, cost, single_model_convergence_ratio)
   7. Logs piped to: structured local file + optional aggregator (Loki/Vector)
   8. CLI subcommand: relaycoder doctor (pings each provider, prints diagnostic)
   9. CLI subcommand: relaycoder explain <session_id> (replays the decision log)
```

---

## 5. Multi-Agent Workflow Redesign

### 5.1 Why current orchestration breaks down

| Current behaviour | Problem |
|-------------------|---------|
| Linear `pending_tasks` list popped FIFO | No way to parallelise; no way to retry just one step |
| Decision based on "are there pending tasks?" | Reviewer's failure can be ignored if there are no pending tasks AND no errors |
| Single `_run_loop` for all phases | Hard to plug in new agents; hard to test isolation |
| Handoffs only on token threshold | No handoff on persistent failure; no escalation to a stronger model |

### 5.2 Proposed orchestration

```
   PlanGraph                         (DAG of PlanSteps with depends_on)
        │
        ▼
   Decision Engine
        │
        ▼ list of ready steps (no unmet deps)
        │
        ▼ for each ready step:
            ▼
        Agent dispatcher
            │
            ├─► Coder agent ──► tool calls ──► applied to workspace
            │       │
            │       └─► returns StepResult{success, errors_introduced[], files_touched[]}
            │
            ├─► (parallel) Debugger if there are unresolved errors
            │
            └─► After N steps OR end-of-graph:
                Reviewer agent
                   ├─► passed:  COMPLETED
                   ├─► failed:  emit ConcreteIssues[] → orchestrator re-plans
                   │             (Planner re-invoked with issues; new sub-graph)
                   │             retry budget per-step (e.g. 3)
                   └─► budget exhausted: NEEDS_REWORK, exit non-zero
```

### 5.3 Why this fixes "only Coder appears active"

1. **Health-aware routing** ensures each role gets its specialised model when possible. If Coder must demote, the orchestrator surfaces it.
2. **Reviewer authoritative** means failed reviews always reach the user.
3. **Planner re-invocation** with concrete reviewer feedback means the system can iterate on weak outputs instead of accept-as-is.
4. **Per-error fix attribution** means Debugger's contribution is visible — "fixed 2 of 3 errors" not "marked everything resolved."

---

## 6. Free-Tier Optimisation Strategy

### 6.1 Provider allocation strategy (proposed)

| Role | Primary | Secondary | Tertiary | Reason |
|------|---------|-----------|----------|--------|
| **Planner** | Gemini 2.5 Pro | Cohere Command-R+ | Groq Llama-3.3-70b | Reasoning + huge context |
| **Coder** | Mistral Codestral | Groq Llama-3.3-70b | Gemini 2.5 Pro | Code precision |
| **Debugger** | Groq Llama-3.3-70b | Mistral Codestral | Cohere Command-R | Speed |
| **Reviewer** | Cohere Command-R | Gemini Flash-Lite | Groq Llama-8b | Structured output cheap |
| **Summary** | Cohere Command-R | Gemini Flash-Lite | Groq Llama-8b | Compression |
| **Embeddings** | Cohere embed-v4 | Gemini embedding-001 | (no free fallback) | NEW — needed for semantic retrieval |

**Key changes from current:**
- Cohere finally has a real role (Reviewer + Summary + Embeddings) once `_parse_response` is fixed.
- Reviewer demoted from Gemini Flash-Lite (rate-limited) to Cohere Command-R as primary.
- Embeddings added as a new role.

### 6.2 Free-tier budget per session (target)

| Role | Avg tokens (current) | Avg tokens (target after diff-review + tool calls) |
|------|---------------------:|---------------------------------------------------:|
| Planner | 4K | 3K |
| Coder × 5 steps | 20K | 12K (tool calls reduce prose) |
| Debugger × 3 | 10K | 6K |
| Reviewer × 2 | 8K | 3K (diff only) |
| **Total** | **~42K** | **~24K** |

### 6.3 Failover strategy

```
PROVIDER outage decision tree:
  Mistral 401 → log MISTRAL_KEY_INVALID, demote globally for session
  Gemini 429 → exponential backoff up to 60s, then demote to Cohere/Groq
  OpenRouter 402 → log OPENROUTER_OUT_OF_CREDITS, remove from chain for session
  Cohere fails parse → log COHERE_RESPONSE_MISMATCH, demote, alert
  Groq 429 with long cooldown (>300s) → demote to Gemini Flash-Lite for session
  ALL primary providers down → fall back to OpenCode/MiniMax (last resort)
  ALL providers down → halt with PROVIDERS_DOWN exit code
```

### 6.4 Budget-conscious architecture

| Decision | Saving |
|----------|--------|
| Tool calls instead of regex parsing | ~30% reduction in JSON repair retries |
| Diff-based reviews | ~60% reduction in reviewer tokens |
| Semantic retrieval | ~40% reduction in coder context tokens (fewer irrelevant files) |
| Strict per-file `max_tokens` clamping | Prevents oversized prompts that trigger Groq TPM cooldowns |
| Caching of embedding vectors | Embeddings reused across sessions |

### 6.5 New API recommendations

| Capability | Need | Suggested provider |
|------------|------|-------------------|
| **Embeddings** | Semantic retrieval | Cohere `embed-v4` (free tier ~100 req/min) or Gemini `embedding-001` |
| **Sandbox executor** | Safe code execution | Local Docker (no API) OR Modal Labs / Replit serverless |
| **Long-context reasoning** | Repo-wide refactors | Gemini 2.5 Pro (already in chain) |
| **Cheap structured output for review** | High-volume reviews | Cohere Command-R7B (cheap, fast, JSON-mode) |
| **Optional premium fallback** | Critical sessions | Anthropic Claude Sonnet 4 (already plumbed; add a `--premium` flag) |

---

## 7. Permanent Compressed Intelligence System (Already Built)

This audit is accompanied by `/project_summary/` — 15 markdown files (~225 KB total) designed to be **the only files future AI sessions read** before working on RelayCoder.

### 7.1 Structure (recap)

| File | Purpose |
|------|---------|
| `SESSION_BOOT_PROMPT.md` | First file every future session reads. Explains how to navigate this folder. |
| `CRITICAL_FILES.md` | Minimum-viable list of source files to consult, organised by tier. |
| `00_PROJECT_OVERVIEW.md` | What RelayCoder is, what it does, current maturity. |
| `01_ARCHITECTURE.md` | Layered architecture, call graph, async model. |
| `02_REPOSITORY_MAP.md` | Per-file inventory with hot-line citations. |
| `03_AGENT_SYSTEM.md` | Roster, prompts, output schemas, lifecycle. |
| `04_PROVIDER_SYSTEM.md` | Provider matrix, routing, free-tier reality. |
| `05_EXECUTION_PIPELINE.md` | End-to-end request lifecycle with timing. |
| `06_MEMORY_SYSTEM.md` | Two memory systems explained; persistence schema. |
| `07_KNOWN_ISSUES.md` | Authoritative defect catalogue (KI-001 … KI-034). |
| `08_DEBUGGING_GUIDE.md` | Triage algorithm, log grep recipes, smoke tests. |
| `09_API_CONTRACTS.md` | Internal + per-provider wire formats. |
| `10_DEPENDENCIES.md` | Pinning strategy, risks, upgrades. |
| `11_ENVIRONMENT_SETUP.md` | Install, env vars, common failures. |
| `12_FUTURE_ROADMAP.md` | P0 → P3 fix plan. |

### 7.2 Future enhancements to project_summary

| Enhancement | Why |
|-------------|-----|
| Add `00_GLOSSARY.md` | "TaskState", "AgentRole", "RoutingDecision" definitions in one place |
| Add `13_DECISION_LOG.md` | Append-only log of major design decisions ("we deliberately chose X because Y") |
| Embed each file into a sqlite-vec index → enable RAG over project_summary itself | A future agent can semantically search for guidance |
| Cron a weekly `relaycoder audit` that updates `07_KNOWN_ISSUES.md` from telemetry | Self-maintaining defect catalogue |

### 7.3 How future agents will use it

```
1. Session start → read SESSION_BOOT_PROMPT.md  (≤10 KB)
2. Task type matches → read 1–2 relevant topic files (≤30 KB each)
3. Before touching source → check 07_KNOWN_ISSUES.md for that file
4. Read minimum source needed (per 02_REPOSITORY_MAP.md)
5. Make changes
6. (Optional) Update 07_KNOWN_ISSUES.md if a new defect surfaced
7. (Optional) Update 12_FUTURE_ROADMAP.md if scope changed
```

**Estimated token saving**: 70–80% vs reading the raw repository for a typical task.

---

## 8. Debugging Systems Design

See `/project_summary/08_DEBUGGING_GUIDE.md` for current state and recommendations. The proposed production-grade observability stack:

### 8.1 Structured logs (current state, with redaction hardening)
- `structlog` JSON Lines per session.
- `bind_contextvars(session_id, task_id)` at session start.
- Centralised redactor processor that handles **all** known API key formats (Groq, Gemini, Mistral, Cohere, Anthropic, OpenAI, OpenRouter, MiniMax).
- Output: local file + optional aggregator (Loki/Vector/Fluentd).

### 8.2 Metrics (Prometheus)

```
# Counters
relaycoder_tasks_total{status="completed|failed|needs_rework|crashed"}
relaycoder_review_accept_as_is_total
relaycoder_provider_requests_total{provider, status}
relaycoder_provider_errors_total{provider, status_code}
relaycoder_phantom_files_total
relaycoder_handoffs_total{reason}

# Gauges
relaycoder_active_sessions
relaycoder_provider_health{provider}    # 0=healthy, 1=degraded, 2=cooldown, 3=disabled
relaycoder_single_model_convergence_ratio

# Histograms
relaycoder_task_duration_seconds
relaycoder_task_tokens
relaycoder_step_duration_seconds{agent_role}
relaycoder_provider_latency_seconds{provider}
```

### 8.3 Distributed tracing (OpenTelemetry)
- Span per session.
- Span per agent execute.
- Span per provider HTTP request.
- Attributes: session_id, task_id, agent_role, model, provider, status, tokens.
- Export to Tempo / Jaeger / Honeycomb.

### 8.4 Crash analysis

```
relaycoder explain <session_id>
  Replays the decision log:
  - timeline of agent invocations
  - actual model used per agent
  - tool calls + their results
  - state transitions
  - reviewer verdict at each iteration
  Outputs: human-readable Markdown report.
```

### 8.5 Failure snapshots

On crash, automatically dump:
- Last 50 log lines
- Current TaskState JSON
- Last 3 LLM exchanges (prompt + response)
- Provider health snapshot
- Workspace file list + hashes

Stored at `data/crashes/<sid>_<timestamp>/`.

### 8.6 Provider diagnostics

```
relaycoder doctor
  For each configured provider:
    1. Validate key format
    2. Send 1-token ping
    3. Verify response structure
    4. Report latency
  Output: table with PASS/FAIL per provider
```

### 8.7 Token + latency tracking
Already in `TokenTracker`; add per-provider latency histograms and surface in `relaycoder providers` CLI.

---

## 9. Priority-Based Fix Plan

> Detailed plan with effort estimates. See `/project_summary/12_FUTURE_ROADMAP.md` for ordering rationale.

### 9.1 P0 — Stop the bleed (1–2 days each)

| # | Fix | Files touched | Effort |
|---|-----|---------------|--------|
| **P0.1** | Restore truthful task status (no more silent fail-open) | `relay_manager.py`, `state.py`, `main.py` | 1 day |
| **P0.2** | Enforce JSON output / tool-calling per provider | `agents/base.py`, all `providers/*.py`, new `agents/schemas.py` | 2 days |
| **P0.3** | Surface single-model convergence | `relay_manager.py`, `main.py` | 0.5 day |
| **P0.4** | Rotate dead provider keys + add `relaycoder doctor` | new `main.py:doctor` subcommand | 0.5 day |
| **P0.5** | Tighten patch application (AST validation pre-write) | `workspace/file_manager.py` | 1 day |

### 9.2 P1 — Reliability redesign (1–2 weeks total)

| # | Fix | Effort |
|---|-----|--------|
| P1.1 | Health-aware ModelRouter | 2 days |
| P1.2 | Diff-based Reviewer | 1 day |
| P1.3 | Per-error fix attribution | 1 day |
| P1.4 | Coder file-selection rewrite (TF-IDF, no arbitrary fallback) | 1 day |
| P1.5 | WorkspaceTracker write reconciliation | 0.5 day |
| P1.6 | Reviewer authoritative, orchestrator advisory | 1 day |
| P1.7 | `--budget-tokens` cap | 0.5 day |
| P1.8 | `--max-runtime` cap | 0.5 day |
| P1.9 | Complete provider key masking | 0.5 day |
| P1.10 | Delete or wire orphan modules | 1 day |

### 9.3 P2 — Production readiness (1–3 months)

| # | Fix | Effort |
|---|-----|--------|
| P2.1 | Docker sandbox executor | 1 week |
| P2.2 | Schema versioning + migrations | 3 days |
| P2.3 | Session-scoped EngineeringMemory | 2 days |
| P2.4 | Postgres backend (optional) | 1 week |
| P2.5 | Prometheus + OTEL telemetry | 1 week |
| P2.6 | Semantic retrieval (sqlite-vec / lancedb) | 1 week |
| P2.7 | Multi-session multiplexing | 2 weeks |
| P2.8 | Full tool-calling for all providers | 1 week |

### 9.4 P3 — New capabilities (long-term)

| # | Capability | Effort |
|---|-----------|--------|
| P3.1 | Cross-session memory reuse | 1 week |
| P3.2 | User-in-the-loop checkpoints | 2 weeks |
| P3.3 | Parallel agent execution (DAG planner finally wired) | 2 weeks |
| P3.4 | Pluggable agents via entry_points | 1 week |
| P3.5 | Hosted HTTP API mode | 2 weeks |

---

## 10. Critical Risks Going Forward

| Risk | Likelihood | Impact | Mitigation |
|------|-----------|--------|------------|
| Single-vendor outage cascades (e.g., Groq down) | HIGH | HIGH | Health-aware routing (P1.1) + diversified secondary providers |
| Provider free-tier rules change overnight | MED | MED | `relaycoder doctor` cron + alerting; document local-model fallback (Ollama/vLLM) |
| LLM outputs corrupt the workspace (regex parsing) | HIGH | HIGH | Tool-calling (P0.2) |
| Sandbox-less execution destroys host | LOW | CATASTROPHIC | Docker sandbox (P2.1) — and `ALLOW_CODE_EXECUTION=false` default immediately |
| Workspace fills with phantom files persisting across sessions | MED | LOW | Filename regex hardening (P0.5) |
| Reviewer never catches anything | HIGH | HIGH | JSON-mode + tool-calling (P0.2) + reviewer-authoritative (P0.1) |
| Token budget runaway | MED | MED | `--budget-tokens` (P1.7) |
| Long-running tasks deadlock | LOW | MED | `--max-runtime` (P1.8) |
| Schema drift breaks resume | MED | HIGH | Migrations (P2.2) |
| Multi-session race conditions | LOW (today) | HIGH (future) | Session-scoped state (P2.3, P2.7) |

---

## 11. Technical Debt Analysis

### 11.1 Orphan code (DELETE or WIRE)

| Module | LOC | Decision |
|--------|----:|----------|
| `core/openrouter_client.py` | 328 | **DELETE** (duplicate of `providers/openrouter.py`) |
| `core/task_queue.py` | ~140 | **WIRE** (use for DAG-aware planner in P3.3) or **DELETE** |
| `workspace/project_mapper.py` | 266 | **WIRE** (use for graph retrieval in P2.6) — recommended |
| `utils/crypto.py` | small | **DELETE** (unused; keys are plaintext in `.env`) |
| `venv/` (bare venv) | — | **DELETE** (the working venv is `.venv/`) |
| `debug_provider.py`, `debug_routing.py` | tiny | **MOVE** to `scripts/` or delete |
| `auidit.md`, `auidit1.md`, `version1.5.md` | — | **ARCHIVE** under `docs/history/` (superseded by `project_summary/`) |

### 11.2 Bloat hotspots

| File | LOC | Refactor suggestion |
|------|----:|---------------------|
| `core/relay_manager.py` | 944 | Split into `orchestration/{session, decision, handoff, planning, coding, debugging, reviewing}.py` |
| `providers/openrouter.py` | 437 | Split into `{key_rotation, retry, dry_run}.py` |
| `agents/base.py` | 378 | Extract `parsing/{code_blocks, patches, structured}.py` (or delete with tool-calling rewrite) |

### 11.3 Schema unversioning

`memory/sqlite_store.py` and `engineering/project_state.py` have no schema_version columns. Any field rename silently corrupts past sessions. P2.2.

### 11.4 Test coverage gaps

The components most likely to break (`agents/*`, `workspace/file_manager.py`, `providers/<each>.py`) have **no tests**. P0.5 / P1.4 should land with new tests.

### 11.5 Documentation drift

`README.md` claims "JSON-schema patching" and "diff-based reviews" — both partly false. Update after P0.2 and P1.2 land.

---

## 12. Repository Organization Recommendations

### 12.1 Top-level cleanup

```
agentic_system/
├── relaycoder/              # source (refactored per § 4.2)
├── tests/                   # expanded coverage
├── scripts/                 # debug_provider.py, debug_routing.py moved here
├── docs/
│   ├── history/             # auidit.md, auidit1.md, full_system_audit.md, version1.5.md
│   ├── RELAYCODER_AUDIT_AND_REDESIGN.md  # this file
│   └── adr/                 # Architecture Decision Records (new)
├── project_summary/         # AI-readable project intelligence (this audit's deliverable)
├── examples/                # demo prompts + expected outputs
├── requirements.txt         # pinned per § 10.5
├── pyproject.toml           # migrate from setup.py
├── README.md                # rewrite after P0/P1
├── .env.example             # template (committed); .env is .gitignore'd
└── .gitignore               # data/, logs/, workspace/, .venv/, venv/, .env
```

### 12.2 Branch/PR hygiene
- Conventional commits.
- Each P0 fix is one PR with: code change + test + update to `/project_summary/07_KNOWN_ISSUES.md` removing the resolved entry.
- Tagged releases (`v0.2.0` → `v0.3.0` after P0 batch).

### 12.3 CI (none today; add)
- Lint: ruff
- Type check: mypy (or pyright)
- Tests: pytest
- Smoke: `relaycoder run "say hi" --dry-run` must complete and produce a file
- Doc build: ensure `project_summary/MEMORY_INDEX.md` lists all files

### 12.4 Secrets

- Add `.env.example` with empty values.
- `.env` to `.gitignore`.
- Rotate any keys ever committed historically.
- Document mounting via Docker secrets or k8s ConfigMaps for production.

---

## 13. Sustainability Roadmap

### Short-term (this month)
- Land P0.1 → P0.5.
- Rotate dead provider keys.
- Deploy `relaycoder doctor` cron.

### Mid-term (this quarter)
- Land P1.1 → P1.10.
- Add CI.
- Migrate `auidit*.md` to `docs/history/`.

### Long-term (this year)
- Land P2.1 → P2.8.
- Multi-session multiplexing.
- Public-ready HTTP API (optional).

### Maintenance cadence
- Weekly: review `08_DEBUGGING_GUIDE.md` recipes against latest logs; update if any regression.
- Monthly: refresh `04_PROVIDER_SYSTEM.md` free-tier reality table.
- Quarterly: dependency bumps (pydantic, httpx); schema version check.

---

## 14. Stability Roadmap

| Stability gap | Fix | Result |
|---------------|-----|--------|
| Silent fail-open on review | P0.1 | Truthful exit codes |
| Phantom files | P0.5 | Workspace doesn't accumulate junk |
| Single-model convergence | P0.3 → P1.1 | Roles stay specialised |
| Patch concatenation SyntaxError | P0.2 + P0.5 | Generated Python parses |
| Reviewer toothless | P0.2 + P1.6 | Quality gate functional |
| Provider race-y health | P1.1 + P2.5 | Observability + correct gating |
| Schema drift on rename | P2.2 | Resume reliable across versions |
| Multi-session race | P2.3 + P2.7 | Concurrent workloads safe |

---

## 15. Production-Readiness Roadmap

| Production requirement | Status | Plan |
|------------------------|--------|------|
| Sandboxed execution | ❌ host execution by default | P2.1 (Docker) |
| Secret management | ⚠ `.env` in repo | `.env.example` + mounted secrets |
| Auth / RBAC | ❌ CLI only | P3.5 (HTTP API with auth) |
| Multi-tenancy | ❌ single user / session | P2.7 |
| Migrations | ❌ no schema versioning | P2.2 |
| Observability | ⚠ logs only | P2.5 (metrics + tracing) |
| Health checks | ❌ no liveness/readiness | Add `/health` endpoint in HTTP mode (P3.5) |
| Backups | ❌ none | Periodic snapshot of `data/relaycoder.db` |
| Audit logs | ⚠ partial (structlog) | Centralise + immutable storage |
| Cost guards | ❌ unlimited tokens | P1.7 |
| Time guards | ❌ unlimited runtime | P1.8 |
| Rate limiting (inbound) | ❌ N/A (CLI) | P3.5 (HTTP API) |

---

## 16. Immediate Fixes (one-week sprint)

A focused one-week sprint to land the user-visible improvements:

| Day | Fix | Visible result |
|-----|-----|----------------|
| **Mon** | P0.4 (rotate keys + `doctor` subcommand) | Provider config issues surface immediately |
| **Tue** | P0.1 (truthful status — `NEEDS_REWORK`) | Broken tasks no longer marked ✅ |
| **Wed–Thu** | P0.2 (tool-calling for Coder + Reviewer) | Phantom files + SyntaxError patches gone |
| **Fri** | P0.5 (AST validation pre-write) + P0.3 (convergence warning) | Calculator task produces parseable Python; user sees provider degradation in CLI |

End of week: rerun "make a calculator on web using flask…" — expectation: a calculator that **actually computes**, with `routes.py` returning the rendered template, `script.js` wiring buttons to a working evaluator, `templates/` in the correct directory, and either ✅ COMPLETED (legit) or ❌ NEEDS_REWORK (truthfully).

---

## 17. Long-Term Upgrades (quarter+)

| Quarter | Theme | Wins |
|---------|-------|------|
| Q2 | Reliability redesign (P1) | Health-aware routing, diff reviews, per-error attribution, write reconciliation |
| Q3 | Production readiness (P2.1–P2.5) | Sandbox, migrations, telemetry, retrieval |
| Q4 | Scalability (P2.6–P2.8) | Multi-session, full tool-calling everywhere, semantic retrieval |
| Following year | New capabilities (P3) | Cross-session memory, user-in-the-loop, parallel agents, hosted mode |

---

## 18. Closing Recommendations

1. **Treat the project_summary folder as the source of truth for AI sessions.** Every future change should update relevant files there *in the same PR* as the code change.

2. **Land P0.1 + P0.2 first.** Together they fix 80% of the observable quality issues. The rest is reliability/scalability polish.

3. **Stop accepting failed reviews silently.** This is the single most damaging behaviour — it lets every other bug accumulate without visibility.

4. **Adopt tool-calling.** Every primary provider supports it. It eliminates an entire class of regex-parsing failures and makes the system testable in a way the current architecture cannot be.

5. **Diversify provider health, not just provider count.** Six configured providers means nothing if four are dead. Add `relaycoder doctor` to CI; alert on convergence ratio.

6. **Stop calling the system "complete."** It's a **structural prototype**. Call it that on the README, set expectations, and ship to v1.0 only after P0+P1 land.

7. **Document architectural decisions as they're made.** Add `docs/adr/` (Architecture Decision Records) so the next person doesn't have to forensically reconstruct *why* the codebase looks the way it does (which is what this audit had to do).

8. **Delete orphan code.** Every orphan module is a future bug pretending to be alive.

9. **Add `.env.example` and put real `.env` in `.gitignore` immediately.** Real keys are in the repo today.

10. **Plan the redesign in 1-week increments, not big-bang.** P0 → P1 → P2 incrementally lands value at every step and avoids the trap that produced this audit: lots of subsystems half-built and not connected.

---

## Appendix A — Quick Reference Tables

### A.1 Provider failure matrix (today)

| Provider | Status | First step to fix |
|----------|--------|-------------------|
| Groq | Working but rate-locks long | Reduce `max_tokens` per call; use Llama-8b for cheap roles |
| Gemini | Rate-limits in seconds on free tier | Add proper retry/backoff; route only Planner (large context) |
| Mistral | HTTP 401 key invalid | Rotate `.env` key |
| Cohere | Untested response parsing | Add `_parse_response` override; smoke-test |
| OpenRouter | HTTP 402 no credits | Top up OR remove from chain |
| OpenCode | Untested | Smoke-test |

### A.2 Decision matrix — "What model for what role"

| Role | If everything works | If Mistral down | If Gemini down | If everything degraded |
|------|---------------------|-----------------|-----------------|------------------------|
| Planner | Gemini 2.5 Pro | Gemini 2.5 Pro | Cohere Command-R+ | Groq Llama-70b |
| Coder | Mistral Codestral | Groq Llama-70b | Mistral Codestral | Groq Llama-70b |
| Debugger | Groq Llama-70b | Groq Llama-70b | Groq Llama-70b | Groq Llama-8b |
| Reviewer | Cohere Command-R | Cohere Command-R | Cohere Command-R | Groq Llama-8b |

### A.3 Defect summary (full list in `/project_summary/07_KNOWN_ISSUES.md`)

- **34 catalogued defects** (KI-001 … KI-034).
- **5 CRITICAL** (KI-001 to KI-005) — cause visible quality failure.
- **14 HIGH** (KI-006 to KI-019) — silent data loss / wrong behaviour.
- **11 MEDIUM** (KI-020 to KI-030).
- **4 LOW** (KI-031 to KI-034).

### A.4 Effort summary

| Tier | Cumulative effort | Cumulative value |
|------|------------------:|-----------------:|
| P0 (5 fixes) | ~6 days | 80% of visible quality issues gone |
| P1 (10 fixes) | ~2 weeks | Reliability foundation in place |
| P2 (8 fixes) | ~6 weeks | Production-ready operations |
| P3 (5 capabilities) | ~6 weeks | New product surface |

---

**End of audit.** For implementation reference, see `/project_summary/12_FUTURE_ROADMAP.md`. For day-to-day debugging, see `/project_summary/08_DEBUGGING_GUIDE.md`. For per-file deep-dive, see `/project_summary/02_REPOSITORY_MAP.md`.
