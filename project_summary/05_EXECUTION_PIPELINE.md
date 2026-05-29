# 05 — Execution Pipeline

## 1. End-to-End Request Lifecycle

```
[user] ─► relaycoder run "make a calculator on web using flask…" --session calc01
                                  │
                                  ▼
┌────────────────────────────────────────────────────────────────────────────┐
│ STAGE 1 — CLI Entry (main.py:run)                                          │
│   • banner, sanitize_task_input, setup_logging(session_id=calc01)          │
│   • instantiate RelayManager(settings)                                     │
│   • print config panel (providers, skills, workspace, mode)                │
│   • state = asyncio.run(relay.run_task(task, session_id="calc01"))         │
└────────────────────────────────────────────────────────────────────────────┘
                                  │
                                  ▼
┌────────────────────────────────────────────────────────────────────────────┐
│ STAGE 2 — Run-task setup (RelayManager.run_task)                           │
│   • store.initialize() — opens aiosqlite                                   │
│   • _setup_workspace(sid) — workspace/session_calc01/                      │
│   • engineering_memory.load(sid) — data/project_state_calc01.json          │
│   • workspace_tracker.set_baseline(snapshot_hashes(workspace_dir))         │
│   • state = TaskState(task_goal=…, status=PLANNING, session_id=calc01)     │
│   • store.save_session, store.save_state                                   │
│   • return await _run_loop(state)                                          │
└────────────────────────────────────────────────────────────────────────────┘
                                  │
                                  ▼
┌────────────────────────────────────────────────────────────────────────────┐
│ STAGE 3 — _run_loop — Planning phase                                       │
│   agents = _make_agents(current_model)                                     │
│   ├── PlannerAgent(client=PM, model=router.route(PLANNER).model, …)        │
│   ├── CoderAgent (model=router.route(CODER).model, file_manager, executor) │
│   ├── DebuggerAgent (model=router.route(DEBUGGER).model, file_manager, …)  │
│   └── ReviewerAgent (model=router.route(REVIEWER).model, …)                │
│                                                                            │
│   _run_planning(state, agents):                                            │
│      step = StepResult(description="Plan task execution", IN_PROGRESS,     │
│                         agent_role=PLANNER)                                │
│      result = await planner.execute(state)                                 │
│      if not result.plan_steps: status=FAILED, return                       │
│                                                                            │
│      if result.questions_for_user and not state.user_answers:              │
│         ╔══ GRILL ME ══╗                                                   │
│         for q in questions: answer = await to_thread(input, …)             │
│         if any answers: re-run planner.execute(state)                      │
│                                                                            │
│      state.plan_steps = result.plan_steps                                  │
│      state.pending_tasks = list(plan_steps)                                │
│      engineering_memory.set_architecture_summary(…)                        │
│      store.log_agent_action(task_id, "planner", "plan_created", …)         │
└────────────────────────────────────────────────────────────────────────────┘
                                  │
                                  ▼
┌────────────────────────────────────────────────────────────────────────────┐
│ STAGE 4 — _run_loop — Execution loop (up to MAX_STEPS=50)                  │
│                                                                            │
│   while step_count < MAX_STEPS:                                            │
│      step_count += 1                                                       │
│                                                                            │
│      ── Handoff check ─────────────────────────────────────                 │
│      if _needs_handoff(agents):                                            │
│         state, agents = await _perform_handoff(state, agents)              │
│         (saves checkpoint, rotates model, builds fresh agents)             │
│                                                                            │
│      ── Decision ─────────────────────────────────────────                  │
│      next_action = _decide_next_action(state, review_retries)              │
│                                                                            │
│      ── Dispatch ─────────────────────────────────────────                  │
│      if "code": state = await _run_coding_step(state, agents)              │
│      elif "debug": state = await _run_debug_step(state, agents)            │
│      elif "review":                                                        │
│         state, passed = await _run_review_step(state, agents)              │
│         if passed: status=COMPLETED, break                                 │
│         else: review_retries++                                             │
│              if review_retries > MAX_REVIEW_RETRIES (2):                   │
│                 ⚠ status=COMPLETED, break  ← silent fail-open              │
│      elif "complete": status=COMPLETED, break                              │
│      elif "failed": status=FAILED, break                                   │
│                                                                            │
│      ── Persist ──────────────────────────────────────────                  │
│      _sync_files_to_state(state)                                           │
│      await store.save_state(state)                                         │
│      engineering_memory.save(session_id)                                   │
│      if step_count % 3 == 0:                                               │
│         checkpoint_manager.create_checkpoint(state, label="Step N")        │
└────────────────────────────────────────────────────────────────────────────┘
                                  │
                                  ▼
┌────────────────────────────────────────────────────────────────────────────┐
│ STAGE 5 — finally:                                                         │
│   _sync_files_to_state, store.save_state, engineering_memory.save,         │
│   provider_manager.close_all, store.close,                                 │
│   log task_finished {status, steps_completed, total_tokens,                │
│                       writes_total, writes_skipped, active_skills}         │
└────────────────────────────────────────────────────────────────────────────┘
                                  │
                                  ▼
[user] ◄── _print_task_summary (Rich panel with status, files, tokens, cost)
```

## 2. Pipeline Stages — Details

### Stage A: Input Sanitisation
`utils/sanitizer.sanitize_task_input(text)` rejects:
- empty / whitespace-only input
- inputs longer than a soft cap (rejects payload bombs)
- prompt-injection markers / control characters

Output is whitespace-normalised. Raises `ValueError` on rejection (CLI catches and exits 1).

### Stage B: Configuration Loading
`config.get_settings()` (cached singleton):
- Reads `.env` via `pydantic-settings`.
- Validators: `log_level` upper-cased + restricted to {DEBUG, INFO, WARNING, ERROR, CRITICAL}; `openrouter_api_keys_raw` coerced to comma-string.
- Side computations: `openrouter_api_keys` property (list split), `has_api_keys`, `use_redis`, `get_model_routing()`, `load_providers_yaml()`.
- Failure mode: missing `pydantic-settings` raises ImportError immediately.

### Stage C: RelayManager Initialisation
`relay_manager.py:208 __init__`:
1. `_build_provider_manager(settings)` — registers each provider with non-empty key + their priorities. OpenRouter is always registered (key may be empty for dry-run).
2. `ModelRouter(default_model, available_providers)` — built from registered provider names.
3. `TokenTracker(threshold_pct=80)`.
4. Routing overrides from env (`ROUTING_PLANNER`, etc.) and `providers.yaml` (`routing:` section).
5. `SkillRegistry.discover()` — scans `relaycoder/skills/<cat>/skill.yaml`, parses with PyYAML (or fallback regex).
6. `EngineeringMemory(data_dir)`.
7. `FileManager`, `CodeExecutor`, `CheckpointManager`, `WorkspaceTracker`, `TaskQueue` (orphan), `MemoryStore` (sqlite or redis).
8. `ContextAssembler(engineering_memory, skill_loader)`.

### Stage D: Workspace Isolation
`get_workspace_dir(session_id)`:
- `workspace_mode == "isolated"` (default) → `workspace/session_<sid>/`.
- `workspace_mode == "flat"` → `workspace/` shared across sessions (rarely used).

`_setup_workspace(sid)` re-instantiates `FileManager`, `CodeExecutor`, `CheckpointManager` with the per-session path.

### Stage E: Engineering Memory Hydration
`EngineeringMemory.load(sid)`:
- Path: `data/project_state_<sid>.json`.
- If file exists: parse via `ProjectState.model_validate_json()`.
- Else: create empty `ProjectState`, set `project_goal=task_goal`, save.

### Stage F: Baseline Snapshot
`WorkspaceTracker.snapshot_hashes(workspace_dir)`:
- `rglob("*")` over workspace.
- Skips ignored dirs: `.snapshots`, `.git`, `.venv`, `venv`, `node_modules`, `__pycache__`, `.mypy_cache`, `.pytest_cache`, `dist`, `build`, `.tox`, anything ending in `.egg-info`.
- For each file: SHA-256 over text content.
- Returns `{rel_path: hash}` dict.
- Stored as `_baseline` for diff detection.

### Stage G: Initial State Persistence
`TaskState` instantiated and saved to SQLite:
- `sessions` row: `(session_id, task_goal, status, metadata_json, created_at, updated_at)`.
- `task_states` row: `(task_id, session_id, state_json, …)`.

### Stage H: Agent Instantiation
`_make_agents(current_model)`:
- Each agent gets its routing decision (`ModelRouter.route(role)`) — primary model + fallback list.
- All agents share the same `ProviderManager`, `TokenTracker`, `ContextAssembler`.
- Coder/Debugger additionally get `FileManager` + `CodeExecutor`.
- Reviewer additionally gets `WorkspaceTracker`.
- Each agent receives a unique 4-char `agent_id` from `uuid4().hex[:4]` for log correlation.

### Stage I: Decision Logic
`_decide_next_action(state, review_retries)`:
```
if unresolved_errors and current_files: return "debug"
if pending_tasks: return "code"
if current_files and completed_steps: return "review"
if no completed_steps and no current_files: return "failed"
return "complete"
```

### Stage J: Coding Step
`_run_coding_step`:
1. Pop next pending task.
2. `engineering_memory.set_current_focus(task_desc)`.
3. `workspace_tracker.take_pre_change_snapshots(workspace_dir)` — for later diff.
4. `coder.execute(state)`:
   - `_select_relevant_files(state, step_desc)` — pulls up to 8 KB of files whose names match the step.
   - `_build_prompt` → `build_messages` → `call_llm(max_tokens=6000, temperature=0.1)`.
   - **Strategy 1**: `parse_structured_response` → JSON `{explanation, patches, new_files}`. Apply via `FileManager.apply_patch` and `write_file`.
   - **Strategy 2** (fallback): `extract_patches` + `extract_code_blocks` regex → apply.
5. Record `files_created`, `files_modified`, `errors`, `token_usage` to `StepResult`.
6. `engineering_memory.update_from_step(step, session_id)`.
7. `store.log_agent_action`.
8. If `result.handoff_needed`: `_perform_handoff`.

### Stage K: Debug Step
`_run_debug_step` — analogous to coding, with `_build_prompt` listing `unresolved_errors`. Coder runs `validate_python_syntax(content)` via `ast.parse` before writing Python; non-Python files are written without validation.

### Stage L: Review Step
`_run_review_step`:
1. `reviewer.execute(state)`:
   - Reads up to ~8 KB of workspace files.
   - `call_llm(max_tokens=3000, temperature=0.1)`.
   - `_parse_review` → `ReviewResult(passed, score, issues, security_flags, recommendations)`.
2. Append `Fix review issue: {issue}` to `pending_tasks` (top 3) if `not passed`.
3. Return `(state, passed)`.

### Stage M: Handoff
`_perform_handoff(state, agents)`:
1. Build summary: `state.get_compressed_summary()` + `engineering_memory.state.get_context_summary(max_length=500)` + workspace diff + active skills.
2. Create `AgentHandoff(from_agent, to_agent=CODER, reason=TOKEN_LIMIT, summary, context_for_next, token_usage)`.
3. `store.log_handoff(task_id, …)`.
4. `_sync_files_to_state(state)`, `checkpoint_manager.create_checkpoint(state, label="pre_handoff")`, `store.save_state(state)`.
5. `_next_model()` — rotate among `[default_model, fallback_model, budget_model]`.
6. `_make_agents(next_model)` — fresh agents.
7. Reset `workspace_tracker.baseline = snapshot_hashes(…)`.

## 3. Context Injection

`ContextAssembler.assemble(state, role)` (called inside `BaseAgent.build_messages`):
- **Memory section** (if memory present): `engineering_memory.get_context_for_agent(role)`:
  - PLANNER → architecture_summary, recent decisions, file_relationships.
  - CODER → patterns, known_bugs (top 3), recent_failures.
  - DEBUGGER → known_bugs (all), recent_failures (top 5), execution_history.
  - REVIEWER → architecture_summary, ProjectState summary.
- **Skills section**: `skill_loader.build_skill_context(task_description, role)` — formatted text for top-2 matching skills (Name, Description, Role-prompt, Workflow, Validation).
- **User answers**: any `state.user_answers` rendered as `Q: …\nA: …` pairs.

Concatenated into one string appended to the user message. Budget guidance (not strictly enforced): memory ≤400 tokens, skills ≤300, files ≤600.

## 4. Retrieval Systems

RelayCoder has **no vector retrieval** and no embedding store. "Retrieval" is purely keyword/path-based:

- **CoderAgent._select_relevant_files**: matches file basenames against task description tokens.
- **EngineeringMemory.get_context_for_agent**: returns role-filtered slices of the JSON ProjectState.
- **SkillLoader.select_skills**: scores skills by trigger keyword + tag match.

No semantic similarity, no AST graph traversal (despite `ProjectMapper` being defined). For multi-file repos, this is a major weakness — Coder receives unrelated files when name-matching fails.

## 5. Code Generation Flow

```
   Coder system prompt + user prompt (task + relevant files + memory)
                            │
                            ▼
                LLM (provider chosen by router + fallback chain)
                            │
                            ▼
                       raw text
                            │
                ┌───────────┴────────────────┐
                ▼                            ▼
       Strategy 1: JSON              Strategy 2: regex
       parse_structured_response     extract_patches +
                                     extract_code_blocks
                ▼                            ▼
       {explanation, patches[],     [(filename, search, replace), …]
        new_files[]}                + [(filename, lang, content), …]
                            │
                            ▼
              for each patch: FileManager.apply_patch
              for each new_file: FileManager.write_file
                                  ├── extension/filename validation
                                  ├── atomic temp+rename
                                  └── log file_written {path, hash, size}
                            │
                            ▼
              state.current_files updated via _sync_files_to_state
```

## 6. Debugging Flow

Triggered when `_decide_next_action` returns `"debug"` (unresolved errors + files present):

```
   DebuggerAgent.execute
       │
       ▼
   prompt = system + (errors, tracebacks, relevant file contents)
       │
       ▼
   LLM call (Groq llama-3.3-70b primary)
       │
       ├── Strategy 1: JSON patches → for each:
       │       ast.parse(new_content) if .py → FileManager.apply_patch
       │
       └── Strategy 2: extract_patches/blocks → same syntax gate
       │
       ▼
   if success:
       for err in state.known_errors: err.resolved = True
       (note: marks ALL unresolved as resolved — coarse-grained)
       │
       ▼
   step recorded → engineering_memory.update_from_step
```

## 7. Execution Order — Typical Path on a Working Task

```
PLANNER → (Grill Me optional) → PLANNER (re-run if answers) →
   CODER (step 1 of N) → [DEBUGGER if errors] →
   CODER (step 2 of N) → [DEBUGGER if errors] →
   ...
   CODER (step N) → REVIEWER →
      passed=True  → COMPLETED
      passed=False → CODER (Fix review issue: …) → REVIEWER → … (max 2 retries) → COMPLETED (accept-as-is)
```

Observed live (`session reproX01`, 2026-05-27):
```
plan(7 steps + 3 questions) → grill_me(skipped) →
code(step 1) → code(step 2) → debug → code → debug → code(step 7: route) →
debug → code(step 9: error handling) → code(step 10: tests) →
review × 3 (all failed) → accept-as-is → COMPLETED
```

14 step_count entries, 35,790 total tokens, 8 files written. Reviewer flagged issues every time; task completed regardless.

## 8. Persistence Points

| When | What is written | Where |
|------|-----------------|-------|
| Run start | session row | sqlite `sessions` |
| Run start | initial state | sqlite `task_states` |
| Each agent action | log entry | sqlite `agent_logs` |
| Each handoff | handoff entry | sqlite `handoff_logs` |
| After each step | updated `TaskState` | sqlite `task_states` (latest row per task_id) |
| After each step | engineering memory | `data/project_state_<sid>.json` |
| Every 3 steps | full workspace snapshot + state JSON | `workspace/session_<sid>/.snapshots/<cid>/` |
| Pre-handoff | extra checkpoint labelled `pre_handoff` | same |
| File write | atomic `.tmp`+rename | `workspace/session_<sid>/<path>` |
| Anything logged | structlog JSON line | `logs/relaycoder_<sid>.log` |

## 9. Failure Modes During Execution

| Stage | Possible failure | Effect |
|-------|------------------|--------|
| C — Init | No API keys configured | Falls into dry-run mode (OpenRouter simulated responses); no real LLM work |
| F — Baseline snapshot | Workspace contains `.venv` (pre-fix) | CPU thrash + memory bloat (now mitigated by ignore list) |
| H — Agent instantiation | Routed model unsupported by all providers | Request will silently fall back to next available model + provider chain |
| I — Decision | `_decide_next_action` returns "failed" because no `completed_steps` and no `current_files` | Marks task FAILED immediately |
| J — Coding | Strategy 1 JSON parse fails AND Strategy 2 regex finds 0 blocks/patches | `patches=0, new_files=0` logged; step considered done; loop advances |
| J — Coding | Empty `script.js` written then patched (size=0 → size=1067) | Wasteful 2-call pattern; observed live |
| J — Coding | Patch concatenation bug → `return X)from Y` | Syntactically invalid Python written; Debugger may or may not catch it |
| J — Coding | CSS rule misidentified as filename → file `.calculator {` created | Phantom file persists through all subsequent checkpoints |
| K — Debug | All resolved-flagging is coarse (`for err: err.resolved=True`) | Errors silently dropped from tracking even if fix didn't actually address them |
| L — Review | JSON parse fails → heuristic fallback returns `passed=True, score=75` | Quality gate silently passes |
| L — Review | Reviewer fails 3 times → `MAX_REVIEW_RETRIES` exceeded → status forced COMPLETED | Quality gate silently bypassed |
| M — Handoff | `_next_model` rotates among `[default, fallback, budget]` but budget_model is OpenRouter-only → HTTP 402 | Handoff degrades back to default_model on next call |
| Finally | `provider_manager.close_all()` and `store.close()` invoked | Safe shutdown; no leaks observed in current code |

## 10. Worked Example — "make a calculator on web using flask…"

From `logs/relaycoder_06bce7671215.log` (the original failing session):

```
T+0.000s   provider_registered × 6 (Groq, Gemini, Mistral, Cohere, OpenRouter, OpenCode)
T+0.140s   skills_discovered count=8
T+0.142s   sqlite_initialized
T+0.143s   engineering_state_created session=06bce7671215
T+0.146s   task_started task_id=f5dc67d3e03b providers=6 skills=8
T+0.146s   planning_start
T+0.146s   planner_execute  goal="made a calculator on web using flask…"
T+30.997s  Gemini rate-limited (10.0s)
T+31.501s  OpenRouter HTTP 402 (3 retries × 4s)
T+38.638s  fallback_model_success: gemini-2.5-pro → llama-3.3-70b-versatile (Groq)
T+38.639s  plan_created steps=7 questions=3
T+38.639s  grill_me_questions count=3
T+55.580s  planning_done (after 17s of input waiting / skipping)
T+55.580s  loop_step #1 action=code description="Create a Flask project…"
T+57.108s  Mistral HTTP 401 API key invalid
T+57.108s  OpenRouter HTTP 404 (mistralai/codestral-2501 no endpoints, 3 retries)
T+66.390s  fallback_model_success: codestral-latest → llama-3.3-70b-versatile
T+66.390s  structured_response_parsed patches=0 new_files=6
T+66.393s..T+66.399s  6 file_written: __init__.py, routes.py, config.py, run.py, base.html, index.html
T+66.406s  loop_step #2 action=code description="Design the HTML structure…"
T+68.440s  file_written path=".calculator {"  ← BUG: CSS rule as filename
T+68.447s  loop_step #3 action=debug errors=1
T+71.088s  structured_debug_parsed patches=1
…
T+9 steps  Groq rate-limited (2172s = 36 min cooldown)
…
T+13 steps reviewer ran 3 times, all passed=False
T+13.5s    max_review_retries warning
T+13.5s    task_finished status=completed total_tokens=35822 writes_total=0
```

Three observations:
1. **First minute spent failing through dead providers.** ~30s before any plan exists.
2. **Step 2 produces a phantom file** named after a CSS rule fragment.
3. **Final status reported "completed"** even though Reviewer voted FAIL three times.
