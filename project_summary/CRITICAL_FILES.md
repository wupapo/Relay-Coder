# CRITICAL FILES — Read First Before Touching the Repo

> Open these files (and only these) before making any non-trivial change. Anything not listed here is either auxiliary or covered by the topic markdowns in this folder.

Legend:
- **Importance**: ★★★ load-bearing — breakage = system down; ★★ central — touched on most changes; ★ frequently consulted reference.
- **Risk**: HIGH — silent corruption / data loss / security; MED — wrong behavior; LOW — UX or cosmetic.

---

## Tier 1 — The Orchestration Core

### 1. `relaycoder/core/relay_manager.py` (944 lines)
- **Purpose**: Central orchestration brain. Owns the `_run_loop` state machine, builds providers, instantiates agents per step, performs handoffs, manages checkpoints.
- **Importance**: ★★★
- **Risk**: HIGH — bugs here corrupt every session.
- **Dependencies**: Imports every other major subsystem (`agents/*`, `providers/*`, `engineering/*`, `memory/*`, `workspace/*`, `skills/*`, `core/*`).
- **Why it matters**: Every change to control flow, retry logic, or agent lifecycle goes through this file. The `_decide_next_action` (line 874) and `_run_loop` (line 464) are the only places that decide whether the system codes, debugs, reviews, or stops.
- **Hot spots to know**: `_run_loop` (464), `_run_planning` (567), `_run_coding_step` (644), `_run_review_step` (745) — note the **silent fail-open on max review retries at lines 514–516**.

### 2. `relaycoder/agents/base.py` (378 lines)
- **Purpose**: `BaseAgent` — the shared LLM-call wrapper, prompt assembly, response parsing, code-block & patch extraction, fallback-model retry logic.
- **Importance**: ★★★
- **Risk**: HIGH — the regexes here (`extract_code_blocks` line ~67, `extract_patches` line ~117, `parse_structured_response` line ~136) are the only thing standing between the LLM's text and the file system. They have produced files literally named `.calculator {` and `body {` in past runs.
- **Dependencies**: `ProviderManager`, `ContextAssembler`, `ModelRouter`, `TokenTracker`.
- **Why it matters**: All four agents call into this. Changes affect every code generation.

### 3. `relaycoder/core/state.py` (278 lines)
- **Purpose**: All Pydantic models for state — `TaskState`, `StepResult`, `AgentRole`, `TaskStatus`, `AgentHandoff`, `HandoffReason`, `TokenUsageSnapshot`, `AgentResult`.
- **Importance**: ★★★
- **Risk**: MED — breaking a field name silently corrupts SQLite-stored `state_json` blobs and cripples `resume`.
- **Dependencies**: Pydantic.
- **Why it matters**: Every cross-component contract (orchestrator ↔ agents ↔ store) goes through these types. Field rename = migration required.

---

## Tier 2 — The Provider & Routing Layer

### 4. `relaycoder/providers/provider_manager.py` (273 lines)
- **Purpose**: Registers all providers, picks ordered candidates per request, drives retries across providers.
- **Importance**: ★★★
- **Risk**: HIGH — the candidate selection (`_get_providers_for_request`, ~line 181) is where requests die silently when no provider claims the model.
- **Why it matters**: Provider failure → request failure → task failure. Behavior changes here cascade everywhere.

### 5. `relaycoder/providers/model_router.py` (296 lines)
- **Purpose**: Role-based + complexity-based model selection. Maps `AgentRole.{PLANNER, CODER, DEBUGGER, REVIEWER}` to a preferred model + fallback list.
- **Importance**: ★★★
- **Risk**: MED — `route()` (line 154) can return a model that no registered provider supports. See `07_KNOWN_ISSUES.md` § "Router/provider mismatch."
- **Why it matters**: Wrong routing → wrong model → wrong output quality or 404s.

### 6. `relaycoder/providers/openai_compat.py` (219 lines)
- **Purpose**: HTTP transport for all OpenAI-compatible endpoints (Groq, Gemini-via-OpenAI-proxy, Mistral, Cohere v2, OpenCode/MiniMax).
- **Importance**: ★★★
- **Risk**: HIGH — retry/backoff/error-mapping logic is shared by 5 providers.
- **Why it matters**: A single change here propagates to every non-Anthropic provider.

### 7. `relaycoder/providers/anthropic.py` (252 lines)
- **Purpose**: Direct Anthropic Messages-API implementation (not OpenAI-compatible). Custom `_convert_messages` and `_parse_response`.
- **Importance**: ★★
- **Risk**: MED — only used if `ANTHROPIC_API_KEY` is set (currently empty in `.env`).

### 8. `relaycoder/providers/openrouter.py` (437 lines)
- **Purpose**: OpenRouter aggregator with multi-key rotation, free-tier retry policy, dry-run mode.
- **Importance**: ★★
- **Risk**: MED — multi-key rotation logic is intricate; rate-limit handling is more sophisticated than other providers and breaks subtly.

---

## Tier 3 — The Agents

### 9. `relaycoder/agents/planner.py` (~140 lines)
- **Purpose**: Generates plan steps + Grill-Me clarifying questions. JSON-first, numbered-list fallback.
- **Importance**: ★★
- **Risk**: MED — `_parse_plan` (~line 126) silently drops Grill-Me questions on JSON parse failure (returns `[]`). Plan-step regex fallback is permissive and can produce nonsense steps.
- **Why it matters**: Bad plan = bad execution downstream.

### 10. `relaycoder/agents/coder.py` (275 lines)
- **Purpose**: Code generation agent. Dual-strategy: JSON-structured patches → regex SEARCH/REPLACE fallback.
- **Importance**: ★★★
- **Risk**: HIGH — `_select_relevant_files` (lines 241–264) loads arbitrary files as fallback; `extract_patches` regex misidentifies CSS rules as filenames; patches concatenate without newline separation (`return X)from Y import Z` SyntaxError observed live).

### 11. `relaycoder/agents/debugger.py` (230 lines)
- **Purpose**: Fix errors in already-written files. Validates Python syntax pre-write via `ast.parse`.
- **Importance**: ★★

### 12. `relaycoder/agents/reviewer.py` (214 lines)
- **Purpose**: Quality review. Returns `passed`, `score`, `issues`.
- **Importance**: ★★★
- **Risk**: HIGH — `_parse_review` (~line 155) **defaults to `passed=True, score=75`** if the response contains the word "pass" anywhere, AND the orchestrator separately accepts-as-is after `MAX_REVIEW_RETRIES=2`. Combined effect: most tasks finish "completed" regardless of quality.

---

## Tier 4 — Memory, Workspace, Skills

### 13. `relaycoder/engineering/memory_manager.py` (229 lines)
- **Purpose**: Persistent `EngineeringMemory` — per-session JSON of project goal, current focus, file relationships, known bugs, recent failures.
- **Importance**: ★★
- **Risk**: MED — `get_context_for_agent()` is now wired (via `ContextAssembler`); regressions here silently amnesic agents.

### 14. `relaycoder/core/context_assembler.py` (~120 lines)
- **Purpose**: Concatenates memory + skill context + Grill-Me answers into a single string injected into agent prompts.
- **Importance**: ★★★
- **Risk**: MED — this is the ONLY hook through which `EngineeringMemory` and `SkillLoader` reach the LLM. If it's broken, those subsystems become dead code (which was the state in `auidit.md` before integration).

### 15. `relaycoder/workspace/file_manager.py` (241 lines)
- **Purpose**: Atomic file I/O (write/rename), patch application (string search/replace, fuzzy whitespace fallback), `smart_write` hash-skip, snapshot copy/restore.
- **Importance**: ★★★
- **Risk**: HIGH — bugs here corrupt the workspace. The fuzzy patch fallback (line ~161) and the snapshot exclude-list (line ~214) are both fragile.

### 16. `relaycoder/memory/sqlite_store.py` (278 lines)
- **Purpose**: Default async SQLite persistence for sessions, task states, handoffs, file snapshots, agent logs.
- **Importance**: ★★
- **Risk**: MED — `close()` is now called in the `finally` block (post-audit fix). Schema migrations are unhandled.

### 17. `relaycoder/engineering/workspace_tracker.py` (319 lines)
- **Purpose**: SHA-256 hashing of workspace files for diff generation, write-skip decisions, handoff summaries.
- **Importance**: ★★
- **Risk**: HIGH — `snapshot_hashes` previously hashed `.venv/`, `node_modules/`, `.git/`; the ignore list (lines ~110–113) was added post-audit but uses path-component matching which can over-exclude similarly-named dirs.

---

## Tier 5 — Config, CLI, Logging

### 18. `relaycoder/config.py` (240 lines)
- **Purpose**: Pydantic-Settings loader from `.env`. Holds all API keys, model defaults, paths, thresholds, `providers.yaml` loader.
- **Importance**: ★★★
- **Risk**: HIGH — wrong defaults silently change every run. The `default_model` is `llama-3.3-70b-versatile` (Groq); `fallback_model` is OpenRouter-only and currently HTTP-402-locked.

### 19. `relaycoder/main.py` (538 lines)
- **Purpose**: Click CLI. Commands: `run`, `resume`, `status`, `list`, `rollback`, `config`, `providers`, `skills`, `memory`.
- **Importance**: ★★
- **Risk**: MED — `config` command only lists 4 of 8 providers (UI bug; see `07_KNOWN_ISSUES.md`). `run` accepts no API keys → falls through to dry-run.

### 20. `relaycoder/utils/logger.py` (~70 lines)
- **Purpose**: Structlog setup, sensitive-value masking.
- **Importance**: ★
- **Risk**: HIGH (security) — regex-based key masking historically only matched OpenAI/Anthropic/OpenRouter formats; Groq (`gsk_`) and Gemini (`AIzaSy`) leaked in plaintext. Audit fix proposed but verify locally.

---

## Files You Can Usually Ignore

- `relaycoder/core/openrouter_client.py` (328 lines) — **orphaned** legacy duplicate of `providers/openrouter.py`. Not imported by anything except its own test file.
- `relaycoder/core/task_queue.py` (~140 lines) — **orphaned**; `TaskQueue` class is instantiated in `RelayManager.__init__` but never used.
- `relaycoder/workspace/project_mapper.py` (266 lines) — **orphaned** AST-based project analyzer; designed but never wired.
- `relaycoder/memory/redis_store.py` — only used if `REDIS_URL` env var is set; default path is SQLite.
- `tests/` — partial coverage. Useful for `test_state.py` and `test_model_fallback.py` understanding; the rest is patchy.

---

## Quick Recipe — "I need to change X"

| Goal | Files to read & potentially touch |
|------|-----------------------------------|
| Add a new provider | `providers/base.py`, `providers/openai_compat.py`, `core/relay_manager.py:56` (provider registration), `config.py` |
| Fix orchestration logic | `core/relay_manager.py`, `core/state.py` |
| Change agent prompt | `agents/<agent>.py` only — prompts are constructed inline |
| Fix patch-extraction bug | `agents/base.py` (regex), `workspace/file_manager.py` (application) |
| Tighten reviewer | `agents/reviewer.py` (`_parse_review`), `core/relay_manager.py:514` (MAX_REVIEW_RETRIES behavior) |
| Add structured-output / JSON-mode | `providers/openai_compat.py:93` (`complete`), `agents/base.py:208` (`call_llm`), each `providers/*.py` to override per-API |
| Change routing strategy | `providers/model_router.py` |
| Persist new field | `core/state.py`, `memory/sqlite_store.py` schema (no migrations exist), `engineering/project_state.py` if engineering memory |
