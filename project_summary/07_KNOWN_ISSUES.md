# 07 — Known Issues

> This is the **authoritative defect catalogue**. Supersedes `auidit.md`, `auidit1.md`, `full_system_audit.md`, and `version1.5.md`.
> Severity: **CRITICAL** (corrupts output / silently fails) → **HIGH** → **MEDIUM** → **LOW** (cosmetic).
> Last verified: 2026-05-27 via live reproduction `session reproX01`.

---

## Tier 1 — CRITICAL (Cause the Visible Quality Failures)

### KI-001 — Silent fail-open in review loop (orchestrator overrides reviewer)
- **Where**: `relaycoder/core/relay_manager.py:514–517`
- **Symptom**: Task reported `status="completed"` even when ReviewerAgent returned `passed=False` on every retry.
- **Code**:
  ```python
  if review_retries > self.MAX_REVIEW_RETRIES:    # MAX_REVIEW_RETRIES = 2
      logger.warning("max_review_retries", retries=review_retries)
      state.status = TaskStatus.COMPLETED  # Accept as-is   ← here
      break
  ```
- **Evidence**: `logs/relaycoder_06bce7671215.log` lines 111–123 — `review_completed passed=False` × 3 then `max_review_retries warning` then `task_finished status=completed`.
- **Impact**: Users see "✅ COMPLETED" on broken projects. This is the single most damaging bug for perceived quality.
- **Fix**: Either propagate `status=NEEDS_REWORK`, surface in CLI summary with explicit non-zero exit code, or refuse to complete after N failed reviews unless `--accept-broken` flag is passed.

### KI-002 — Reviewer parser default-passes on JSON failure
- **Where**: `relaycoder/agents/reviewer.py:155–180` (`_parse_review`)
- **Symptom**: Malformed Reviewer responses → heuristic fallback `passed = "pass" in content.lower() and "fail" not in content.lower()`, returns `ReviewResult(passed=…, score=75)` with no explicit issues.
- **Evidence**: Live reproduction `reproX01` showed `review_completed issues=0 passed=False score=50` × 2 (the explicit default-fail path when JSON missing) and `issues=10 passed=False score=65` × 1 (the parse-succeeded path).
- **Impact**: When Reviewer LLM gets cut off or returns malformed JSON, the gate is bypassed. Combined with KI-001 makes the review process toothless.
- **Fix**: Use provider-native JSON mode (Groq + OpenAI + Gemini all support `response_format={"type":"json_object"}`); if parse fails → mark `passed=False, score=0, issues=["could not parse review"]` and surface to orchestrator.

### KI-003 — Code-block extraction misidentifies CSS as filename
- **Where**: `relaycoder/agents/base.py` (`extract_code_blocks`, regex around line 67)
- **Symptom**: Files literally named `.calculator {`, `body {`, `<!DOCTYPE html>`, ``` ` ```, `from flask import Flask, render_template` created in `workspace/`.
- **Evidence**:
  - `workspace/session_06bce7671215/.calculator {` (size 715 bytes)
  - `workspace/session_25fe17b05040/` has 5 such phantom files
  - Log: `file_written path=".calculator {" size=715` at `T+68.440s` in session 06bce7671215.
- **Root cause**: When LLM emits a CSS block without proper fencing (e.g., outputs ``` ``` followed by `.calculator { … }` instead of `.calculator { … }` inside a ` ```css filename.css ` block), the regex's permissive filename capture pulls the first non-fence line as the filename.
- **Impact**: Phantom files persist in workspace, included in subsequent prompts, snapshots, hash baselines forever.
- **Fix**: Tighten the filename regex to reject `[{}<>]` characters; better — prefer structured JSON `new_files` over fenced-block parsing entirely.

### KI-004 — Patch concatenation produces SyntaxError
- **Where**: `relaycoder/workspace/file_manager.py:147–172` (`apply_patch`)
- **Symptom**: Generated `app/routes.py` contains:
  ```python
  return render_template('calculator.html')from . import app
  ```
  (one line — no newline between `return` and `from`). This is a Python `SyntaxError`.
- **Evidence**: `workspace/session_reproX01/app/routes.py` lines 5–6, live reproduction 2026-05-27.
- **Root cause**: Patch SEARCH text matched an empty/partial region; REPLACE concatenated without ensuring newline separators around the boundary.
- **Impact**: Generated Python won't import. Calculator non-functional.
- **Fix**: After patch application, validate with `ast.parse` *before* writing; also normalise patch boundaries to always include surrounding newlines.

### KI-005 — Single-model convergence under provider failure
- **Where**: cascade through `providers/model_router.py:154`, `providers/provider_manager.py:_get_providers_for_request`, `agents/base.py:call_llm` fallback loop
- **Symptom**: Despite role-based routing, when Mistral key is invalid, OpenRouter is out of credits, Gemini is rate-limited, and Cohere is unused, all four agent roles converge on `llama-3.3-70b-versatile` (Groq). Users perceive "only the Coder agent is doing anything" because every role sounds the same.
- **Evidence**: `logs/relaycoder_06bce7671215.log` lines 28–31, 47–50: repeated `fallback_model_success: <X> → llama-3.3-70b-versatile` across roles.
- **Impact**: Roles lose specialisation. Cheap-for-the-job models like Gemini Flash-Lite for review never get used. Output quality drops to "Llama 70b answering everything in one role's voice."
- **Fix**: Health monitoring per role; refuse to demote a role's primary model below a quality threshold; warn the user if >1 role has converged on the same fallback.

---

## Tier 2 — HIGH (Cause Wrong Behaviour or Silent Data Loss)

### KI-006 — `_select_relevant_files` loads arbitrary first file
- **Where**: `relaycoder/agents/coder.py:241–264, fallback at ~269 (`if is_explicit or len(relevant) < 1`)
- **Symptom**: When no file in `state.current_files` matches the step description, Coder loads one arbitrary file (the first iteration order) into the prompt.
- **Impact**: Wrong context → off-target patches. Especially harmful when the dict iteration order happens to surface an `__init__.py` or a log file.
- **Fix**: If no match, send *no* files; let LLM ask or fall back to manifest-only context.

### KI-007 — Reviewer reads full files, not diffs
- **Where**: `relaycoder/agents/reviewer.py:117–153` (`_build_prompt`)
- **Symptom**: Reviewer reads up to 8 KB of workspace files per review. On a multi-iteration review loop, the same tokens are paid repeatedly.
- **Impact**: Token waste; cap at 8 KB means large files are truncated mid-function → review misses defects.
- **Fix**: Pass `WorkspaceTracker.generate_unified_diff(baseline, current)` only. Already implemented (`workspace_tracker.py:235`), just not wired into Reviewer.

### KI-008 — Router returns model not supported by any provider
- **Where**: `relaycoder/providers/model_router.py:154` (`route`)
- **Symptom**: `RoutingDecision(model="codestral-latest")` returned when Mistral is the only provider that supports Codestral, but Mistral key is bad. `ProviderManager.complete()` walks providers, finds none can serve the model healthily → returns failure. Agent enters fallback path.
- **Impact**: Wasted round-trip per agent invocation; failure-recovery latency compounds.
- **Fix**: `ModelRouter.route()` should accept the live `ProviderManager` health snapshot and avoid returning models whose only supporter is COOLDOWN/DISABLED. Or, ProviderManager could push back a list of "currently usable models" the router intersects with.

### KI-009 — WorkspaceTracker disconnected from FileManager
- **Where**: `relaycoder/workspace/file_manager.py:write_file` vs `relaycoder/engineering/workspace_tracker.py:write_stats`
- **Symptom**: Every final log shows `writes_total=0, writes_skipped=0`, despite many `file_written` log entries.
- **Evidence**: `logs/relaycoder_06bce7671215.log:123` and `reproX01` final log — both `writes_total=0`.
- **Impact**: Telemetry lies; "smart_write skipped redundant writes" claim is invisible/unmeasurable.
- **Fix**: After every `FileManager.write_file` / `apply_patch`, call `workspace_tracker.record_write(rel_path, was_skipped=…)`.

### KI-010 — Empty file write then patch (wasteful pattern)
- **Where**: `relaycoder/agents/coder.py` strategy 1 → file_manager.write_file with empty content
- **Symptom**: `app/static/script.js` written as `size=0`, then patched in the next debug step to `size=1067`.
- **Evidence**: `reproX01` log T=64s `file_written script.js size=0` then T+8s `file_written script.js size=1067` after debug patch.
- **Impact**: Two LLM round-trips for one file. Wastes free-tier quota.
- **Fix**: Coder must not emit empty new_files; if content unknown, skip the write and emit a subsequent patch.

### KI-011 — Templates written to wrong directory
- **Where**: Coder agent prompt does not specify Flask template-folder convention; LLM places `templates/calculator.html` at workspace root instead of inside the Flask package (`app/templates/`).
- **Symptom**: Calculator HTML exists but Flask cannot render it (`TemplateNotFound`).
- **Evidence**: `reproX01` has `templates/calculator.html` (workspace root) and `app/` (Flask package) but no `app/templates/` — runtime 500.
- **Impact**: Generated app does not run.
- **Fix**: Add framework-aware constraints to Coder prompt or to the `backend_development` skill (e.g. "Flask templates live in `<package>/templates/`").

### KI-012 — Debugger marks ALL errors resolved on any success
- **Where**: `relaycoder/core/relay_manager.py:_run_debug_step` lines ~731–735
  ```python
  if result.success:
      for err in state.known_errors:
          if not err.resolved:
              err.resolved = True
  ```
- **Symptom**: One successful debug step marks every unresolved error as resolved, even ones not addressed.
- **Impact**: Errors silently disappear from tracking; subsequent re-occurrence doesn't trigger another debug pass; reviewer sees "no errors" but code is still broken.
- **Fix**: Track per-error fix attribution via `step.errors_fixed: list[str]` and mark only those resolved.

### KI-013 — Cohere v2 response format inheritance
- **Where**: `relaycoder/providers/cohere.py` — no `_parse_response` override
- **Symptom**: If Cohere is ever invoked, the parent `OpenAICompatProvider._parse_response` expects `choices[0].message.content`. Cohere v2 returns `message.content[0].text` (list of typed content blocks).
- **Evidence**: No log line shows Cohere being invoked (routing always degrades to Groq before reaching it). When tested manually, response parsing returns empty content but `success=True`.
- **Impact**: Cohere would always return "successful empty responses" once routing reaches it.
- **Fix**: Override `_parse_response` in `CohereProvider` to extract `message.content[0].text` and Cohere-specific usage fields.

### KI-014 — Cohere config command UI omits 4 providers
- **Where**: `relaycoder/main.py:320–330` (`config` command provider list)
- **Symptom**: `relaycoder config` shows only OpenRouter / Anthropic / OpenAI / OpenCode. Groq, Gemini, Mistral, Cohere — even when configured — are absent.
- **Evidence**: live `relaycoder config` output with `.env` containing all 4 keys.
- **Impact**: User cannot verify provider config via CLI.
- **Fix**: Add the missing 4 to the conditional block.

### KI-015 — Grill-Me questions discarded on Planner JSON parse failure
- **Where**: `relaycoder/agents/planner.py:_parse_plan` fallback branch (~line 147 returns `steps, "", []`)
- **Symptom**: When Planner's response is malformed JSON, fallback regex extracts plan steps from a numbered list but **returns zero questions**, so Grill Me never runs even though the LLM may have included questions.
- **Impact**: Ambiguity-resolution feature silently degraded on weaker models.
- **Fix**: Even in fallback, scrape questions via secondary regex (`r"^\s*[Q\?]:?\s*(.+)$"`).

### KI-016 — No structured output enforcement across providers
- **Where**: `relaycoder/agents/base.py:208` (`call_llm` passes `response_format` parameter through; most providers drop it)
- **Symptom**: Every agent relies on prompt-only JSON. When the LLM ignores the prompt format, parsing fails silently.
- **Impact**: Root cause of half of Tier 1 — KI-002, KI-003, KI-004 all depend on parsing what the LLM happened to emit.
- **Fix**: Implement JSON-mode propagation in each provider (Groq, OpenAI, Gemini support `response_format={"type":"json_object"}`); fall back to tool calling on providers that support it (all four primary providers do).

### KI-017 — Workspace baseline includes itself after multiple runs
- **Where**: `relaycoder/engineering/workspace_tracker.py:_baseline` reset paths
- **Symptom**: Phantom files from past sessions (like `.calculator {`) become part of the baseline; their hash never changes; no future diff detects them; they appear in subsequent file selections forever.
- **Impact**: Compounding workspace pollution across sessions if `workspace_mode="flat"`.
- **Fix**: Add a phantom-file detector that flags filenames containing unusual characters and either renames or refuses them at write time.

### KI-018 — `relaycoder/utils/logger.py` masking incomplete
- **Where**: `utils/logger.py` `_mask_sensitive` regex set
- **Symptom**: Historically only matched `sk-or-v1-`, `sk-ant-`, `sk-proj-`, `sk-`. Did NOT match `gsk_…` (Groq) or `AIzaSy…` (Gemini) or Mistral / Cohere formats.
- **Evidence**: `full_system_audit.md` § Issue 8. Re-verify locally with `grep -E "gsk_|AIzaSy" logs/*.log`.
- **Impact**: Free-tier API keys leak into logs if payloads are ever dumped.
- **Fix**: Add explicit regex per provider format; or better, scrub the raw payload through a `redact_keys_in_request` helper before logging.

### KI-019 — CodeExecutor has no sandbox; dangerous-command regex only
- **Where**: `relaycoder/workspace/executor.py:execute_python` lines ~63–147 (`check_dangerous_command` lines ~89–96)
- **Symptom**: Generated Python is executed directly via `asyncio.create_subprocess_exec` on the host. The "safety net" is a regex against patterns like `rm -rf`, `curl | bash`. Python-level filesystem nukes (`shutil.rmtree('/')`), socket calls, etc., are unblocked.
- **Impact**: A hallucinating model can destroy the host. `ALLOW_CODE_EXECUTION=true` is the default.
- **Fix**: Disable host execution by default; require explicit Docker / gVisor isolation. Alternatively, run inside a `multiprocessing` worker with `resource.setrlimit` caps + `seccomp` if on Linux.

---

## Tier 3 — MEDIUM (Wrong UX or Resource Waste)

### KI-020 — Orphan modules increase cognitive load
- `core/openrouter_client.py` (328 lines) — legacy duplicate of `providers/openrouter.py`.
- `core/task_queue.py` (~140 lines) — instantiated but never used.
- `workspace/project_mapper.py` (266 lines) — AST analyser designed but unwired.
- **Fix**: Delete or move to `attic/` with docstring explaining why.

### KI-021 — No migrations / schema versioning
- **Where**: `memory/sqlite_store.py`, `engineering/project_state.py`
- **Symptom**: Renaming any persisted field breaks old sessions silently.
- **Fix**: Add a `schema_version` column + a tiny migrations table; bump in `ProjectState`.

### KI-022 — Token tracker not consulted before LLM call
- **Where**: `agents/base.py:call_llm` doesn't pre-check `token_tracker.get_remaining_tokens` before calling `provider.complete` with `max_tokens=6000`.
- **Symptom**: First call of a fresh session could already blow past budget on small-context models if `max_tokens` exceeds remaining headroom.
- **Fix**: Read `get_remaining_tokens(model)` and clamp `max_tokens` before submitting.

### KI-023 — `_perform_handoff` always sets `to_agent=CODER`
- **Where**: `relaycoder/core/relay_manager.py:833` (`to_agent=AgentRole.CODER`)
- **Symptom**: Handoff log always shows transitioning *to* CODER regardless of which agent is about to run after the handoff.
- **Fix**: Compute `to_agent` from `_decide_next_action` result.

### KI-024 — Engineering memory not session-isolated when manager mutated
- **Where**: `engineering/memory_manager.py` — `set_architecture_summary`, `set_current_focus` mutate `self.state` without specifying session
- **Symptom**: If two sessions interleaved within one process (rare today, easy with future API), they'd clobber each other's state.
- **Fix**: Make `EngineeringMemory` instance per-session, or change setters to take `session_id` and persist immediately.

### KI-025 — No timeout on the entire task
- **Where**: `relaycoder/core/relay_manager.py:_run_loop`
- **Symptom**: A task can spin for 50 steps × N-second LLM calls = many minutes / hours if providers are slow. There's no overall task-level timeout.
- **Fix**: Add `--timeout 300s` CLI flag → `asyncio.wait_for(self._run_loop(state), timeout=…)`.

### KI-026 — Logging logger doesn't include session_id consistently
- **Where**: `utils/logger.py:setup_logging` adds session_id to file path but log lines don't always carry it
- **Symptom**: Filtering by session is by filename, not by content. Cross-session log analysis requires concatenation.
- **Fix**: `structlog.contextvars.bind_contextvars(session_id=sid)` at session start.

### KI-027 — No reproducible-run seed
- **Where**: Provider `temperature` set per agent but no `seed` parameter.
- **Symptom**: Same prompt → different output. Hard to debug.
- **Fix**: Where supported (Groq, OpenAI, OpenRouter), pass `seed=42` for deterministic re-runs.

### KI-028 — `_next_model()` rotates blindly
- **Where**: `relay_manager.py:326–342`
- **Symptom**: Cycles through `[default, fallback, budget]` modulo. If `fallback_model` is `google/gemma-4-31b-it:free` (OpenRouter-only) and OpenRouter is 402-locked, handoff rotates to a model nobody can serve.
- **Fix**: Filter rotation to models that at least one healthy provider can serve.

### KI-029 — `ContextAssembler` token budgets are advisory only
- **Where**: `core/context_assembler.py:24–26` constants `MAX_MEMORY_TOKENS=400`, etc.
- **Symptom**: Lengths are not enforced; the assembled string can blow past the supposed cap.
- **Fix**: Truncate per section after assembly.

### KI-030 — `ProjectMapper` defined but never invoked
- **Where**: `workspace/project_mapper.py`
- **Symptom**: AST-based file relationship + import graph never populates `ProjectState.file_relationships`. Engineering memory has no real file-graph awareness.
- **Fix**: Either wire `ProjectMapper.scan_project()` into `_run_loop` at session start + post-checkpoint, or delete the module.

---

## Tier 4 — LOW / Cosmetic

### KI-031 — `requirements.txt` may omit `pyyaml`
- See `full_system_audit.md` § Issue 11. Verify with `grep -i yaml requirements.txt`.

### KI-032 — README claims "JSON-schema patching" works
- README line 15: misleading — Pydantic patching is partly wired but provider-side enforcement is not.

### KI-033 — `relaycoder providers` command shows ✅/❌ but not why disabled
- **Where**: `main.py:providers` table.
- **Fix**: Add a "reason" column for disabled providers.

### KI-034 — No `--version` exposes Git SHA
- Useful for "which version are we running?" in long-lived sessions.

---

## Architectural Risks (Not Bugs, But Need Awareness)

| Risk | Why it matters | Mitigation strategy |
|------|----------------|---------------------|
| Single asyncio loop | Any blocking I/O bug freezes everything (see history of `input()` bug). | Audit for sync calls; add `asyncio.create_task` for fire-and-forget logging. |
| Single SQLite file | Multi-process / multi-host scaling impossible. | Move to Postgres + per-session row partitioning. |
| Regex-based code parsing | Fragile; the cause of most quality bugs. | Switch to JSON mode + Pydantic-validated tool calls. |
| Workspace files executed on host | Security catastrophe waiting. | Sandbox or remove `ALLOW_CODE_EXECUTION` default. |
| Reviewer/Orchestrator contract unclear | Reviewer can fail without consequence. | Make reviewer authoritative with explicit overrides only. |
| Multi-provider routing without health-aware routing | Degrades quality silently under partial outage. | Push health into router; surface degradation to user. |
| No vector / semantic retrieval | Doesn't scale to multi-thousand-file repos. | Add SQLite-vec or LanceDB after structured-output overhaul. |

---

## Test Coverage Gaps (`tests/`)

| Subsystem | Coverage |
|-----------|---------:|
| `core/state.py` | OK |
| `core/token_tracker.py` | OK |
| `core/relay_manager.py` | Partial (`test_relay_manager.py` covers happy path) |
| `core/openrouter_client.py` | OK but module is **orphan** |
| `providers/model_router.py` | `test_model_fallback.py` exists |
| `providers/provider_manager.py` | None |
| `providers/<each provider>.py` | None |
| `agents/*.py` | None |
| `workspace/file_manager.py` | None |
| `workspace/checkpoint.py` | None |
| `engineering/*.py` | None |
| `skills/*.py` | None |

The agents and file_manager — the components most likely to break — have no tests. This is the biggest reliability gap after KI-001.
