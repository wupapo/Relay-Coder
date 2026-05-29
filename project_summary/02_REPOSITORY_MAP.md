# 02 — Repository Map

Complete inventory of `/Users/user1/agentic_system/`. Use this table as your jump-table — open only the files you need.

## Top-Level

| Path | LOC | Purpose | Status |
|------|-----|---------|--------|
| `README.md` | ~230 | Marketing-style project doc; mostly accurate but lists some features (e.g. JSON-schema patching) that aren't fully working. | Reference only |
| `requirements.txt` | small | Pip deps. Historically missing `pyyaml`. Check before `pip install -r`. | Verify on bump |
| `setup.py` | ~30 | `entry_points={'console_scripts': ['relaycoder=relaycoder.main:main']}`. | Stable |
| `providers.yaml` | 35 | Optional fallback-chain + routing overrides. Loaded by `config.load_providers_yaml()`. | Stable |
| `.env` / `.env_old` | — | Real API keys. **Never log or echo.** | Live secrets |
| `pytest.ini` | small | Pytest config. | Stable |
| `debug_provider.py`, `debug_routing.py` | tiny | Ad-hoc REPL scripts for manual provider/router testing. Not part of the runtime. | Throwaway |
| `auidit.md`, `auidit1.md`, `full_system_audit.md`, `version1.5.md` | — | Historical audit snapshots. Some issues fixed, most still present. `07_KNOWN_ISSUES.md` supersedes. | Historical |
| `data/` | — | SQLite DB (`relaycoder.db`), per-session engineering JSONs (`project_state_<sid>.json`), checkpoint index (`.checkpoint_index.json`). | Runtime data |
| `logs/` | — | Per-session structlog JSON (`relaycoder_<sid>.log`) + global `relaycoder.log`. | Runtime data |
| `workspace/` | — | Generated code, organised as `session_<sid>/`. Each session contains `.snapshots/<cid>/` checkpoints. | Generated output |
| `tests/` | ~5 files | Pytest unit tests. Partial coverage. | Stable |
| `.venv/` | — | Python 3.14 venv. Primary runtime. | Stable |
| `venv/` | — | Bare Python 3.14 venv (no deps installed). Use `.venv` instead. | Vestigial |
| `project_summary/` | — | **This folder.** Authoritative project memory. | Living docs |

## `relaycoder/` Source Tree

### `relaycoder/__init__.py`
Empty; package marker.

### `relaycoder/main.py` (538 lines)
- **Click CLI entrypoint.** Commands: `run`, `resume`, `status`, `list`, `rollback`, `config`, `providers`, `skills`, `memory`.
- **Hot lines**: `run()` lines 85–159 — sanitises input, sets up logging, instantiates `RelayManager`, prints config panel, calls `asyncio.run(relay.run_task(...))`.
- **Known bug**: `config()` lines 320–330 only check `openrouter`, `anthropic`, `openai`, `opencode` — omits Groq, Gemini, Mistral, Cohere from display.

### `relaycoder/config.py` (240 lines)
- **`Settings(BaseSettings)`**: all env vars; `.env` auto-loaded by `pydantic-settings`.
- **`ModelConfig.CONTEXT_WINDOWS`** dict (lines 21–66): context-window sizes per model.
- **`Settings.load_providers_yaml()`** (line 207): loads `providers.yaml`; silently no-ops if PyYAML missing (warn-logged).
- **`get_settings()`**: cached singleton (line 230).

### `relaycoder/core/` — Orchestration

| File | LOC | What's in it | Hot lines |
|------|-----|--------------|-----------|
| `relay_manager.py` | 944 | Central orchestrator. `_build_provider_manager()` factory + `RelayManager` class. | `_run_loop` 464, `_run_planning` 567, `_run_coding_step` 644, `_run_debug_step` 707, `_run_review_step` 745, `_perform_handoff` 791, `_decide_next_action` 874. **max_review_retries silent-completion at 514–516.** |
| `state.py` | 278 | All Pydantic models: `TaskState`, `StepResult`, `AgentResult`, `AgentHandoff`, `ErrorRecord`, `TokenUsageSnapshot`, enums (`AgentRole`, `TaskStatus`, `StepStatus`, `HandoffReason`). | `TaskState` 130–249, `AgentResult` 254–268 |
| `context_assembler.py` | ~120 | `ContextAssembler.assemble(state, role)` returns a memory+skills+answers string injected into agent prompts. | `assemble` 48–85, `_get_memory_context` ~63, `_get_skills_context` ~69 |
| `token_tracker.py` | 191 | `TokenTracker` — per-agent + global usage; `check_threshold`, `should_handoff`, `get_remaining_tokens`. Uses tiktoken `cl100k_base` if installed. | `record_usage` 51–66, `check_threshold` 89–132, `should_handoff` 134–153 |
| `task_queue.py` | ~140 | **ORPHAN.** `TaskQueue` class with priorities; instantiated by `RelayManager` but never consulted by the loop. | — |
| `openrouter_client.py` | 328 | **ORPHAN.** Pre-refactor monolithic OpenRouter client; duplicated by `providers/openrouter.py`. Only the matching test file imports it. | — |

### `relaycoder/agents/` — Autonomous Agents

| File | LOC | What's in it | Hot lines |
|------|-----|--------------|-----------|
| `base.py` | 378 | `BaseAgent` — shared prompt + LLM call + parsing. Regexes for code blocks and SEARCH/REPLACE patches. Fallback-model retry loop. | `extract_code_blocks` ~67, `extract_patches` ~117, `parse_structured_response` ~136, `call_llm` 208–287, `build_messages` 312–344 |
| `planner.py` | ~140 | `PlannerAgent`. Generates plan steps + Grill-Me questions. JSON-first parse + numbered-list fallback. | `execute` 54–118, `_parse_plan` 126–147 |
| `coder.py` | 275 | `CoderAgent`. Dual-strategy code emission: structured JSON patches → regex SEARCH/REPLACE → ```lang fenced blocks. | `execute` 72–206, `_select_relevant_files` 241–264 (known buggy fallback), `_build_prompt` 208–239 |
| `debugger.py` | 230 | `DebuggerAgent`. Same dual strategy; validates Python syntax via `ast.parse` before applying patches. | `execute` 66–194, `_build_prompt` 196–230 |
| `reviewer.py` | 214 | `ReviewerAgent`. Reads up to 8 KB of workspace, returns ReviewResult. **`_parse_review` defaults to `passed=True, score=75` on JSON parse failure** if "pass" appears in text. | `execute` 70–115, `_build_prompt` 117–153, `_parse_review` 155–180 |

### `relaycoder/providers/` — Provider Abstraction

| File | LOC | What's in it |
|------|-----|--------------|
| `base.py` | 202 | `LLMProvider` abstract base + `ProviderHealth` dataclass + `ProviderStatus` enum (`HEALTHY`, `DEGRADED`, `RATE_LIMITED`, `COOLDOWN`, `DISABLED`, `UNKNOWN`). |
| `openai_compat.py` | 219 | `OpenAICompatProvider` — shared HTTP, retries, rate-limit parsing, response parsing. Subclasses override `completions_path`, `_build_headers`, `_strip_model_prefix`. |
| `provider_manager.py` | 273 | `ProviderManager` — registers providers with priorities, `complete()` walks ordered candidates, `_get_providers_for_request` selects healthy supporters. |
| `model_router.py` | 296 | `ModelRouter` — `RoutingDecision` for `(role, task_description) → model + fallback_models`. `ROLE_PROVIDER_MAP` lines 44–75. |
| `groq.py` | ~80 | Groq LPU; bare-name models (e.g. `llama-3.3-70b-versatile`). |
| `gemini.py` | ~80 | Google AI Studio via the OpenAI-compatible endpoint (`https://generativelanguage.googleapis.com/v1beta/openai`). Despite docstring claims, **not** native Gemini API. |
| `mistral.py` | ~80 | Mistral Codestral. |
| `cohere.py` | ~95 | Cohere v2. Sets `completions_path = "/chat"` (parent expects `/chat/completions`). Response parsing **inherits OpenAI format** which may not match Cohere v2 exactly. |
| `anthropic.py` | 252 | Direct Anthropic Messages API. Reimplements `complete()`; `_convert_messages` extracts `system` to top level. |
| `openrouter.py` | 437 | OpenRouter aggregator. Multi-key rotation (`_APIKeyState`), free-tier model retry budget, dry-run simulated responses. |
| `opencode.py` | ~90 | MiniMax via OpenAI-compat shim. `_strip_model_prefix` maps `minimax/minimax-m2.5` → native `MiniMax-M2.5`. |

### `relaycoder/engineering/` — Project Intelligence

| File | LOC | What's in it |
|------|-----|--------------|
| `memory_manager.py` | 229 | `EngineeringMemory`. Per-session JSON at `data/project_state_<sid>.json`. `get_context_for_agent(role)` returns role-filtered summary (now wired). |
| `project_state.py` | 248 | Pydantic models: `ProjectState`, `BugRecord`, `ExecutionRecord`, `ArchitectureDecision`. |
| `workspace_tracker.py` | 319 | SHA-256 hashing of workspace; diff detection; `generate_unified_diff` (difflib); `smart_write` skip logic. Ignore list lines ~110–113. |

### `relaycoder/memory/` — Persistence

| File | LOC | What's in it |
|------|-----|--------------|
| `store.py` | ~100 | Abstract `MemoryStore` interface. |
| `sqlite_store.py` | 278 | `SQLiteStore` via `aiosqlite`. 5 tables: `sessions`, `task_states`, `handoff_logs`, `file_snapshots`, `agent_logs`. |
| `redis_store.py` | ~115 | `RedisStore`. Only used if `REDIS_URL` env set. |

### `relaycoder/workspace/` — Workspace I/O

| File | LOC | What's in it |
|------|-----|--------------|
| `file_manager.py` | 241 | `FileManager`. Atomic write (`.tmp`+rename), `smart_write` hash-skip, `apply_patch` (string search/replace + fuzzy whitespace fallback), `copy_workspace_to_snapshot` / `restore_from_snapshot`. |
| `checkpoint.py` | 150 | `CheckpointManager`. JSON index at `data/.checkpoint_index.json`. Up to 10 snapshots, prunes oldest. Stores state JSON inside each snapshot dir. |
| `executor.py` | 203 | `CodeExecutor`. `validate_python_syntax` via `ast.parse`. `execute_python` via `asyncio.create_subprocess_exec` (30s timeout default). `check_dangerous_command` regex-only. |
| `project_mapper.py` | 266 | **ORPHAN.** AST-based project analyzer. Designed but never invoked by the runtime. |

### `relaycoder/skills/` — Procedural Guidance

| File | LOC | What's in it |
|------|-----|--------------|
| `base_skill.py` | 164 | `Skill` dataclass + `SkillCategory` enum + `to_context_string` formatter. |
| `registry.py` | 191 | `SkillRegistry`. Auto-discovers `relaycoder/skills/<cat>/skill.yaml`. PyYAML→JSON→regex fallback parser. |
| `loader.py` | ~137 | `SkillLoader.select_skills(task_description, role)`. Score = matched_triggers + matched_tags, boosts for role-match and priority, top 2 above `MIN_MATCH_SCORE=0.1`. `build_skill_context` returns formatted text. |
| `*/skill.yaml` | × 8 | YAML skill definitions: `architecture`, `backend`, `debugging`, `deployment`, `documentation`, `frontend`, `refactoring`, `testing`. |

### `relaycoder/utils/`

| File | What's in it |
|------|--------------|
| `logger.py` | `setup_logging`, sensitive-value regex masking. **Historically missing Groq/Gemini key patterns**; fix may or may not be merged. |
| `crypto.py` | API key encryption helpers (not used at runtime — keys are read plaintext from `.env`). |
| `sanitizer.py` | `sanitize_task_input` — rejects pathological prompts. |

## Critical Modules — Single-Sentence Purposes

```
relay_manager.py     → the only thing that decides what runs next
state.py             → the only thing that defines what "state" looks like
base.py (agents)     → the only thing that knows how to call an LLM
provider_manager.py  → the only thing that knows which API to talk to
file_manager.py      → the only thing that writes to disk
sqlite_store.py      → the only thing that survives a crash
context_assembler.py → the only thing that knows what an agent should be told
```

If you want to understand RelayCoder cold, read those seven files in that order.

## Entry Points

| Entry | How it starts |
|-------|---------------|
| `relaycoder run "<prompt>"` | `setup.py` console_script → `main.py:main` → `cli()` → `run()` → `RelayManager.run_task` |
| `relaycoder resume <sid>` | `run` cousin → `RelayManager.resume_task` |
| Programmatic | `from relaycoder.core.relay_manager import RelayManager; asyncio.run(RelayManager(settings).run_task(prompt, session_id=...))` |
| Tests | `pytest tests/` |

## Dependency Relationships (Code-Level)

```
main.py
  ├── config.get_settings
  ├── core.relay_manager.RelayManager
  ├── core.state.TaskStatus
  ├── utils.logger.setup_logging
  └── utils.sanitizer.sanitize_task_input

core.relay_manager.RelayManager
  ├── agents.{planner,coder,debugger,reviewer}
  ├── core.state.* + core.context_assembler + core.task_queue + core.token_tracker
  ├── engineering.memory_manager + engineering.workspace_tracker
  ├── memory.{sqlite_store, store, redis_store}
  ├── providers.{model_router, provider_manager, base, openai_compat, … 8 providers}
  ├── skills.{loader, registry}
  └── workspace.{checkpoint, executor, file_manager}

agents.base.BaseAgent
  ├── core.state.* + core.context_assembler + core.token_tracker
  └── providers.{provider_manager, model_router}

providers.provider_manager.ProviderManager
  └── providers.{base, openai_compat, every provider impl}

memory.sqlite_store.SQLiteStore  ─►  aiosqlite (3rd-party)
memory.redis_store.RedisStore    ─►  redis (3rd-party, optional)

workspace.file_manager.FileManager  ─►  pure stdlib (Path, hashlib, shutil)
workspace.executor.CodeExecutor     ─►  asyncio + subprocess

engineering.memory_manager  ─►  pydantic + json
skills.registry             ─►  pyyaml (optional fallback)
```

No circular imports observed.

## Execution-Critical Path (Minimum Files Touched per Run)

If you want to trace what *actually* runs for `relaycoder run "build a calculator"`:

```
1. main.py                        (CLI parse, banner, dispatch)
2. config.py                      (load .env)
3. core/relay_manager.py          (orchestrator __init__ + run_task + _run_loop)
4. providers/provider_manager.py  (register providers, complete())
5. providers/<one or more>.py     (whichever provider answers)
6. providers/openai_compat.py     (HTTP)
7. providers/model_router.py      (route() per agent)
8. core/state.py                  (TaskState mutation)
9. core/context_assembler.py      (prompt injection)
10. agents/base.py                (BaseAgent.call_llm + parse)
11. agents/planner.py             (plan generation)
12. agents/coder.py               (code generation)
13. agents/debugger.py            (error fixing)
14. agents/reviewer.py            (review)
15. workspace/file_manager.py     (write files, apply patches)
16. workspace/checkpoint.py       (every 3 steps + handoff)
17. engineering/memory_manager.py (per-step update)
18. engineering/workspace_tracker.py (pre-change snapshots + diff)
19. memory/sqlite_store.py        (persist state, handoffs, agent logs)
20. skills/loader.py + registry.py (skill selection)
21. core/token_tracker.py         (usage accounting)
22. utils/logger.py               (structured logs per session)
```

That's 22 files. The other ~25 are either orphan/test/utility.
