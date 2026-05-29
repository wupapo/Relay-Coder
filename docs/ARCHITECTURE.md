# 🏗️ RelayCoder — System Architecture

> Deep dive into how RelayCoder is built, end-to-end. For a high-level overview, see the [main README](../README.md). For per-file walkthroughs, see [`project_summary/01_ARCHITECTURE.md`](../project_summary/01_ARCHITECTURE.md) and [`project_summary/02_REPOSITORY_MAP.md`](../project_summary/02_REPOSITORY_MAP.md).

---

## 📑 Table of Contents

1. [System layers](#1-system-layers)
2. [Hybrid-mode architecture](#2-hybrid-mode-architecture)
3. [Standalone-mode architecture](#3-standalone-mode-architecture)
4. [Provider abstraction](#4-provider-abstraction)
5. [Routing & fallback algorithm](#5-routing--fallback-algorithm)
6. [Request lifecycle (hybrid)](#6-request-lifecycle-hybrid)
7. [Request lifecycle (standalone)](#7-request-lifecycle-standalone)
8. [Persistence schema](#8-persistence-schema)
9. [Workspace + checkpointing](#9-workspace--checkpointing)
10. [Failure isolation & circuit breaker](#10-failure-isolation--circuit-breaker)
11. [Telemetry & observability](#11-telemetry--observability)

---

## 1. System layers

RelayCoder is strictly layered — dependency arrows go downward only.

```mermaid
flowchart TB
    subgraph L1["1️⃣  Interface Layer"]
        CLI[relaycoder CLI<br/>main.py · click]
        PROXY_HTTP[Proxy HTTP server<br/>proxy/server.py · FastAPI]
    end

    subgraph L2["2️⃣  Orchestration Layer"]
        RM[RelayManager<br/>core/relay_manager.py]
        CTX[ContextAssembler<br/>core/context_assembler.py]
        TT[TokenTracker<br/>core/token_tracker.py]
        STATE[Pydantic state models<br/>core/state.py]
    end

    subgraph L3["3️⃣  Agent Layer"]
        BASE[BaseAgent<br/>agents/base.py]
        PA[PlannerAgent]
        CA[CoderAgent]
        DA[DebuggerAgent]
        RA[ReviewerAgent]
    end

    subgraph L4["4️⃣  Provider Layer"]
        PM[ProviderManager<br/>providers/provider_manager.py]
        MR[ModelRouter<br/>providers/model_router.py]
        OAI[OpenAICompatProvider<br/>providers/openai_compat.py]
        PROVS[11 provider subclasses]
    end

    subgraph L5["5️⃣  Memory + Skills Layer"]
        EM[EngineeringMemory<br/>engineering/memory_manager.py]
        WT[WorkspaceTracker<br/>engineering/workspace_tracker.py]
        SR[SkillRegistry + Loader<br/>skills/*]
        STORE[SQLite / Redis Store<br/>memory/*]
    end

    subgraph L6["6️⃣  Workspace Layer"]
        FM[FileManager<br/>workspace/file_manager.py]
        CM[CheckpointManager<br/>workspace/checkpoint.py]
        EX[CodeExecutor<br/>workspace/executor.py]
    end

    subgraph L7["7️⃣  Utils"]
        LOG[Structlog logger<br/>utils/logger.py]
        SAN[Input sanitizer<br/>utils/sanitizer.py]
    end

    CLI --> RM
    PROXY_HTTP --> PM
    RM --> PA & CA & DA & RA
    RM --> CTX
    RM --> EM & WT & SR & STORE
    RM --> FM & CM & EX
    PA & CA & DA & RA --> BASE
    BASE --> CTX & TT & PM
    PM --> OAI
    PM --> PROVS
    OAI --> PROVS
    PM --> MR
    BASE --> STATE
    CTX --> EM & SR
    CA & DA --> FM
    DA --> EX
    CM --> FM
    RM --> LOG
    PROXY_HTTP --> LOG

    style L1 fill:#1e293b,stroke:#3b82f6,color:#fff
    style L2 fill:#1e1b4b,stroke:#8b5cf6,color:#fff
    style L3 fill:#052e16,stroke:#22c55e,color:#fff
    style L4 fill:#422006,stroke:#f59e0b,color:#fff
    style L5 fill:#450a0a,stroke:#ef4444,color:#fff
    style L6 fill:#0c4a6e,stroke:#0ea5e9,color:#fff
    style L7 fill:#3f0a3f,stroke:#d946ef,color:#fff
```

**Key invariant:** `core/relay_manager.py` is the only module that imports across every other layer. Everything else stays in its lane.

---

## 2. Hybrid-mode architecture

When you run `./opencode_hybrid/start_hybrid.sh`:

```mermaid
flowchart TB
    USER[👤 User in terminal]

    subgraph PROC1["Process 1 — start_hybrid.sh launcher"]
        SH[bash script<br/>trap cleanup EXIT]
    end

    subgraph PROC2["Process 2 — RelayCoder proxy (background, pid in /tmp/relaycoder-proxy.pid)"]
        UV[uvicorn]
        FASTAPI[FastAPI app<br/>proxy/server.py]
        PM2[ProviderManager<br/>11 providers]
        UV --> FASTAPI --> PM2
    end

    subgraph PROC3["Process 3 — opencode.ai (Bun runtime)"]
        TUI[opencode TUI<br/>plan · build · review agents]
        SDK["@ai-sdk/openai-compatible<br/>provider adapter"]
        TUI --> SDK
    end

    subgraph CLOUD["Cloud providers"]
        GROQ[Groq]
        SAMBA[SambaNova]
        CEREB[Cerebras]
        GH[GitHub Models]
        ETC[· · ·]
    end

    USER --> SH
    SH -.starts.-> PROC2
    SH -->|verifies /health<br/>then launches| PROC3
    SDK -->|HTTPS POST<br/>localhost:8000/v1/chat/completions<br/>stream=true| FASTAPI
    PM2 -.->|primary| GROQ
    PM2 -.->|fallback 1| CEREB
    PM2 -.->|fallback 2| SAMBA
    PM2 -.->|fallback 3| GH
    PM2 -.->|· · ·| ETC
    GROQ -->|429 → fallback| CEREB
    CEREB -->|404 → fallback| SAMBA
    SAMBA -->|200 OK| PM2
    PM2 -->|SSE stream<br/>data: events| FASTAPI
    FASTAPI -->|SSE| SDK

    style PROC1 fill:#1e293b,color:#fff
    style PROC2 fill:#0c4a6e,color:#fff
    style PROC3 fill:#1e1b4b,color:#fff
    style CLOUD fill:#052e16,color:#fff
```

**Why this works well:**
- opencode owns the agent loop (plan/build/review) — battle-tested, uses real tool calls.
- RelayCoder owns the provider chain — battle-tested fallback, health tracking, key rotation.
- Each side sees the other as a simple HTTP endpoint. No tight coupling.
- If opencode adds a new feature, RelayCoder doesn't need to change. If we add a new provider, opencode doesn't need to know.

---

## 3. Standalone-mode architecture

When you run `relaycoder run "<task>"`:

```mermaid
flowchart TB
    USER[👤 User] --> CLI[relaycoder run CLI]
    CLI --> RM[RelayManager.__init__]
    RM --> SET[Settings.load → .env]
    RM --> BPM[_build_provider_manager<br/>register 11 providers if keys set]
    RM --> SR[SkillRegistry.discover<br/>load 8 YAML skills]
    RM --> EM[EngineeringMemory<br/>load per-session JSON]
    RM --> WT[WorkspaceTracker<br/>baseline workspace hashes]
    RM --> STORE[SQLiteStore<br/>open aiosqlite connection]
    RM --> AGENTS[_make_agents<br/>Planner · Coder · Debugger · Reviewer<br/>each with routed model]
    AGENTS --> LOOP[_run_loop]

    subgraph LOOP_BODY["_run_loop state machine (up to 50 steps)"]
        P[Phase 1: Planning] --> GM{Grill Me<br/>questions?}
        GM -->|yes| ASK[asyncio.to_thread input<br/>per question]
        GM -->|no| P2
        ASK --> P
        P2[Phase 2: Execute Loop] --> DEC{_decide_next_action}
        DEC -->|unresolved errors| DBG[Debug step]
        DEC -->|pending tasks| COD[Code step]
        DEC -->|files + completed| REV[Review step]
        DEC -->|nothing done| FAIL[FAILED]
        DEC -->|done| OK[COMPLETED]
        COD --> SAVE[save state + checkpoint every 3 steps]
        DBG --> SAVE
        REV --> RGAT{passed?}
        RGAT -->|yes| OK
        RGAT -->|no, <2 retries| DEC
        RGAT -->|no, ≥2 retries| OK_AS_IS[COMPLETED accept-as-is<br/>⚠ KI-001]
        SAVE --> DEC
    end

    LOOP --> LOOP_BODY
    LOOP_BODY --> CLEANUP[finally: close providers, store, save final state]

    style CLI fill:#1e293b,color:#fff
    style LOOP_BODY fill:#1e1b4b,color:#fff
    style OK fill:#14532d,color:#fff
    style OK_AS_IS fill:#7f1d1d,color:#fff
    style FAIL fill:#7f1d1d,color:#fff
```

⚠️ **KI-001 marked in red**: the `accept-as-is` branch is a documented bug (orchestrator overrides reviewer's veto). Mitigated by using hybrid mode instead.

---

## 4. Provider abstraction

All 11 providers behind one abstract interface, with mostly-shared HTTP transport:

```mermaid
classDiagram
    class LLMProvider {
        <<abstract>>
        +name: str
        +display_name: str
        +supported_models: list
        +health: ProviderHealth
        +is_enabled: bool
        +is_available: bool
        +complete(messages, model, max_tokens, ...) CompletionResult
        +health_check() bool
        +supports_model(model) bool
        +get_available_models() list
        +close()
    }

    class ProviderHealth {
        +status: ProviderStatus
        +consecutive_failures: int
        +cooldown_until: float
        +total_requests: int
        +total_errors: int
        +record_success(tokens)
        +record_failure(error, is_rate_limit)
    }

    class OpenAICompatProvider {
        +base_url: str
        +api_key: str
        +max_retries: int
        +completions_path: str
        +_get_client() httpx.AsyncClient
        +_build_headers() dict
        +_strip_model_prefix(model) str
        +complete(...) CompletionResult
        +_parse_response(data, model) CompletionResult
    }

    class AnthropicProvider {
        +_convert_messages() : extracts system field
        +_parse_response() : content[].type==text
    }

    LLMProvider --o ProviderHealth
    LLMProvider <|-- OpenAICompatProvider
    LLMProvider <|-- AnthropicProvider
    OpenAICompatProvider <|-- GroqProvider
    OpenAICompatProvider <|-- GeminiProvider
    OpenAICompatProvider <|-- MistralProvider
    OpenAICompatProvider <|-- CohereProvider
    OpenAICompatProvider <|-- CerebrasProvider
    OpenAICompatProvider <|-- SambaNovaProvider
    OpenAICompatProvider <|-- GitHubModelsProvider
    OpenAICompatProvider <|-- HuggingFaceProvider
    OpenAICompatProvider <|-- OllamaProvider
    OpenAICompatProvider <|-- OpenRouterProvider
    OpenAICompatProvider <|-- OpenCodeProvider
```

**Custom overrides per provider:**

| Provider | Overrides |
|----------|-----------|
| Groq | none (bare OpenAI-compat) |
| Gemini | uses Google's OpenAI shim endpoint |
| Mistral | none |
| **Cohere** | `_parse_response` for v2's `message.content[0].text` shape (KI-013 fix) |
| Cerebras | none |
| SambaNova | none |
| GitHub Models | none |
| HuggingFace | none |
| **Ollama** | `_build_headers` removes Authorization; `supports_model` is permissive |
| **OpenRouter** | multi-key rotation + per-model retry budget + dry-run mock |
| **OpenCode/MiniMax** | `_strip_model_prefix` maps to native names |
| **Anthropic** | reimplements `complete()` entirely (different request/response shape) |

---

## 5. Routing & fallback algorithm

```mermaid
flowchart TD
    REQ[Incoming request<br/>model + messages] --> SORT[Sort providers by priority<br/>1, 2, 3, ..., 95]
    SORT --> ITER{Iterate}
    ITER --> CHECK_ENABLED{is_enabled?}
    CHECK_ENABLED -->|no| ITER
    CHECK_ENABLED -->|yes| CHECK_SUPPORT{supports_model?}
    CHECK_SUPPORT -->|no| ITER
    CHECK_SUPPORT -->|yes| CHECK_HEALTH{is_available?}
    CHECK_HEALTH -->|cooldown expired| TRY
    CHECK_HEALTH -->|cooldown active| ITER
    CHECK_HEALTH -->|yes| TRY[Call provider.complete]
    TRY --> RESULT{result}
    RESULT -->|success| RETURN[Return CompletionResult]
    RESULT -->|401/402| RECORD_HARD[record_failure<br/>mark DISABLED for session]
    RESULT -->|429| RATE_LIMIT[parse retry-after<br/>sleep ≤30s<br/>retry up to max_retries]
    RESULT -->|404/400| RECORD_SOFT[record_failure<br/>may DEGRADE]
    RESULT -->|5xx / network| RECORD_RETRY[exponential backoff<br/>retry up to max_retries]
    RATE_LIMIT -->|still failing| RECORD_RATE[mark RATE_LIMITED<br/>then COOLDOWN]
    RECORD_HARD --> ITER
    RECORD_SOFT --> ITER
    RECORD_RETRY --> ITER
    RECORD_RATE --> ITER
    ITER -->|chain exhausted| FAIL[Return CompletionResult<br/>success=false<br/>error=All providers failed]
    FAIL --> HTTP502[Proxy: HTTP 502]
    RETURN --> HTTP200[Proxy: HTTP 200<br/>or SSE stream]

    style RETURN fill:#14532d,color:#fff
    style HTTP200 fill:#14532d,color:#fff
    style FAIL fill:#7f1d1d,color:#fff
    style HTTP502 fill:#7f1d1d,color:#fff
```

### Health state machine

```mermaid
stateDiagram-v2
    [*] --> UNKNOWN: provider registered
    UNKNOWN --> HEALTHY: first success
    UNKNOWN --> DEGRADED: first failure
    HEALTHY --> DEGRADED: error rate >50%
    DEGRADED --> HEALTHY: success after streak
    DEGRADED --> COOLDOWN: ≥5 consecutive failures
    HEALTHY --> RATE_LIMITED: HTTP 429
    DEGRADED --> RATE_LIMITED: HTTP 429
    RATE_LIMITED --> HEALTHY: retry succeeded
    RATE_LIMITED --> COOLDOWN: retries exhausted
    COOLDOWN --> HEALTHY: timer expired AND success
    COOLDOWN --> COOLDOWN: timer expired but new failure
    HEALTHY --> DISABLED: HTTP 401 (auth fail)
    DEGRADED --> DISABLED: HTTP 401
    DISABLED --> [*]: process restart only
```

---

## 6. Request lifecycle (hybrid)

```mermaid
sequenceDiagram
    autonumber
    actor U as 👤 User
    participant OC as opencode TUI
    participant SDK as @ai-sdk adapter
    participant PROXY as RelayCoder Proxy
    participant PM as ProviderManager
    participant P1 as Provider (primary)
    participant P2 as Provider (fallback)
    participant LOG as structlog

    U->>OC: "build a flask calc"
    OC->>OC: select build agent
    OC->>SDK: chat({model, messages, stream:true, max_tokens:32000})
    SDK->>PROXY: POST /v1/chat/completions
    PROXY->>LOG: proxy_request
    PROXY->>PROXY: clamp max_tokens 32000→4096
    PROXY->>LOG: max_tokens_clamped
    PROXY->>PM: complete(messages, model, max_tokens=4096)
    PM->>PM: _get_providers_for_request(model)
    PM->>P1: complete(...)
    P1-->>PM: 429 rate-limited
    PM->>LOG: provider_failed_trying_next
    PM->>P2: complete(...)
    P2-->>PM: 200 OK + content + usage
    PM-->>PROXY: CompletionResult(success=true)
    PROXY->>LOG: proxy_request_ok
    PROXY-->>SDK: SSE: data: {delta: "..."}\n\ndata: [DONE]\n\n
    SDK-->>OC: parsed assistant message
    OC->>OC: tool calls (write_file, edit, bash)
    OC-->>U: ✨ files created
```

---

## 7. Request lifecycle (standalone)

```mermaid
sequenceDiagram
    autonumber
    actor U as 👤 User
    participant CLI
    participant RM as RelayManager
    participant PA as PlannerAgent
    participant CA as CoderAgent
    participant RA as ReviewerAgent
    participant CTX as ContextAssembler
    participant FM as FileManager
    participant DB as SQLiteStore

    U->>CLI: relaycoder run "<task>"
    CLI->>RM: run_task(task, session_id)
    RM->>DB: save_session(session_id, metadata)
    RM->>RM: _run_loop(state)
    
    note over RM: PHASE 1 — Planning
    RM->>PA: execute(state)
    PA->>CTX: assemble(state, role=PLANNER)
    CTX-->>PA: memory + skills + answers
    PA->>PA: call_llm → parse_plan
    PA-->>RM: plan_steps + questions_for_user
    alt has questions
        RM->>U: print Grill Me questions
        U-->>RM: answers (via asyncio.to_thread input)
        RM->>PA: re-plan with answers
    end
    RM->>DB: save_state(state)
    
    note over RM: PHASE 2 — Execution loop
    loop until COMPLETED or 50 steps
        RM->>RM: _decide_next_action()
        alt action == code
            RM->>CA: execute(state)
            CA->>CTX: assemble(state, role=CODER)
            CA->>CA: call_llm → parse_structured / extract_patches
            CA->>FM: apply_patch / write_file (per result)
            CA-->>RM: AgentResult
        else action == review
            RM->>RA: execute(state)
            RA-->>RM: ReviewResult(passed, score, issues)
            alt passed
                RM->>DB: save_state final
                RM-->>U: ✅ COMPLETED
            else not passed (≥2 retries)
                RM->>DB: save_state final
                RM-->>U: ✅ COMPLETED (accept-as-is ⚠ KI-001)
            end
        end
        RM->>DB: save_state
        opt every 3 steps
            RM->>FM: checkpoint snapshot
        end
    end
```

---

## 8. Persistence schema

### SQLite (default backend)

```mermaid
erDiagram
    sessions ||--o{ task_states : "has"
    task_states ||--o{ handoff_logs : "logs"
    task_states ||--o{ agent_logs : "logs"
    task_states ||--o{ file_snapshots : "snapshots"

    sessions {
        TEXT session_id PK
        TEXT task_goal
        TEXT status
        TEXT metadata_json
        TIMESTAMP created_at
        TIMESTAMP updated_at
    }

    task_states {
        TEXT task_id PK
        TEXT session_id FK
        TEXT state_json "full TaskState pydantic dump"
        TIMESTAMP created_at
        TIMESTAMP updated_at
    }

    handoff_logs {
        INTEGER id PK
        TEXT task_id FK
        TEXT from_agent
        TEXT to_agent
        TEXT reason
        TEXT summary
        TEXT token_usage_json
        TIMESTAMP timestamp
    }

    file_snapshots {
        INTEGER id PK
        TEXT task_id
        TEXT checkpoint_id
        TEXT file_path
        TEXT content
        TIMESTAMP created_at
    }

    agent_logs {
        INTEGER id PK
        TEXT task_id FK
        TEXT agent_role
        TEXT action
        TEXT details_json
        TIMESTAMP timestamp
    }
```

### Engineering memory (per-session JSON)
Path: `data/project_state_<session_id>.json`

```mermaid
classDiagram
    class ProjectState {
        +project_goal: str
        +current_focus: str
        +architecture_summary: str
        +file_relationships: dict
        +created_files: list
        +modified_files: list
        +patterns: list
        +decisions: list~ArchitectureDecision~
        +known_bugs: list~BugRecord~
        +resolved_bugs: list~BugRecord~
        +execution_history: list~ExecutionRecord~
        +recent_failures: list
        +version: int
        +updated_at: datetime
    }

    class BugRecord {
        +error_type: str
        +message: str
        +file: str
        +resolved: bool
    }

    class ExecutionRecord {
        +command: str
        +success: bool
        +stderr_snippet: str
    }

    class ArchitectureDecision {
        +title: str
        +rationale: str
    }

    ProjectState "1" --* "*" BugRecord
    ProjectState "1" --* "*" ExecutionRecord
    ProjectState "1" --* "*" ArchitectureDecision
```

---

## 9. Workspace + checkpointing

```
workspace/
└── session_<sid>/                  ← isolated per session
    ├── <generated source files>
    └── .snapshots/                  ← checkpoint history
        ├── <checkpoint_id_1>/
        │   ├── _state.json          ← serialized TaskState
        │   └── <snapshot of files>
        ├── <checkpoint_id_2>/
        ...
        └── <checkpoint_id_N>/       ← oldest pruned when count > 10
```

**Checkpoint triggers:**
- Every 3 execution loop iterations
- Before any handoff (`label="pre_handoff"`)
- Manually via... (not yet exposed in CLI)

**Restore:**
```bash
relaycoder rollback <session_id>
```

```mermaid
flowchart LR
    A[Current workspace] --> B{relaycoder<br/>rollback}
    B --> C[Read .checkpoint_index.json]
    C --> D[Find latest checkpoint_id<br/>for session]
    D --> E[FileManager.restore_from_snapshot]
    E --> F[Wipe non-.snapshots files]
    F --> G[Copy from .snapshots/cid/]
    G --> H[Deserialize _state.json]
    H --> I[Persist to SQLite]
    I --> J[✅ Restored]

    style A fill:#1e293b,color:#fff
    style J fill:#14532d,color:#fff
```

---

## 10. Failure isolation & circuit breaker

The 5-failure cooldown rule (`relaycoder/providers/base.py:ProviderHealth.record_failure`):

```mermaid
flowchart TB
    F[Provider returns error] --> INC[consecutive_failures += 1]
    INC --> RATE{is_rate_limit?}
    RATE -->|yes| RL[status = RATE_LIMITED]
    RATE -->|no| ERROR_RATE{error_rate > 50%?}
    ERROR_RATE -->|yes| DEG[status = DEGRADED]
    ERROR_RATE -->|no| KEEP[status unchanged]
    DEG --> COUNT{≥5 consecutive<br/>failures?}
    RL --> COUNT
    COUNT -->|yes| CD[status = COOLDOWN<br/>cooldown_until = now + 60s]
    COUNT -->|no| END[continue]
    CD --> END

    style CD fill:#7f1d1d,color:#fff
    style RL fill:#9a3412,color:#fff
    style DEG fill:#854d0e,color:#fff
```

After cooldown, `is_available` auto-resets the status:
```python
@property
def is_available(self) -> bool:
    if self.status == ProviderStatus.DISABLED:
        return False
    if self.status == ProviderStatus.COOLDOWN:
        if time.time() >= self.cooldown_until:
            self.status = ProviderStatus.HEALTHY  # auto-recover
            return True
        return False
    return True
```

This prevents the chain from hammering a dead provider while still allowing graceful recovery once the cooldown expires.

---

## 11. Telemetry & observability

```mermaid
flowchart LR
    EVENTS[Every operation emits<br/>structlog JSON event] --> ROUTE{router}
    ROUTE -->|per-session| F1[logs/relaycoder_<sid>.log]
    ROUTE -->|global| F2[logs/relaycoder.log]
    ROUTE -->|proxy mode| F3[logs/proxy.log]
    
    F1 --> GREP[grep / jq tooling]
    F2 --> GREP
    F3 --> GREP
    
    GREP --> ANALYZE[Triage:<br/>fallback_model_success<br/>provider_failed_trying_next<br/>max_review_retries<br/>file_written<br/>task_finished]

    style EVENTS fill:#1e293b,color:#fff
    style ANALYZE fill:#14532d,color:#fff
```

**Key event names** (see [`project_summary/08_DEBUGGING_GUIDE.md`](../project_summary/08_DEBUGGING_GUIDE.md) for the full taxonomy):

| Event | When it fires |
|-------|---------------|
| `task_started` / `task_finished` | Standalone run start/end |
| `proxy_request` / `proxy_request_ok` / `proxy_request_failed` | Proxy mode request lifecycle |
| `max_tokens_clamped` | Proxy clamped a too-big max_tokens |
| `loop_step` | Standalone orchestrator tick |
| `coding_step` / `coder_execute` | Coder agent activity |
| `debugger_execute` / `reviewer_execute` | Other agents |
| `file_written` / `patch_applied` | Workspace mutations |
| `snapshot_created` / `checkpoint_created` | Checkpoint events |
| `provider_failed_trying_next` | Fallback chain advanced |
| `fallback_model_success` | Model-level fallback succeeded |
| `max_review_retries` | ⚠ KI-001 triggered |
| `api_error` | Provider HTTP error |

---

## 🔗 Related docs

- [`../README.md`](../README.md) — user-facing overview
- [`../project_summary/01_ARCHITECTURE.md`](../project_summary/01_ARCHITECTURE.md) — per-component deep dive
- [`../project_summary/02_REPOSITORY_MAP.md`](../project_summary/02_REPOSITORY_MAP.md) — every file's purpose
- [`../project_summary/05_EXECUTION_PIPELINE.md`](../project_summary/05_EXECUTION_PIPELINE.md) — exact request path with timing
- [`../RELAYCODER_AUDIT_AND_REDESIGN.md`](../RELAYCODER_AUDIT_AND_REDESIGN.md) — comprehensive audit + proposed redesign
