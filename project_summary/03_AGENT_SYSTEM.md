# 03 — Agent System

## 1. Roster

| Agent | File | Default Model (via ModelRouter) | Role |
|-------|------|-------------------------------|------|
| **PlannerAgent** | `agents/planner.py` | `gemini-2.5-pro` (Gemini), fallback Groq llama-3.3-70b → Cohere | Decompose task into 5–10 ordered steps; emit Grill-Me clarifying questions |
| **CoderAgent** | `agents/coder.py` | `codestral-latest` (Mistral), fallback Groq → Gemini | Write new files; emit SEARCH/REPLACE patches against existing |
| **DebuggerAgent** | `agents/debugger.py` | `llama-3.3-70b-versatile` (Groq), fallback Mistral → Gemini Flash-Lite | Fix runtime errors and syntax errors |
| **ReviewerAgent** | `agents/reviewer.py` | `gemini-2.5-flash-lite`, fallback Cohere → Groq | Score quality, flag issues, set `passed` flag |

All four are subclasses of `BaseAgent` (`agents/base.py:171`).

## 2. Shared Base Class — `BaseAgent`

`agents/base.py`. Responsibilities:

- **Construction** (`__init__`, ~lines 171–188): accepts `client=ProviderManager`, `token_tracker`, `model`, `context_assembler`, `fallback_models`, `model_router`.
- **Prompt assembly** (`build_messages`, lines 312–344):
  1. `system` message = subclass-supplied `system_prompt` + style guidelines.
  2. `user` message = task content + (if `context_assembler` and `state` present) the assembler's output.
  3. Returns `[{"role":"system","content":…}, {"role":"user","content":…}]`.
- **LLM invocation** (`call_llm`, lines 208–287):
  1. Calls `provider_manager.complete(messages, model, max_tokens, temperature, response_format)`.
  2. If `result.success`, records tokens to `token_tracker`.
  3. Else: iterates through `fallback_models`, trying each via `model_router.record_failure` + provider retry.
  4. Returns `CompletionResult` with `content`, `usage`, `success`, optional `error`.
  - **`response_format` is plumbed but most providers ignore it.** Agents tolerate plain text and parse via regex below.
- **Response parsing utilities**:
  - `extract_code_blocks(text)` (~line 67) — regex for ```lang filename\n…content…\n```. Lenient filename validation; **misidentifies CSS rule headers (`.calculator {`) as filenames** when LLM emits raw CSS without a fence.
  - `extract_patches(text)` (~line 117) — regex for `<<<<PATCH filename / <<<<SEARCH / ==== / >>>>REPLACE` blocks. Requires exact format; silently returns `[]` if format slips.
  - `parse_structured_response(text)` (~line 136) — tries JSON inside ``` ```json fences, then bare `{ … }`, returns `None` on failure.
- **Handoff signalling** (`needs_handoff`): consults `token_tracker.should_handoff(model)` for the agent's last-used model.

## 3. Lifecycle of a Task — End-to-End

```
1. CLI: relaycoder run "<prompt>" --session <sid>
        │
2. RelayManager.run_task(task_goal, session_id=sid)
   ├── ensure_directories
   ├── _setup_workspace(sid)                ← workspace/session_<sid>/
   ├── engineering_memory.load(sid)         ← data/project_state_<sid>.json
   ├── workspace_tracker.set_baseline(snapshot_hashes(workspace_dir))
   ├── state = TaskState(status=PLANNING, …)
   ├── store.save_session + store.save_state
   └── await _run_loop(state)
        │
3. _run_loop(state):
   3.1 _make_agents(self._current_model)    ← four fresh agents, each via ModelRouter
   3.2 PHASE 1 — Planning (only first time through):
       _run_planning(state, agents)
          │
          ├── planner.execute(state)
          │     ├── build_messages          ← system_prompt + (task_goal, task_description, completed_steps, errors, user_answers)
          │     │       └── context_assembler.assemble(state, role=PLANNER)
          │     │             ← memory + skills + grill-me-answers
          │     ├── call_llm(max_tokens=2048, temperature=0.2)
          │     │       └── provider_manager.complete → first healthy provider
          │     ├── _parse_plan(content)    ← JSON-first, numbered-list fallback
          │     └── return AgentResult(plan_steps, questions_for_user, …)
          │
          ├── Grill Me (if questions and no prior answers):
          │     for q in questions:
          │        answer = await asyncio.to_thread(input, "  ➜ ")
          │        state.user_answers[q] = answer
          │     if any answers provided → re-call planner.execute
          │
          └── state.plan_steps = result.plan_steps
              state.pending_tasks = list(plan_steps)
              engineering_memory.set_architecture_summary + update_from_step
              store.log_agent_action

   3.3 PHASE 2 — Execution loop (max 50 steps):
       while step_count < MAX_STEPS:
          if _needs_handoff(agents):
             state, agents = _perform_handoff(state, agents)
          next_action = _decide_next_action(state, review_retries)

          if next_action == "code":
             _run_coding_step
               ├── workspace_tracker.take_pre_change_snapshots
               ├── coder.execute(state)
               │     ├── build_messages (+ assembler)
               │     ├── call_llm(max_tokens=6000, temperature=0.1)
               │     ├── Strategy 1: parse_structured_response → JSON patches
               │     │     for patch: file_manager.apply_patch(filename, search, replace)
               │     │     for new_file: file_manager.write_file(filename, content)
               │     └── Strategy 2: extract_patches + extract_code_blocks
               ├── step.files_created/modified/errors recorded
               └── engineering_memory.update_from_step
                   store.log_agent_action
                   if result.handoff_needed → _perform_handoff

          elif next_action == "debug":
             _run_debug_step  (analogous; validates Python AST before applying)

          elif next_action == "review":
             _run_review_step
               ├── reviewer.execute(state)
               │     ├── reads up to ~8 KB of workspace files
               │     ├── call_llm(max_tokens=3000, temperature=0.1)
               │     └── _parse_review → ReviewResult{passed, score, issues}
               ├── if passed: status = COMPLETED, break
               ├── else: review_retries++
               │       if review_retries > MAX_REVIEW_RETRIES (=2):
               │          ⚠ status = COMPLETED  (silent accept-as-is) — break
               └── otherwise: status = IN_PROGRESS (loop iterates)

          elif next_action == "complete": status = COMPLETED, break
          elif next_action == "failed": status = FAILED, break

          _sync_files_to_state(state)       ← refresh state.current_files
          store.save_state(state)
          engineering_memory.save(session_id)
          every 3 steps: checkpoint_manager.create_checkpoint

   3.4 finally:
       _sync_files_to_state
       store.save_state
       engineering_memory.save
       provider_manager.close_all
       store.close (if has close())
       log workspace write stats (writes_total, writes_skipped — currently always 0)
```

## 4. Per-Agent Prompts and Output Schemas

### PlannerAgent

- **System prompt** (constructed in `planner.py`): role brief — "Decompose the task into 5–10 ordered, atomic steps. Each step must be self-contained and verifiable. Emit a JSON object with `plan_steps`, `questions_for_user`, `next_action`."
- **User content**: `task_goal`, `task_description`, list of `completed_steps`, list of `known_errors`, dict `user_answers` (Grill Me), assembler context.
- **Expected output JSON** (the Planner's contract — no schema validation enforced):
  ```json
  {
    "plan_steps": ["Step 1 …", "Step 2 …"],
    "questions_for_user": ["Should it persist results?"],
    "next_action": "start_coding",
    "rationale": "…"
  }
  ```
- **`_parse_plan`** (lines 126–147): `re.search(r"\{.*\}", content, re.DOTALL)` → `json.loads`. On failure: numbered-list regex (`^\s*\d+\.\s+(.+)$`) → steps; **questions are discarded** in this fallback path.
- **`AgentResult` fields populated**: `success`, `plan_steps`, `questions_for_user`, `next_action`, `output` (full text for storage), `token_usage`, `errors`.

### CoderAgent

- **System prompt**: detailed coding guidelines (Python conventions, prefer patches over rewrites, specify SEARCH/REPLACE format).
- **User content**: `task_goal`, *one* step from `pending_tasks`, `completed_steps`, `current_files` keys, selected file contents from `_select_relevant_files`, `known_errors`, assembler context.
- **`_select_relevant_files`** (lines 241–264): scores files by name match; **falls back to one arbitrary file if no match** — root cause of "unrelated file dragged into the prompt."
- **Output strategies** (in order):
  1. **Structured JSON** (Strategy 1, lines 100–135): preferred. Schema:
     ```json
     {
       "explanation": "…",
       "patches": [{"filename":"…","search_text":"…","replace_text":"…"}],
       "new_files": [{"filename":"…","content":"…"}]
     }
     ```
  2. **Regex SEARCH/REPLACE** (Strategy 2, lines 137–197):
     ```
     <<<<PATCH path/to/file.py
     <<<<SEARCH
     exact lines
     ====
     replacement
     >>>>REPLACE
     ```
  3. **Regex fenced blocks** (also Strategy 2):
     ``` ```python path/to/file.py\nfull file content\n``` ```
- **Write path**: `FileManager.apply_patch(filename, search, replace)` for patches; `FileManager.write_file(filename, content)` for new files.
- **`AgentResult` fields populated**: `success`, `output`, `files_created` (list), `files_modified` (list), `errors`, `next_action`, `token_usage`, `code_blocks`, `handoff_needed`.

### DebuggerAgent

- Same prompt shape as Coder, focused on a list of `unresolved_errors` from `state.known_errors`.
- Strategy 1/2 identical to Coder.
- **Additional gate**: `validate_python_syntax(new_content)` via `ast.parse` BEFORE writing — refuses to commit syntactically broken Python (`debugger.py:104–110, 144–150, 174–178`). Non-Python files are written unconditionally.

### ReviewerAgent

- **Reads files** (up to ~8 KB total, lines 145–150).
- **Output schema** (expected):
  ```json
  {
    "passed": true,
    "score": 85,
    "issues": ["…"],
    "security_flags": ["…"],
    "recommendations": ["…"]
  }
  ```
- **`_parse_review`** (lines 155–180):
  - Try JSON: `re.search(r"\{.*\}", content, re.DOTALL)` → `json.loads` → return ReviewResult.
  - **Fallback heuristic**: `passed = "pass" in content.lower() and "fail" not in content.lower()`; return `ReviewResult(passed=…, score=75)` with no specific issues. **This produces silent default-passes.** The orchestrator separately silences failed reviews via `MAX_REVIEW_RETRIES`.

## 5. ContextAssembler — The Memory/Skills Bridge

`core/context_assembler.py`. Responsibilities:

- `assemble(state, role)` (lines 48–85): concatenates:
  - **Memory** (`_get_memory_context`): `engineering_memory.get_context_for_agent(role)` if available.
  - **Skills** (`_get_skills_context`): `skill_loader.build_skill_context(task_description, role)`.
  - **Grill-Me answers**: `state.user_answers.items()` rendered as Q/A pairs.
- Returns a single string. Called from `BaseAgent.build_messages` (line 334) and appended to the user message.
- **Token budgets** (lines 24–26): `MAX_MEMORY_TOKENS=400`, `MAX_SKILLS_TOKENS=300`, `MAX_FILES_TOKENS=600` — these are guidance constants; enforcement is approximate (length truncation in upstream methods).

## 6. Agent Communication & Delegation

There is **no peer-to-peer agent communication**. All agents communicate exclusively through:

1. **Shared `TaskState`** mutated by the orchestrator after each agent's `execute()` returns.
2. **`EngineeringMemory`** updated by the orchestrator via `update_from_step(step, session_id)`.
3. **Workspace files** written by Coder/Debugger and read by Reviewer.

Delegation is **fully central**: only `RelayManager._run_loop` decides what runs next, based on `_decide_next_action`. Agents cannot invoke other agents.

## 7. Memory Usage Patterns

| Agent | What it reads from memory | What it writes to memory |
|-------|---------------------------|---------------------------|
| Planner | task_goal, completed_steps, known_errors, user_answers, **EngineeringMemory** (architecture, decisions, recent_files for role=PLANNER) | none directly — orchestrator records plan, sets `architecture_summary` |
| Coder | task_goal, single step, current_files, selected file contents, known_errors, **EngineeringMemory** (patterns, known_bugs, recent_failures for role=CODER), **active skills** | files via FileManager (which orchestrator picks up via `_sync_files_to_state`) |
| Debugger | task_goal, unresolved_errors, file contents, **EngineeringMemory** (bugs, execution_history for role=DEBUGGER) | patches; orchestrator marks errors as resolved on success |
| Reviewer | task_goal, completed_steps, file contents (up to 8 KB), **EngineeringMemory** (summaries) | ReviewResult; orchestrator appends `Fix review issue: {e}` items to `pending_tasks` on failure |

## 8. Skill Usage

`SkillLoader.select_skills(task_description, role)` returns up to 2 skills (`MAX_SKILLS_PER_STEP=2`) above `MIN_MATCH_SCORE=0.1`. Scoring boosts skills whose `agent_prompts[role]` exists. The 8 shipped skills:

| Name | Category | Triggers |
|------|----------|----------|
| `architecture_design` | architecture | `architecture, design, structure, refactor, layered` |
| `backend_development` | backend | `flask, django, fastapi, api, database, sqlite, postgres` |
| `frontend_development` | frontend | `html, css, javascript, react, vue, ui, frontend` |
| `systematic_debugging` | debugging | `debug, error, traceback, fix, exception` |
| `test_driven_development` | testing | `test, unittest, pytest, coverage, tdd` |
| `documentation` | documentation | `docs, readme, docstring, comment` |
| `refactoring` | refactoring | `refactor, simplify, dry, extract` |
| `deployment` | deployment | `deploy, dockerfile, ci/cd, k8s` |

Selected skills appear in agent prompts via `ContextAssembler` — they provide procedural guidance (e.g., "always write tests for new functions") without being executable code.

## 9. Tool Usage

**There is no LLM tool-use / function-calling.** No `tools` parameter is constructed in `BaseAgent.call_llm`. All side effects happen in Python code after the LLM returns text, parsed by regex/JSON.

The only "tools" agents have access to are indirect, via the orchestrator:
- File reading: agents see contents via prompt injection from `FileManager.read_file`.
- File writing: agents emit patches/blocks; `FileManager.apply_patch` / `write_file` execute them.
- Code execution: only `DebuggerAgent` indirectly causes execution via `CodeExecutor` (when validating fixes or running tests).

## 10. Why Only the Coder Appears Active in Failed Runs

A common observation: "Planner/Debugger/Reviewer seem inactive — only Coder generates output."

Three combined causes, none of which is "the agent was skipped":

1. **All four roles converge on the same model.** When Gemini is rate-limited, Mistral is API-key-invalid, OpenRouter is HTTP-402-locked, and Cohere has a path mismatch — every role falls through to Groq llama-3.3-70b. The user observes "the same model is answering everything" and interprets it as "only one agent is running."
2. **Planner parser drops Grill-Me questions on JSON failure** (`_parse_plan` fallback returns `[]`). Plan still has steps but no clarifying questions reach the user, so it feels like Planning was skipped.
3. **Reviewer either default-passes (heuristic fallback) or is overridden by `MAX_REVIEW_RETRIES`.** Either way, the final state says `COMPLETED` and the reviewer's negative signal is invisible to the user. It feels like Review was skipped.

See `07_KNOWN_ISSUES.md` § "Single-model convergence" and § "Silent fail-open in review loop" for the full diagnosis with log evidence.
