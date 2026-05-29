# 00 — RelayCoder Project Overview

## 1. Purpose

RelayCoder is an **autonomous, free-tier-first multi-agent coding system**. Its goal is to take a natural-language task ("build a Flask calculator with HTML/CSS/JS"), break it into steps, write code, debug, and review — using a relay of specialised LLM agents, each routed to whichever cheap/free API is best suited to its role.

Originally built around OpenRouter, it was migrated to a multi-provider architecture (Groq + Gemini + Mistral + Cohere) to remove single-provider dependency, exploit free quotas, and route each agent role to a provider that excels at it.

## 2. System Goals

| Goal | Realised? | Notes |
|------|-----------|-------|
| Multi-provider orchestration with role-specialised routing | Partially | Routing exists; fallback frequently converges on Groq Llama (see `07_KNOWN_ISSUES.md`). |
| Autonomous plan→code→debug→review cycle | Yes | All four agents run; orchestration `_run_loop` works. |
| Token-efficient incremental editing (SEARCH/REPLACE patches, not full-file rewrites) | Partially | Patch system exists but regex extraction is brittle and concatenation bugs corrupt files. |
| Engineering memory across steps and sessions | Yes (post-audit fix) | `EngineeringMemory` is now wired via `ContextAssembler`. |
| Skill-based contextual guidance | Yes | 8 YAML skills load + match by trigger words; injected via `ContextAssembler`. |
| Workspace isolation per session | Yes | `workspace/session_<id>/` per task. |
| Checkpointing + rollback | Yes | Up to 10 snapshots in `.snapshots/<id>/`. |
| Resume interrupted sessions | Yes | `relaycoder resume <session_id>` reloads `TaskState` from SQLite. |
| Token handoff before context-window exhaustion | Designed; rarely triggers | `TokenTracker` exists but model rotation hops only between three configured models. |
| Free-tier sustainability | **Currently broken** | Mistral key invalid, OpenRouter HTTP 402, Gemini rate-limited within seconds, Cohere v2 endpoint format mismatch. |

## 3. High-Level Architecture

```
        ┌──────────────┐
        │   CLI (Click)│  relaycoder run/resume/status/list/rollback/config/providers/skills/memory
        └──────┬───────┘
               │
               ▼
        ┌──────────────────────────────────────────────────────────────┐
        │                       RelayManager                           │
        │   (core/relay_manager.py — async _run_loop state machine)    │
        └──┬───┬───┬───┬─────────────┬─────────────┬──────────────────┘
           │   │   │   │             │             │
           ▼   ▼   ▼   ▼             ▼             ▼
        ┌────┐┌────┐┌────┐┌────┐ ┌────────┐ ┌──────────────┐
        │Plan││Code││Dbg ││Rev │ │Skills  │ │EngineeringMem│
        │ner ││r   ││    ││iewr│ │Loader  │ │   Manager    │
        └────┘└────┘└────┘└────┘ └────────┘ └──────────────┘
              │       │       │       │
              └───────┴───────┴───────┘
                       │
                       ▼
              ┌──────────────────┐
              │ ContextAssembler │ ← memory + skills + Grill-Me answers
              └────────┬─────────┘
                       │
                       ▼
              ┌──────────────────┐
              │   BaseAgent      │   build_messages → call_llm → parse
              └────────┬─────────┘
                       │
                       ▼
              ┌──────────────────┐
              │  ProviderManager │  priority chain + health/cooldown
              └────┬─────────────┘
                   │
        ┌──────────┴──────────────────────────────────┐
        ▼   ▼   ▼   ▼   ▼   ▼   ▼   ▼
       Groq Gem Mst Coh Ant OAI OR  MiniMax
        (priorities 1, 2, 3, 4, 5, 6, 90, 95)

        ┌────────────────┐                ┌────────────────┐
        │ FileManager    │ ←atomic I/O    │ SQLite store   │ ← TaskState, handoffs, logs
        │ + smart_write  │ ←patch apply   │   (default)    │
        └────────────────┘                └────────────────┘
                 │
                 ▼
        workspace/session_<id>/   ←  generated code
        workspace/session_<id>/.snapshots/<cid>/  ← checkpoints
```

Single async event loop. No multiprocessing. SQLite by default, Redis optional.

## 4. Core Capabilities

| Capability | Component(s) | Maturity |
|------------|--------------|----------|
| Plan a task into ordered steps | `agents/planner.py` | Works; weak models produce shallow plans |
| Generate / patch code | `agents/coder.py`, `workspace/file_manager.py` | Works on simple tasks; brittle on multi-file |
| Validate Python syntax before write | `workspace/executor.py:validate_python_syntax` | Works |
| Detect and fix runtime errors | `agents/debugger.py`, `workspace/executor.py` | Works; depends on patches being applied correctly |
| Review code quality and architecture | `agents/reviewer.py` | **Frequently defaults to pass**; orchestrator forces COMPLETED after 3 fails |
| Inject persistent project memory | `engineering/memory_manager.py` + `core/context_assembler.py` | Wired post-audit |
| Inject role-specific skills | `skills/` YAML + `loader.py` | 8 skills, trigger-keyword scoring |
| Provider failover with health tracking | `providers/provider_manager.py`, `providers/base.py` | Works; cooldown logic is correct |
| Multi-key rotation (OpenRouter) | `providers/openrouter.py` | Works |
| Token-window monitoring + handoff trigger | `core/token_tracker.py`, `relay_manager._needs_handoff` | Works; rarely triggers in practice |
| Workspace diff tracking | `engineering/workspace_tracker.py` | Wired but `writes_total=0` in logs — partially disconnected |
| Checkpointing + rollback CLI | `workspace/checkpoint.py`, `main.py:rollback` | Works |
| Session persistence + resume | `memory/sqlite_store.py`, `relay_manager.resume_task` | Works |
| Dry-run mode (no API keys) | `providers/openrouter.py` simulated responses | Works |

## 5. Major Components

| Layer | Component | Purpose |
|-------|-----------|---------|
| **CLI** | `main.py` | Click commands, banner, rich console output |
| **Orchestration** | `core/relay_manager.py` | `_run_loop`, agent dispatch, handoffs, checkpoints |
| **Orchestration** | `core/context_assembler.py` | Memory + skills + Grill-Me injection |
| **Orchestration** | `core/token_tracker.py` | Per-agent + global usage; threshold checks |
| **Orchestration** | `core/state.py` | Pydantic models for every cross-component contract |
| **Agents** | `agents/base.py` | Shared prompt + LLM call + parse + fallback logic |
| **Agents** | `agents/planner.py` | Plan generation + Grill-Me |
| **Agents** | `agents/coder.py` | Code & patch generation |
| **Agents** | `agents/debugger.py` | Error fix patches |
| **Agents** | `agents/reviewer.py` | Quality gate |
| **Providers** | `providers/provider_manager.py` | Multi-provider dispatch with priority + health |
| **Providers** | `providers/model_router.py` | Role + complexity → model decision |
| **Providers** | `providers/openai_compat.py` | Shared HTTP transport |
| **Providers** | `providers/{groq,gemini,mistral,cohere,opencode,openai_compat,openrouter,anthropic}.py` | Per-provider implementations |
| **Memory** | `memory/sqlite_store.py` (+ `redis_store.py`) | Async persistence |
| **Memory** | `engineering/memory_manager.py` + `project_state.py` | Per-session engineering state JSON |
| **Skills** | `skills/registry.py`, `skills/loader.py`, `skills/base_skill.py` | YAML skill discovery + matching |
| **Workspace** | `workspace/file_manager.py` | Atomic file I/O, patch apply |
| **Workspace** | `workspace/checkpoint.py` | Snapshot index + restore |
| **Workspace** | `workspace/executor.py` | Subprocess code execution + syntax validation |
| **Workspace** | `engineering/workspace_tracker.py` | Hash-based diff detection |
| **Utils** | `utils/logger.py`, `utils/crypto.py`, `utils/sanitizer.py` | Logging masking, key encryption, input sanitisation |

## 6. Technology Stack

- **Language**: Python 3.11+ (venv ships as 3.14).
- **Async**: `asyncio` only — no threading, no multiprocessing.
- **CLI**: `click` 8.x + `rich` for terminal output.
- **Config**: `pydantic-settings` v2 reading `.env` via `python-dotenv` (transitive).
- **State models**: `pydantic` v2.
- **HTTP**: `httpx` (async). `aiohttp` is listed but not the primary client.
- **Persistence**: `aiosqlite` (default); `redis` (optional async client).
- **Logging**: `structlog` with JSON output to `logs/relaycoder_<session_id>.log`.
- **Tokenization**: `tiktoken` (optional; falls back to `len // 4`).
- **YAML**: `pyyaml` (required for `providers.yaml` and skills — historically missing from `requirements.txt`).
- **No runtime sandbox** — generated Python is executed directly via `subprocess`.

## 7. Project Philosophy

1. **Free-tier-first.** Use the smallest, cheapest model that gets the role done. Cascade up only on failure.
2. **Role-specialisation over generality.** Planner ≠ Coder ≠ Debugger ≠ Reviewer — each gets the best model for *that* role.
3. **No vendor lock-in.** All providers behind a shared abstraction (in principle — see `04_PROVIDER_SYSTEM.md` for how leaky this is).
4. **Persistent state, resumable everywhere.** Every step writes `TaskState` to SQLite; any session can be resumed.
5. **Compressed memory over chat history.** Agents do not see prior raw transcripts; they see `ContextAssembler` summaries (memory + skills + workspace diff).
6. **Patches over rewrites.** Token efficiency demands SEARCH/REPLACE blocks rather than full-file regeneration.
7. **Skills as YAML, not code.** Procedural guidance for agents lives in `skills/*/skill.yaml` so non-engineers can author them.
8. **Observability is a feature.** Structured logs, per-session log files, engineering-memory snapshots are first-class.

## 8. What This Project Is *Not*

- It is **not a production system.** No sandbox, no auth, no multi-tenancy, no rate limiting on its own API surface.
- It is **not provider-agnostic in practice** — `response_format`, tool calling, and streaming are not abstracted; agents rely on regex-parsed text.
- It is **not deterministic.** Same prompt produces different outputs; same orchestration path can take 5 or 50 steps.
- It is **not safe by default.** Generated code is executed on the host. `ALLOW_CODE_EXECUTION=true` is the default.
- It is **not a chat UI / IDE plugin.** It is a one-shot CLI workflow.

## 9. Current Maturity Snapshot (2026-05-27)

| Dimension | Score | Comment |
|-----------|-------|---------|
| Architecture | 6/10 | Clean layers; several orphaned modules (`task_queue`, `project_mapper`, `openrouter_client`) bloat the surface |
| Orchestration | 5/10 | Loop works; review gate fails open; handoffs rarely trigger |
| Provider integration | 4/10 | Mistral key invalid, Cohere v2 format unverified, Gemini rate-locks within seconds, OpenRouter credits exhausted |
| Memory & retrieval | 6/10 | EngineeringMemory wired; ProjectMapper still dead; no vector store |
| Code-generation quality | 3/10 | Live reproduction produced `SyntaxError`-bearing Python and non-functional JS for "make a calculator" |
| Observability | 7/10 | Structured logs are excellent; missing telemetry for write-stat reconciliation |
| Security | 2/10 | No sandbox; key masking incomplete; `.env` in repo with real keys |
| Test coverage | 3/10 | ~5 test files, mostly state/router; agents and file_manager untested |
| **Overall** | **~4.5/10** | "Useful structural prototype; not production-ready" |

See `07_KNOWN_ISSUES.md` for the full defect list and `12_FUTURE_ROADMAP.md` for the path forward.
