# 12 — Future Roadmap

## 0. Reading Order

If you have 5 minutes: skip to **§ 1 (P0 fixes)**.
If you have an afternoon: § 1 + § 2 (Reliability redesign).
If you're planning the next major version: read in order.

## 1. P0 — Stop-the-Bleed (Immediate, 1–2 days each)

These fix the *visible* user-facing failures. Order matters; each builds on the previous.

### P0.1 — Restore truthful task status
**Fixes**: KI-001 (silent fail-open).
**Change**:
1. In `relay_manager.py` `_run_review_step` flow, when `MAX_REVIEW_RETRIES` is exceeded:
   ```python
   state.status = TaskStatus.NEEDS_REWORK    # new enum value
   state.metadata["review_failure_reason"] = "max_review_retries"
   ```
2. CLI `_print_task_summary` shows a red panel with the reviewer's last `issues[]`.
3. `relaycoder run` exits **2** when status is `NEEDS_REWORK`.
4. Add a `--accept-broken` flag for users who want the prior behaviour.

### P0.2 — Enforce JSON output across providers
**Fixes**: KI-002, KI-003, KI-004, KI-016 in one stroke.
**Change**:
1. In `BaseAgent.call_llm`, when `response_format={"type":"json_object"}` is requested, validate the provider supports it; if not, fall back to tool-calling (also fall back to prompt-only as a final option, logged loudly).
2. In each provider subclass, implement `supports_json_mode() -> bool`. Groq + OpenAI + Gemini-shim return True; Anthropic returns True via tool-call shim; Cohere v2 returns True (`response_format` parameter).
3. Add **Pydantic-validated parsing** in `agents/base.py`:
   ```python
   try:
       return CoderResponse.model_validate_json(content)
   except ValidationError as e:
       # log, mark step failed, no silent fallback
   ```
4. Delete `extract_code_blocks` / `extract_patches` regexes — they become emergency-only fallbacks.

### P0.3 — Surface single-model convergence
**Fixes**: KI-005 visibility.
**Change**:
1. `RelayManager._make_agents` records per-role `actual_model` after first successful call.
2. After the run, log: `single_model_convergence rate=<N_roles_on_same_model>/4`.
3. CLI summary prints a warning panel when ≥3 roles converged.

### P0.4 — Rotate / replace dead provider keys
- Rotate `MISTRAL_API_KEY` (currently HTTP 401).
- Top up OpenRouter or remove from chain (currently HTTP 402).
- Add a `relaycoder doctor` subcommand that pings every configured provider with a 1-token request and prints PASS/FAIL.

### P0.5 — Tighten patch application
**Fixes**: KI-004.
**Change**:
1. In `FileManager.apply_patch`:
   - After search/replace, validate Python files via `ast.parse` *before* writing.
   - Normalise patch boundaries: ensure SEARCH starts/ends at a line boundary, REPLACE preserves line endings.
2. If `ast.parse` fails, return error to caller (Coder/Debugger surfaces as `state.known_errors`).

## 2. P1 — Reliability Redesign (1–2 weeks)

### P1.1 — Role-aware provider routing with health gating
**Fixes**: KI-005, KI-008.
**Change**:
- `ModelRouter.route()` accepts current `ProviderManager` health snapshot.
- Router never returns a model whose *only* supporter is COOLDOWN / DISABLED.
- New decision: if no role-suitable model is available → log `role_degraded` + return cheapest healthy model + flag the role as "degraded" so Reviewer can be more cautious.

### P1.2 — Diff-based reviews
**Fixes**: KI-007.
**Change**:
- `ReviewerAgent._build_prompt` takes a unified diff from `WorkspaceTracker.generate_unified_diff(baseline, current)` instead of full files.
- For new files (no baseline), include up to 200 lines of content.
- Reviewer prompt: "Focus on what changed; flag issues only in the diff or in files immediately referenced by it."

### P1.3 — Per-error fix attribution
**Fixes**: KI-012.
**Change**:
- `DebuggerAgent.execute` returns `errors_fixed: list[str]` in `AgentResult`.
- Orchestrator only marks specific errors resolved.

### P1.4 — Coder file-selection rewrite
**Fixes**: KI-006.
**Change**:
- `_select_relevant_files` uses TF-IDF over filename + path tokens vs step description tokens.
- No arbitrary fallback — if nothing scores above threshold, include no files (let model ask).
- Bonus: pull in files mentioned in the step description by literal substring.

### P1.5 — WorkspaceTracker write reconciliation
**Fixes**: KI-009.
**Change**:
- `FileManager.write_file` invokes `workspace_tracker.record_write(rel_path, was_skipped)`.
- Final log shows true counts; CLI summary too.

### P1.6 — Reviewer authoritative; orchestrator advisory
**Fixes**: KI-001 architecturally.
**Change**:
- Orchestrator may *request* re-review (e.g. retry up to 2× with patched coder prompt) but cannot *override* the verdict.
- After final review fail, exit with `NEEDS_REWORK`.

### P1.7 — Add `--budget-tokens N` cap
**Fixes**: KI-022, KI-025 partial.
**Change**:
- Configurable via env `TASK_TOKEN_BUDGET=200000`.
- Each agent invocation accumulates against this; when within 10%, force a handoff to a cheaper model or halt with `BUDGET_EXCEEDED`.

### P1.8 — Add `--max-runtime SECS` cap
**Fixes**: KI-025.
**Change**: wrap `_run_loop` in `asyncio.wait_for(..., timeout=…)`.

### P1.9 — Provider key masking
**Fixes**: KI-018.
**Change**:
- Add regex for Groq (`gsk_[A-Za-z0-9]{40,}`), Gemini (`AIzaSy[A-Za-z0-9_-]{33}`), Mistral, Cohere.
- Or move to a centralised `redact_payload()` helper called before any `logger.debug(payload=…)`.

### P1.10 — Delete or wire orphan modules
**Fixes**: KI-020, KI-030.
**Change**:
- Delete `core/openrouter_client.py` + its test (they're duplicates).
- Either wire `core/task_queue.py` into the loop for dependency-aware execution, or delete it.
- Either wire `workspace/project_mapper.py` to populate `ProjectState.file_relationships`, or delete it.

## 3. P2 — Production Readiness (1–3 months)

### P2.1 — Sandbox the executor
**Fixes**: KI-019.
- Default to disabled host execution.
- Provide a Docker-based executor: `docker run --rm --network=none -v <workspace>:/work -w /work python:3.11-slim python <script>`.
- Document a Linux gVisor / Podman alternative.

### P2.2 — Schema versioning + migrations
**Fixes**: KI-021.
- Add `schema_version INTEGER` to `task_states` and `project_state`.
- Migration files in `relaycoder/memory/migrations/<NNNN>_<desc>.py` (a la Alembic-lite).
- On startup, run pending migrations; bump version.

### P2.3 — Session-scoped EngineeringMemory
**Fixes**: KI-024.
- `EngineeringMemory` becomes per-session (constructor takes `session_id`).
- Single global registry to look it up.

### P2.4 — Replace SQLite with Postgres (optional)
- Wrap async DB driver behind an `AsyncEngine` abstraction.
- Keep SQLite as the default for local dev.

### P2.5 — Add observability
- Bind `session_id`, `task_id` as structlog contextvars at run start.
- Add a metrics emitter (Prometheus client) with counters/gauges from `08_DEBUGGING_GUIDE.md`.
- Tracing: optional OpenTelemetry spans per agent execute and per provider request.

### P2.6 — Add semantic retrieval
- `sqlite-vec` (or `lancedb`) as an embedding store.
- Embed each file's chunks at write time; replace `_select_relevant_files` with vector search.
- Embedding provider via `providers/` (Cohere has cheap embeddings; OpenAI / Gemini also).

### P2.7 — Multi-session multiplexing
- Refactor `RelayManager` so a single process can serve N concurrent sessions.
- Per-session: workspace, EngineeringMemory, agents.
- Shared: ProviderManager (with concurrency limits), ModelRouter, SkillRegistry.

### P2.8 — JSON-Schema tool-calling for all providers
- Once P0.2 is in: extend each provider with a `tools` parameter that maps to native tool-calling API.
- Agents define their tools as Pydantic models (apply_patch, write_file, ask_user, etc.).
- Eliminates patch-format parsing entirely.

## 4. P3 — New Capabilities (long-term)

### P3.1 — Cross-session memory reuse
- After session completes, distil EngineeringMemory into a short "lessons" document keyed by project signature (file structure hash).
- New sessions on similar projects load relevant lessons via vector search.

### P3.2 — User-in-the-loop checkpoints
- Optional CLI prompt at each completed step ("apply / skip / abort").
- Web UI (Textual / FastAPI) for richer interaction.

### P3.3 — Multi-agent parallel execution
- TaskQueue is finally wired in.
- Independent steps run in parallel (e.g., frontend + backend agents).
- Requires merge / conflict resolution at write time.

### P3.4 — Pluggable agents
- Register agents via `entry_points` (`relaycoder.agents`).
- Allow third-party agents (security_reviewer, accessibility_auditor, perf_profiler).

### P3.5 — Hosted mode
- HTTP/gRPC API over `RelayManager`.
- Auth, rate limiting, billing.
- Workspace per tenant in S3 (or local).
- This is a long-term vision; production-readiness from P2 is a prerequisite.

## 5. Refactor Targets (Tech Debt)

- **`relay_manager.py` is 944 lines** — extract `_run_planning`, `_perform_handoff`, the handoff summary builder, and `_decide_next_action` into separate modules.
- **`providers/openrouter.py` is 437 lines** with multi-key state, retry logic, dry-run mocks. Split into 3 files.
- **`agents/base.py` regexes** (`extract_code_blocks`, `extract_patches`) — should become pluggable strategies, each with its own tests.
- **`workspace/file_manager.py` patch path** — needs an AST-aware patcher for Python (e.g., libcst) for the cases regex can't handle safely.

## 6. Monitoring Systems (Future)

| What to monitor | Why | How |
|-----------------|-----|-----|
| Reviewer accept-as-is rate | Track quality regression | Prometheus counter `relaycoder_review_accept_as_is_total` |
| Average wall time per task | Detect provider slowdowns | Histogram `relaycoder_task_duration_seconds` |
| Tokens per task | Cost containment | Histogram `relaycoder_task_tokens` |
| Single-model convergence ratio | Detect provider outages affecting routing | Gauge `relaycoder_single_model_convergence_ratio` |
| Phantom-file count per session | Detect regex regression | Counter `relaycoder_phantom_files_total` |
| Provider 4xx/5xx rates | Provider health | Counter `relaycoder_provider_errors_total{provider, status}` |
| Active sessions | Capacity planning | Gauge `relaycoder_active_sessions` |

## 7. Retrieval Upgrades

- **Phase A** (after P0.2): Use the file-relationship graph from `ProjectMapper` (once wired in P1.10) for `_select_relevant_files`. Pull in dependees + dependents of explicitly mentioned files.
- **Phase B** (P2.6): Embed code chunks; vector search for relevance.
- **Phase C**: Hybrid — graph + embeddings + recent-edit-recency.

## 8. Orchestration Upgrades

| Upgrade | Effect |
|---------|--------|
| **DAG-aware planner** | Replace linear `pending_tasks` list with a DAG; identify parallelisable nodes. |
| **Task-decomposition retry** | If Coder fails on a step 3× consecutively, ask Planner to subdivide that step. |
| **Reviewer-driven plan adjustment** | When Reviewer rejects, it produces *concrete* new pending tasks (not just "fix review issue"). |
| **Conditional handoffs** | Handoff to a more capable model when complexity or error count spikes, not just on token threshold. |
| **Backtracking** | If a step fails after retries, rollback workspace to last known-good checkpoint and re-attempt with different model/prompt. |

## 9. Sustainability Roadmap (Free-Tier Edition)

| Risk | Mitigation |
|------|------------|
| Provider key gets revoked overnight | `relaycoder doctor` cron that pings + opens an issue / sends alert |
| Free-tier limits change | Provider abstraction includes per-tier metadata; surfaces "you're at 80% of tier" warning |
| All free providers go paid | Document migration path to local models (Ollama / vLLM) |
| Single-vendor outage cascades | Health gating + role-degradation (P1.1) keeps system limping |

## 10. The Ideal End State (one paragraph)

A user runs `relaycoder run "<task>"`. The Planner — backed by Gemini's huge context — decomposes the task. The Coder — backed by Codestral with **structured tool calls** — emits `apply_patch` and `write_file` invocations that the orchestrator executes deterministically (no regex). Each step is checkpointed; semantic search retrieves the right files; the Debugger fixes errors with AST awareness; the Reviewer reads only the diff and either passes or returns concrete pending tasks. If the Reviewer fails 3× consecutively, the orchestrator exits with `NEEDS_REWORK` and a clear summary. Tasks run inside a sandboxed executor. The whole thing emits Prometheus metrics, OpenTelemetry spans, and structured logs. Multiple concurrent sessions share one process. Costs are predictable. Quality is measurable.

That's the vision. The current state is "the skeleton is right; the tendons aren't connected yet."
