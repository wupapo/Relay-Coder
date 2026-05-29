# 01 — Architecture

## 1. Layered View

```
┌─────────────────────────────────────────────────────────────────┐
│ CLI Layer                       main.py (Click + Rich)          │
├─────────────────────────────────────────────────────────────────┤
│ Orchestration Layer             core/relay_manager.py           │
│   ├─ State machine              core/state.py  (Pydantic)       │
│   ├─ Context assembly           core/context_assembler.py       │
│   ├─ Token accounting           core/token_tracker.py           │
│   └─ Task queue (orphan)        core/task_queue.py              │
├─────────────────────────────────────────────────────────────────┤
│ Agent Layer                     agents/{planner,coder,           │
│   ├─ Shared base                 debugger,reviewer}.py            │
│   └─ BaseAgent.call_llm         agents/base.py                  │
├─────────────────────────────────────────────────────────────────┤
│ Provider Layer                  providers/                      │
│   ├─ ProviderManager            provider_manager.py             │
│   ├─ ModelRouter                model_router.py                 │
│   ├─ Abstract base + health     base.py                         │
│   ├─ OpenAI-compat transport    openai_compat.py                │
│   └─ 7 subclass providers       groq/gemini/mistral/cohere/     │
│                                  anthropic/openrouter/opencode  │
├─────────────────────────────────────────────────────────────────┤
│ Memory & Skills Layer                                           │
│   ├─ Engineering memory         engineering/memory_manager.py   │
│   ├─ Project state model        engineering/project_state.py    │
│   ├─ Workspace diff tracker     engineering/workspace_tracker.py│
│   ├─ Skill registry & loader    skills/{registry,loader}.py     │
│   └─ Persistent store           memory/{sqlite,redis}_store.py  │
├─────────────────────────────────────────────────────────────────┤
│ Workspace Layer                 workspace/                      │
│   ├─ Atomic file I/O            file_manager.py                 │
│   ├─ Checkpoint manager         checkpoint.py                   │
│   ├─ Code execution             executor.py                     │
│   └─ Project mapper (orphan)    project_mapper.py               │
├─────────────────────────────────────────────────────────────────┤
│ Utils                           utils/{logger,crypto,sanitizer} │
└─────────────────────────────────────────────────────────────────┘
```

**Dependency direction is strictly downward.** No layer above imports from a layer below it cyclically. `core/relay_manager.py` is the only module that imports across all layers (its job is composition).

## 2. Component Relationships (Live Call Graph)

```
CLI.run / CLI.resume
   └─> RelayManager.run_task / resume_task                 (core/relay_manager.py:362, 422)
         └─> RelayManager._run_loop                        (core/relay_manager.py:464)
                ├─> _run_planning  ───► PlannerAgent       (agents/planner.py)
                │                          └─> BaseAgent.call_llm
                │                                 └─> ProviderManager.complete
                │                                       └─> Provider.complete  (HTTP)
                ├─> _run_coding_step ──► CoderAgent        (agents/coder.py)
                │                          └─> BaseAgent.call_llm → parse_structured_response
                │                                 → FileManager.apply_patch / write_file
                ├─> _run_debug_step  ──► DebuggerAgent     (agents/debugger.py)
                │                          └─> CodeExecutor.validate_python_syntax
                │                                 + FileManager.apply_patch
                ├─> _run_review_step ──► ReviewerAgent     (agents/reviewer.py)
                │                          └─> ReviewResult.passed?
                └─> _perform_handoff (when TokenTracker.should_handoff)
                       └─> CheckpointManager.create_checkpoint
                              + RelayManager._next_model()  → switch model, re-instantiate agents

   Sidecars (shared, hot-path):
      EngineeringMemory.{load, save, update_from_step, get_context_for_agent}
      ContextAssembler.assemble  (memory + skills + Grill-Me answers)
      SkillLoader.{select_skills, build_skill_context}
      WorkspaceTracker.{snapshot_hashes, take_pre_change_snapshots, detect_changes}
      SQLiteStore.{save_session, save_state, log_handoff, log_agent_action}
      TokenTracker.{record_usage, check_threshold, should_handoff}
```

## 3. System Layers — Responsibilities & Coupling

### CLI layer (`main.py`)
- Parses args, sets up logging (per-session log file), prints banner, instantiates `RelayManager`, runs `asyncio.run(relay.run_task(...))`.
- **Loose coupling**: only knows `RelayManager` public API + `Settings`.
- **Known UI bug**: `config` command lists only 4 of 8 providers.

### Orchestration layer (`core/`)
- `RelayManager` is the only stateful coordinator. It instantiates everything in `__init__`, lazily switches workspace dir per session in `_setup_workspace`, and runs the state machine.
- **The state machine is a `while step_count < MAX_STEPS (50)` loop calling `_decide_next_action`** which returns one of `code | debug | review | complete | failed`. See `05_EXECUTION_PIPELINE.md` for the decision logic.

### Agent layer (`agents/`)
- Each agent is a thin subclass of `BaseAgent`. Constructor takes `client=ProviderManager`, `token_tracker`, `model`, `fallback_models`, `model_router`, optional `file_manager`, `executor`, `context_assembler`.
- Agents own their **prompt construction**, **response parsing**, and **side effects on workspace** (coder & debugger write files; reviewer reads-only).
- The interface to callers is `await agent.execute(state: TaskState) -> AgentResult`.
- All four are **stateless beyond what `state` carries**; instances are re-created per session and per-handoff.

### Provider layer (`providers/`)
- `LLMProvider` (abstract) defines `complete()`, `health_check()`, `supports_model()`, `get_available_models()`, `close()`.
- `OpenAICompatProvider` (concrete base) handles HTTP, retries, rate-limit parsing, OpenAI-format response parsing.
- Each subclass overrides only what differs: `base_url`, `supported_models`, sometimes `completions_path` (Cohere), `_build_headers`, `_strip_model_prefix`, or — for Anthropic — the entire `complete()` body.
- **`ProviderHealth` (dataclass, `base.py:31`)** tracks: total_requests, total_errors, consecutive_failures, status enum (HEALTHY/DEGRADED/RATE_LIMITED/COOLDOWN/DISABLED/UNKNOWN), `cooldown_until` timestamp.
- **`ProviderManager` (`provider_manager.py`)** is the dispatcher. It maintains `[(priority, provider), …]` sorted by priority, and `complete()` walks the chain trying each healthy provider that `supports_model(model)`.

### Memory layer (`memory/`, `engineering/`)
- **Two distinct memory systems** that should not be confused:
  - `memory/` = **persistent store of orchestrator state** (sessions, task_states, handoffs, file snapshots, agent action logs). Backend is SQLite (default) or Redis.
  - `engineering/` = **project understanding** (EngineeringMemory: bug patterns, file relationships, decisions, recent failures). Backend is per-session JSON files in `data/`.
- `EngineeringMemory.get_context_for_agent(role)` returns a short string injected into prompts via `ContextAssembler`.

### Skills layer (`skills/`)
- 8 skills shipped as YAML in `relaycoder/skills/<category>/skill.yaml`.
- `SkillRegistry` auto-discovers, `SkillLoader.select_skills(task_description, role)` scores them by trigger keywords + tags + role match, picks top 2 above a `MIN_MATCH_SCORE=0.1` threshold, and `build_skill_context()` returns a formatted string.

### Workspace layer (`workspace/`)
- `FileManager` handles all disk I/O (atomic write via `.tmp`+rename, hash-skip via `smart_write`, patch application via string search/replace + fuzzy whitespace fallback).
- `CheckpointManager` keeps an index in `data/.checkpoint_index.json` and stores snapshots in `workspace/session_<id>/.snapshots/<cid>/`.
- `CodeExecutor` runs Python via `asyncio.create_subprocess_exec` with a default 30s timeout, basic dangerous-command regex.

## 4. Orchestration Logic — the State Machine

`RelayManager._run_loop` (line 464) is the canonical algorithm:

```
phase 1: PLANNING (if plan_steps empty and status == PLANNING)
   _run_planning(state)
      → PlannerAgent.execute
      → if questions_for_user and no user_answers:
           prompt user via asyncio.to_thread(input, …)   (Grill Me)
           re-plan if answers provided
      → state.plan_steps = result.plan_steps
      → state.pending_tasks = list(plan_steps)

phase 2: EXECUTION loop (max 50 iterations)
   each iteration:
      if _needs_handoff(agents):                          ← TokenTracker check
         _perform_handoff() → checkpoint + model rotate + new agents
      next_action = _decide_next_action(state, review_retries)
      switch next_action:
         "code"     → _run_coding_step  → CoderAgent
         "debug"    → _run_debug_step   → DebuggerAgent
         "review"   → _run_review_step  → ReviewerAgent
                       passed? COMPLETED + break
                       not passed? review_retries++
                          if review_retries > MAX_REVIEW_RETRIES (2):
                             status = COMPLETED  ← ⚠ silent fail-open
                             break
         "complete" → status = COMPLETED + break
         "failed"   → status = FAILED + break
      after step: _sync_files_to_state + store.save_state
      every 3 steps: checkpoint
```

`_decide_next_action` (line 874) priority:
1. Unresolved errors **and** files exist → `debug`.
2. Pending tasks → `code`.
3. Files exist + completed steps exist → `review`.
4. Nothing done → `failed`.
5. Else → `complete`.

## 5. Provider Abstraction

```
              ┌──────────────────────────────┐
              │     LLMProvider (ABC)        │
              │  complete(), health_check(), │
              │  supports_model(), close()   │
              └──────────────┬───────────────┘
                             │
              ┌──────────────┴──────────────────────────┐
              │                                         │
   ┌──────────────────────────┐               ┌─────────────────────┐
   │  OpenAICompatProvider    │               │  AnthropicProvider  │
   │  (openai_compat.py)      │               │ (custom complete +  │
   │  shared HTTP + retries   │               │  _convert_messages) │
   └──────────────┬───────────┘               └─────────────────────┘
                  │
       ┌──────┬───┴───┬───────┬───────┬────────┬────────┐
       ▼      ▼       ▼       ▼       ▼        ▼        ▼
     Groq  Gemini  Mistral  Cohere  OpenAI  OpenRouter OpenCode
                                              (key rota.)
```

Abstraction quality:
- **HTTP transport / retries / rate-limit / cooldown** — fully shared. ✓
- **Request body building** (`messages`, `model`, `max_tokens`, `temperature`, `response_format`) — assumed OpenAI; passed through verbatim. ⚠ `response_format` not enforced by most providers.
- **Response parsing** (`choices[0].message.content`, `usage.{prompt,completion,total}_tokens`) — assumed OpenAI; Anthropic overrides; Cohere v2 not explicitly verified.
- **Tool / function calling** — **not abstracted at all**. No `tools` parameter is passed; the agents prompt-engineer JSON instead.
- **Streaming** — **not implemented anywhere** in agents (some providers technically support it).
- **JSON mode** — passed via `response_format={"type":"json_object"}` but provider subclasses do not all propagate it; agents tolerate plain text and parse via regex.

## 6. Async Architecture

- **Single asyncio event loop**, owned by `main.py` via `asyncio.run(relay.run_task(...))`.
- `httpx.AsyncClient` per provider for HTTP requests; clients are created lazily and reused. `ProviderManager.close_all()` closes them in the `finally` block of `_run_loop`.
- **aiosqlite** for the default store; connection is opened lazily on first call and closed in `_run_loop.finally`.
- **No concurrency** between agents — they run strictly sequentially per session.
- **Blocking I/O hazards**:
  - `input()` for Grill Me previously blocked the loop; now wrapped in `asyncio.to_thread(input, …)` (`relay_manager.py:603`).
  - `WorkspaceTracker.snapshot_hashes` is synchronous file I/O (Python file reads) — runs in the loop. On large workspaces this can stall for hundreds of ms per snapshot.
  - `FileManager.write_file` uses synchronous `Path.write_text` / `Path.replace`. Acceptable for the workload (small files, low frequency).

## 7. Communication Flow (request → file write)

```
user prompt
    │
    ▼
sanitize_task_input  (utils/sanitizer.py)
    │
    ▼
RelayManager.run_task(task_goal, session_id)
    │
    ├─ ensure_directories → workspace/session_<id>/, data/, logs/
    ├─ engineering_memory.load(sid)  → data/project_state_<sid>.json
    ├─ workspace_tracker.set_baseline(snapshot_hashes(workspace_dir))
    └─ state = TaskState(status=PLANNING)
        store.save_session + save_state
            │
            ▼
        _run_loop(state)
            │
            ├─ _run_planning → PlannerAgent.execute(state)
            │     │
            │     └─ build_messages
            │            ├─ system: PlannerAgent.system_prompt
            │            └─ user:  state.task_goal + (context_assembler.assemble)
            │     │
            │     └─ call_llm
            │            └─ provider_manager.complete(messages, model, max_tokens)
            │                  └─ httpx.AsyncClient.post(<base_url>/<completions_path>)
            │     │
            │     └─ _parse_plan(content) → plan_steps, questions_for_user
            │
            ├─ _decide_next_action → "code"
            │
            ├─ _run_coding_step → CoderAgent.execute
            │     │
            │     ├─ workspace_tracker.take_pre_change_snapshots
            │     ├─ build_messages + call_llm  (same as planner)
            │     ├─ Strategy 1: parse_structured_response → JSON patches
            │     │    └─ for each patch: file_manager.apply_patch(filename, search, replace)
            │     │    └─ for each new_file: file_manager.write_file(filename, content)
            │     └─ Strategy 2 (fallback): extract_patches regex → SEARCH/REPLACE blocks
            │                                extract_code_blocks regex → ```lang filename ...``` blocks
            │
            ├─ engineering_memory.update_from_step(step, session_id)
            ├─ store.log_agent_action
            ├─ store.save_state
            └─ (every 3 steps) checkpoint_manager.create_checkpoint
```

## 8. Scalability Analysis

| Axis | Today | Bottleneck | Headroom |
|------|-------|------------|----------|
| Concurrent sessions | 1 (single CLI process) | No multi-session multiplexing in `RelayManager` | Would need a session manager + per-session state isolation; today everything is single-tenant. |
| Workspace size | Hundreds of files | `WorkspaceTracker.snapshot_hashes` walks + hashes all files (post-fix excludes `.venv`, `node_modules`, `.git`) | OK for prototypes; would degrade on multi-thousand-file repos. |
| Provider throughput | Bounded by free-tier rate limits (~30 RPM for Groq llama-3.3-70b) | Single in-flight request per session; no batching | Increase concurrency by adding multiple sessions, *if* providers can handle. |
| Token throughput | ~36k tokens per run for the calculator task (live repro) | LLM latency dominates wall time (10–30s per agent call) | Reduce by: targeted file inclusion, structured outputs, smaller models for cheap roles. |
| Persistence | aiosqlite single DB | OK at this scale | Move to Postgres for multi-process. |
| Logging | per-session JSON log file | OK | Could feed into centralised stream (Vector/Loki). |

## 9. Architectural Weaknesses (Summarised)

These are *architectural* — code-level bugs are in `07_KNOWN_ISSUES.md`.

1. **No structured-output enforcement layer.** `response_format` is plumbed but not enforced; agents rely on prompt-engineered JSON and regex parsing. This is the root cause of half the visible bugs (phantom files, malformed patches, reviewer default-pass).
2. **Router and ProviderManager don't share a contract.** `ModelRouter.route()` returns a model name; `ProviderManager.complete()` looks up that model against `supports_model()`. If the routed model isn't in any registered provider's `supported_models`, the request silently fails over to whatever provider IS healthy — usually the wrong one for the role.
3. **Orphaned modules increase cognitive load.** `core/task_queue.py`, `core/openrouter_client.py`, `workspace/project_mapper.py` are imported or instantiated but never used in the live execution path.
4. **Single-loop, single-session.** No event-loop separation between provider HTTP and agent logic; a blocking I/O bug (like the original `input()`) freezes the whole world.
5. **No tool / function-calling abstraction.** Providers that support tools (Groq, OpenAI, Anthropic) get no benefit — agents emit prose.
6. **Reviewer ↔ orchestrator have no enforced contract** for "the task is acceptable." Reviewer says `passed=False`; orchestrator overrides after 2 retries. Either the reviewer should be advisory and explicitly so, or the orchestrator should respect it.
7. **EngineeringMemory + ProjectState schemas are unversioned**; a field rename silently corrupts older JSONs.
8. **Workspace and persistence are coupled by paths, not by interfaces.** `.checkpoint_index.json` was originally inside `workspace/` (now in `data/`, post-fix). Future moves require care.
9. **No retry budget at the task level** — only at the request level. A task can spin for 50 steps eating tokens because individual requests succeed but the agent loop never converges.
10. **No telemetry reconciliation.** `writes_total: 0` in final logs despite many writes (`FileManager.write_file` doesn't notify `WorkspaceTracker.write_stats`). This is an *observability* failure that hides functional bugs.

## 10. ASCII Mental Model — One Diagram to Remember

```
   [user prompt]
        │
        ▼
   [Planner] ──►[steps]──► [Coder]──►[code]──► [Debugger]──►[fixes]──► [Reviewer]
        ▲                       │                                          │
        │                       ▼                                          ▼
     [Grill Me]            [FileManager]                           passed?
       (input)                  │                                  ├─ YES → COMPLETED
                                ▼                                  └─ NO  → loop back
                       workspace/session_<id>/                       (max 2 retries
                                                                      then accept-as-is)
   ▲ ▲ ▲ ▲  (all four agents share)
   │ │ │ └─ ContextAssembler (memory + skills + Grill-Me answers)
   │ │ └── EngineeringMemory (per-session JSON)
   │ └── SQLiteStore (TaskState, handoffs, logs)
   └── ProviderManager (Groq P1, Gemini P2, Mistral P3, Cohere P4, …, OpenRouter P90, MiniMax P95)
                 (each behind per-provider Health: HEALTHY/DEGRADED/RATE_LIMITED/COOLDOWN)
```

If you remember only one picture of this system, remember this one. Everything else is detail.
