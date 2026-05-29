# SESSION BOOT PROMPT — RelayCoder

> **READ THIS FILE FIRST. THEN STOP AND DECIDE WHICH OTHER FILES YOU ACTUALLY NEED.**
> This folder (`/project_summary/`) is the canonical project memory. It exists so you do **not** re-read 10,000 lines of Python on every session.

---

## 1. What RelayCoder Is (in one paragraph)

RelayCoder is a Python 3.11+ CLI tool at `/Users/user1/agentic_system/` that runs **multi-agent autonomous coding** against **free-tier LLM APIs** (Groq, Gemini, Mistral, Cohere) with OpenRouter and MiniMax/OpenCode as last-resort fallbacks. Four agents — **Planner → Coder → Debugger → Reviewer** — collaborate via a shared `TaskState` Pydantic object orchestrated by `RelayManager` (`relaycoder/core/relay_manager.py`). The system is in a **"structural prototype that mostly works but produces low-quality outputs"** state — it has all the right abstractions (agents, skills, memory, checkpoints, diff tracking) but several of them are wired incorrectly or fail silently. The most recent live reproduction (session `reproX01`) confirmed: tasks marked `COMPLETED` even when the reviewer fails, calculator project files contain a literal Python `SyntaxError` from a malformed patch, and 4 of 6 providers are dead (invalid Mistral key, exhausted OpenRouter credits, rate-limited Gemini, Cohere never invoked). **Do not assume any agent does what its name implies until you have read the relevant section of `07_KNOWN_ISSUES.md`.**

---

## 2. Hard Rules for Future Sessions

1. **Do NOT scan the entire `relaycoder/` tree.** It is ~10K lines. The map in `02_REPOSITORY_MAP.md` lists what every file does. Read only the files relevant to your task.
2. **Do NOT re-derive architecture.** `01_ARCHITECTURE.md` has the call graph, layers, and async model. Trust it; if you suspect drift, run `git log -- relaycoder/core/relay_manager.py` to see if the orchestrator changed.
3. **Do NOT re-discover bugs.** `07_KNOWN_ISSUES.md` lists every known failure mode with file:line citations. If you hit something weird, check there first; it is probably already documented.
4. **Always assume free-tier rate limits are imminent.** The default model `llama-3.3-70b-versatile` on Groq has a ~30 RPM / ~6000 TPM cap; one bad task can lock it out for 30+ minutes. See `04_PROVIDER_SYSTEM.md` § "Rate-limit reality."
5. **Never trust `task_finished status="completed"` from the log** — it does NOT mean the code works. See `07_KNOWN_ISSUES.md` § "Silent fail-open in review loop."
6. **Use the venv at `/.venv/`** which is Python 3.14. If you cannot use it (sandbox/permissions), system Python 3.11 + `pip install --user click rich pydantic pydantic-settings aiohttp aiosqlite httpx structlog pyyaml tiktoken` works (verified 2026-05-27).
7. **The `.env` at the repo root contains real API keys.** Never log, print, copy, or paste these values. If you must reference them in a file, write `[REDACTED]`.

---

## 3. Map of This Folder — Read on Demand

| File | When to read |
|------|--------------|
| **`00_PROJECT_OVERVIEW.md`** | First time on the project / explaining to someone else |
| **`01_ARCHITECTURE.md`** | Designing or refactoring orchestration, async flow, or layers |
| **`02_REPOSITORY_MAP.md`** | Finding *which* file owns a concern — start here for any "where is X" |
| **`03_AGENT_SYSTEM.md`** | Touching `agents/`, prompts, planner/coder/debugger/reviewer behavior |
| **`04_PROVIDER_SYSTEM.md`** | Touching `providers/`, adding a model, debugging an API integration |
| **`05_EXECUTION_PIPELINE.md`** | Tracing what happens between `relaycoder run "..."` and a written file |
| **`06_MEMORY_SYSTEM.md`** | Touching SQLite store, engineering memory, context assembly, token tracking |
| **`07_KNOWN_ISSUES.md`** | **Read before fixing anything.** All documented bugs with line numbers. |
| **`08_DEBUGGING_GUIDE.md`** | A run failed and you need to diagnose what happened |
| **`09_API_CONTRACTS.md`** | Schema/format reference for every provider + the internal normalized format |
| **`10_DEPENDENCIES.md`** | Anything package-related, version bumps, security review |
| **`11_ENVIRONMENT_SETUP.md`** | Running locally, missing config, key not loading |
| **`12_FUTURE_ROADMAP.md`** | Asked "what's next" or designing a redesign |
| **`CRITICAL_FILES.md`** | A new agent needs the minimum-viable file list to touch the codebase safely |

---

## 4. How to Navigate the Repo Efficiently

```
agentic_system/
├── relaycoder/             ← All source. ~10K LOC. Use 02_REPOSITORY_MAP.md instead of scanning.
├── tests/                  ← Sparse pytest suite. Coverage is partial (see 07_KNOWN_ISSUES.md § "Test gaps").
├── data/                   ← SQLite DB + per-session engineering memory JSONs.
├── logs/                   ← Per-session structlog JSON (one file per session_id).
├── workspace/              ← Generated code. session_<id>/ subfolders, each with .snapshots/ checkpoints.
├── project_summary/        ← THIS FOLDER. Authoritative summary.
├── .env                    ← REAL API KEYS. Do not log or echo.
├── providers.yaml          ← Fallback chain override (used by config.load_providers_yaml).
├── requirements.txt        ← Missing `pyyaml` historically; see 10_DEPENDENCIES.md.
├── full_system_audit.md    ← Pre-existing audit with 11 issues. Some fixed, most still present.
└── auidit.md, auidit1.md, version1.5.md   ← Prior audit snapshots — historical only.
```

**Default search patterns:**
- "Where is the orchestration loop?" → `relaycoder/core/relay_manager.py:464` (`_run_loop`)
- "Where is the LLM call?" → `relaycoder/agents/base.py:208` (`call_llm`)
- "Where is patch extraction?" → `relaycoder/agents/base.py:117` (`extract_patches`)
- "Why was the file written here?" → grep logs `/logs/relaycoder_<session_id>.log` for `event=file_written`

---

## 5. Architecture Assumptions You Can Rely On

- **One async event loop**, single process. No threading, no multiprocessing. No queue workers. No Redis (unless configured). All "concurrency" is sequential `await`s.
- **No real provider abstraction for tool-calling or JSON-mode** — every agent prompts for JSON in plain text and parses with regex. Provider `response_format` is accepted by `BaseAgent.call_llm` but silently dropped by most providers.
- **All four agents share the same `ProviderManager`.** Roles get *suggested* models from `ModelRouter`, but routing is advisory; on failure they all fall through to whatever Groq Llama-70b is still available.
- **No tools / function-calling.** Agents only emit text; the orchestrator parses code blocks and SEARCH/REPLACE patches from that text.
- **State is a single Pydantic `TaskState` object** that is mutated in place and persisted to SQLite after every step. Resume is by `session_id`.
- **Workspace isolation:** every session gets `workspace/session_<id>/`. Checkpoints live in `workspace/session_<id>/.snapshots/<checkpoint_id>/`.

---

## 6. Provider Abstractions in 30 Seconds

There are **8 providers** (groq, gemini, mistral, cohere, anthropic, openai, openrouter, opencode). All except `anthropic` inherit from `OpenAICompatProvider` (`relaycoder/providers/openai_compat.py:35`). Provider differences are handled by subclass overrides of `completions_path`, `_build_headers`, and `_strip_model_prefix`. **There is no LLM-feature-level abstraction** — JSON mode, tool calling, and streaming are all assumed-OpenAI and largely unused. `AnthropicProvider` reimplements `complete()` because Anthropic's `system` field is top-level, not in `messages`.

Routing decisions live in `relaycoder/providers/model_router.py:154` (`route()`). The router suggests a model based on `AgentRole` and complexity but **does not verify** that any registered provider supports the suggested model — leading to the failure mode "router returns Codestral, only Groq is healthy, request 404s, fallback chain converges on Llama."

See `04_PROVIDER_SYSTEM.md` for the full matrix and `07_KNOWN_ISSUES.md` § "Router model/provider mismatch."

---

## 7. Debugging Strategy (in order)

1. **Find the session log** — `ls -lat logs/ | head` and open `logs/relaycoder_<session_id>.log`. It's JSON lines from `structlog`.
2. **Search for failure markers**: `grep -E "(error|failed|exhausted|cooldown|max_review_retries)" logs/relaycoder_<session_id>.log`
3. **Confirm the model that actually answered** — log line `fallback_model_success` shows the actual model used after fallback.
4. **Compare reviewer outputs** — three identical `passed=False score=50 issues=0` means the JSON-parse heuristic-fallback fired (see `07_KNOWN_ISSUES.md` § "Reviewer parser default").
5. **Reproduce minimally**: `PYTHONPATH=. python3 -c "from relaycoder.main import cli; cli(['run', '<prompt>', '--session', 'debug01'])"`. Outputs go to `workspace/session_debug01/`.

Full workflow in `08_DEBUGGING_GUIDE.md`.

---

## 8. Token-Efficiency Strategy

- **Re-read `project_summary/` files, not source.** Each summary file is ≤ 5 KB; the source it covers is 10× that.
- **Read `07_KNOWN_ISSUES.md` BEFORE opening a file** — saves re-deriving facts.
- **For "where is X defined" questions, use `02_REPOSITORY_MAP.md`'s table** instead of `grep`.
- If you do `grep`/`find`, target a specific subfolder (`relaycoder/providers/`, not `relaycoder/`).
- Avoid reading `relaycoder/core/relay_manager.py` end-to-end (944 lines). Use the line index in `02_REPOSITORY_MAP.md` to jump to the method you need.
- Avoid reading `workspace/` or `logs/` files unless explicitly debugging — they are large, redundant, and have no architectural information.

---

## 9. What This Folder Is NOT

- It is not a tutorial.
- It is not a substitute for code reading when **modifying** core logic — it tells you *what's there and why*; the canonical answer for *what runs* is the source.
- It does not document `tests/` (the suite is sparse and partly outdated).
- It does not document `auidit.md`, `auidit1.md`, `version1.5.md`, or `full_system_audit.md` — those are historical audit snapshots; `07_KNOWN_ISSUES.md` supersedes them.

---

## 10. Final Directive

If a user asks you to fix, refactor, or extend RelayCoder:

1. Read this file (done).
2. Read `02_REPOSITORY_MAP.md` to locate the relevant module.
3. Read `07_KNOWN_ISSUES.md` to check if the symptom is already documented.
4. Read the specific topic file (`03_AGENT_SYSTEM.md`, `04_PROVIDER_SYSTEM.md`, etc.).
5. Open only the source files you will actually change.
6. Before recommending an architectural change, scan `12_FUTURE_ROADMAP.md` — the redesign may already be planned.
