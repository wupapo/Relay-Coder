# 06 — Memory System

## 1. Two Memory Systems (Do Not Confuse)

RelayCoder has **two distinct, non-overlapping persistence layers**:

| Layer | What it holds | Backend | Lives in |
|-------|---------------|---------|----------|
| **MemoryStore** (`memory/`) | Orchestrator state: sessions, task states, handoffs, file snapshots, agent action logs | SQLite (default) or Redis | `data/relaycoder.db` |
| **EngineeringMemory** (`engineering/`) | Project understanding: architecture summary, file relationships, bug records, decisions, recent failures | JSON files | `data/project_state_<sid>.json` |

`MemoryStore` is *what to resume from*. `EngineeringMemory` is *what to tell agents about the project*.

A third "memory" — workspace files themselves — is managed by `FileManager` and `CheckpointManager`. Snapshots live in `workspace/session_<sid>/.snapshots/<cid>/`.

## 2. MemoryStore (Persistence Layer)

### Abstract interface — `memory/store.py`

```python
class MemoryStore(ABC):
    async def initialize(self): ...
    async def save_session(self, session_id, metadata): ...
    async def save_state(self, state: TaskState): ...
    async def load_latest_state(self, session_id) -> TaskState | None: ...
    async def list_sessions(self) -> list[dict]: ...
    async def log_handoff(self, task_id, handoff): ...
    async def save_file_snapshot(self, task_id, checkpoint_id, file_path, content): ...
    async def log_agent_action(self, task_id, agent_role, action, details): ...
    async def close(self): ...
```

### SQLiteStore — `memory/sqlite_store.py`

Default backend. Uses `aiosqlite` (one async connection, lazy-opened).

**Schema** (`SCHEMA_SQL`, lines 24–79):

```sql
CREATE TABLE sessions (
  session_id TEXT PRIMARY KEY,
  task_goal TEXT,
  status TEXT,
  metadata_json TEXT,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE task_states (
  task_id TEXT PRIMARY KEY,
  session_id TEXT REFERENCES sessions(session_id),
  state_json TEXT,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE handoff_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT REFERENCES task_states(task_id),
  from_agent TEXT, to_agent TEXT, reason TEXT,
  summary TEXT,
  token_usage_json TEXT,
  timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE file_snapshots (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT, checkpoint_id TEXT,
  file_path TEXT, content TEXT,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE agent_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT REFERENCES task_states(task_id),
  agent_role TEXT, action TEXT,
  details_json TEXT,
  timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- + 5 indexes on (session_id), (task_id), (task_id, checkpoint_id)
```

**Operational notes**:
- `save_session` uses `ON CONFLICT(session_id) DO UPDATE` upsert.
- `save_state` upserts on `task_id`.
- No schema versioning / migrations. Rename a field on `TaskState` → existing rows fail to deserialise on `load_latest_state`.
- Connection lifecycle now correctly closed via `RelayManager._run_loop.finally → store.close()` (post-audit fix).
- No transactions wrap multi-step writes; each method is its own atomic statement.

### RedisStore — `memory/redis_store.py`

Optional. Activated by setting `REDIS_URL` env var. Mirrors interface using Redis primitives:
- `session:<id>` HSET — session metadata.
- `state:<task_id>` STRING — pickled/JSON state.
- `session_state:<sid>` STRING — task_id pointer for "latest state."
- `handoffs:<task_id>` LIST.
- `snapshot:<task_id>:<cid>` HASH.

**Known gap**: `save_state` doesn't atomically update `session_state:<sid>` pointer — race-y under concurrent writes (rare in single-process use).

## 3. EngineeringMemory (Project Understanding Layer)

### `engineering/memory_manager.py`

```python
class EngineeringMemory:
    def __init__(self, data_dir: Path)
    def load(self, session_id: str) -> ProjectState
    def save(self, state: ProjectState | None = None, session_id: str | None = None)
    def update_from_step(self, step: StepResult, session_id: str)
    def set_architecture_summary(self, summary: str)
    def set_current_focus(self, focus: str)
    def get_context_for_agent(self, role: AgentRole, max_length: int = 1500) -> str
    def get_state_summary(self) -> dict
```

**File layout**: `data/project_state_<session_id>.json` (one per session). Default session id is `"default"` for the `relaycoder memory` CLI display.

### `engineering/project_state.py`

`ProjectState` Pydantic model — the schema:

```python
class ProjectState(BaseModel):
    project_goal: str = ""
    current_focus: str = ""
    architecture_summary: str = ""

    file_relationships: dict[str, list[str]] = {}     # never populated (no ProjectMapper wiring)
    created_files: list[str] = []
    modified_files: list[str] = []
    patterns: list[str] = []
    decisions: list[ArchitectureDecision] = []
    known_bugs: list[BugRecord] = []
    resolved_bugs: list[BugRecord] = []
    execution_history: list[ExecutionRecord] = []     # capped at 20
    recent_failures: list[str] = []                   # capped at 10

    version: int = 0                                  # mark_updated increments
    updated_at: datetime | None = None
```

`BugRecord(error_type, message, file, resolved, …)`, `ExecutionRecord(command, success, stderr_snippet, …)`, `ArchitectureDecision(title, rationale, …)`.

### `get_context_for_agent` — the agent-facing interface

Returns a role-filtered, length-capped string:

| Role | Includes |
|------|----------|
| PLANNER | architecture_summary, recent decisions, top file_relationships |
| CODER | patterns (top 3), known_bugs (top 3 unresolved), recent_failures (top 3) |
| DEBUGGER | known_bugs (all unresolved), recent_failures (top 5), execution_history (top 5 failed) |
| REVIEWER | architecture_summary, ProjectState summary (counts) |

Capped at `max_length=1500` chars by default. **This is now actually called** by `ContextAssembler._get_memory_context` (the original `auidit.md` complaint that this was unwired has been fixed).

## 4. ContextAssembler — Memory Injection Bridge

`core/context_assembler.py`:

```python
class ContextAssembler:
    MAX_MEMORY_TOKENS = 400
    MAX_SKILLS_TOKENS = 300
    MAX_FILES_TOKENS = 600

    def __init__(self, engineering_memory, skill_loader): ...

    def assemble(self, state: TaskState, role: AgentRole) -> str:
        sections = []
        mem = self._get_memory_context(role)         # → EngineeringMemory.get_context_for_agent
        if mem: sections.append(mem)
        skl = self._get_skills_context(state.task_goal, role)  # → SkillLoader.build_skill_context
        if skl: sections.append(skl)
        if state.user_answers:
            sections.append("USER CLARIFICATIONS:\n" + "\n".join(
                f"Q: {q}\nA: {a}" for q, a in state.user_answers.items()))
        return "\n\n".join(sections)
```

Called from `BaseAgent.build_messages` line 334 and appended to the user message before LLM call.

**If `context_assembler` is None or `state` is None, agents receive zero memory/skills context.** This is the single point of failure for the entire memory subsystem at the prompt level.

## 5. Vector Systems / Semantic Retrieval

**There are none.**

There is no:
- embedding store
- vector index
- semantic search
- code-aware AST graph traversal (despite `ProjectMapper` being defined and unused)
- RAG retrieval

All "memory recall" is keyword-based or full-text-included via `ContextAssembler`. This is a known weakness for multi-file projects — see `12_FUTURE_ROADMAP.md` § "Add semantic retrieval."

## 6. Caching

| Cache | Where | TTL / eviction |
|-------|-------|----------------|
| `get_settings()` | `config.py:230` cached singleton | Process lifetime |
| `SkillRegistry._skills` | `skills/registry.py` | Lazy-loaded once on first call to `get_all_skills` |
| `WorkspaceTracker._baseline` | in-memory dict | Reset at session start + per handoff |
| `WorkspaceTracker._pre_change_hashes` | in-memory dict | Reset per coding/debug step |
| `FileManager.write_stats`? | inferred — `writes_total/writes_skipped` always 0 in logs | Telemetry bug; see `07_KNOWN_ISSUES.md` |
| `ProviderHealth` per provider | in-memory | Process lifetime |
| `ModelRouter._user_overrides` | in-memory | Loaded once at init from env + providers.yaml |

**No HTTP response caching.** Identical prompts call the LLM again.

## 7. Context Management

### Token budgeting

`core/token_tracker.py`:
- `record_usage(agent, model, prompt_tokens, completion_tokens)`.
- Per-agent + per-model + global counters.
- `check_threshold(model, used)`:
  - `ThresholdLevel.OK` < 70% of `threshold = ModelConfig.get_context_window(model) * threshold_pct/100`.
  - `WARNING` ≥ 70% of threshold.
  - `CRITICAL` ≥ 95% of threshold.
  - `EXCEEDED` ≥ threshold.
- `should_handoff(model)` = True when level ≥ CRITICAL.

`ModelConfig.CONTEXT_WINDOWS` in `config.py:21–66` lists ~30 models with context sizes. Unknown models default to 128K.

### Prompt assembly budgets

`BaseAgent` does not strictly enforce token budgets. Loose caps:
- Coder: `max_tokens=6000` response, `max_total=8000` chars of file content included.
- Debugger: `max_tokens=6000`.
- Reviewer: reads up to ~8 KB of files, `max_tokens=3000`.
- Planner: `max_tokens=2048`.

### Compression during handoff

`state.get_compressed_summary()` (on `TaskState`) emits a short string summarising completed steps, errors, pending tasks. Added to handoff context alongside `engineering_memory.state.get_context_summary(max_length=500)` and workspace diff.

## 8. Token Optimisation Strategies (Currently Implemented)

1. **SEARCH/REPLACE patches** over full-file rewrites (when LLM cooperates).
2. **`FileManager.smart_write` hash-skip** — avoids rewriting an unchanged file.
3. **Selective file inclusion** in Coder prompts (`_select_relevant_files` — broken but intended).
4. **Role-specific memory filtering** in `EngineeringMemory.get_context_for_agent`.
5. **Skill-trigger filtering** — only top-2 skills included.
6. **Capped engineering-memory context** at 1500 chars.

Currently *not* implemented:
1. Per-message token counting / prompt budgeting.
2. Diff-only reviews (Reviewer still reads files, not diffs).
3. Semantic dedup of similar prior messages.
4. Cross-session memory reuse.

## 9. File Loading Logic

```
state.current_files: dict[str, str]   ← {rel_path: hash}
   ↑ populated by _sync_files_to_state(state) after every step
   ↑ via FileManager.get_file_hashes() → walks workspace, hashes text files

file contents loaded on demand:
   • CoderAgent._select_relevant_files → reads via FileManager.read_file
   • ReviewerAgent.execute → reads up to ~8 KB total
   • CheckpointManager.create_checkpoint → calls FileManager.copy_workspace_to_snapshot

WorkspaceTracker tracks file changes by hash:
   • set_baseline → snapshot_hashes at session start + handoff
   • take_pre_change_snapshots → before each code/debug step
   • detect_changes → compare current vs baseline → WorkspaceDiff
   • generate_unified_diff(old, new) → difflib.unified_diff, capped at 6000 chars
```

## 10. CheckpointManager — Workspace History

`workspace/checkpoint.py`:
- Index: `data/.checkpoint_index.json` (post-fix; originally inside workspace).
- Max 10 checkpoints per session (`MAX_CHECKPOINTS`).
- Each checkpoint:
  - copy of all non-`.snapshots` workspace files into `workspace/session_<sid>/.snapshots/<cid>/`
  - `_state.json` containing serialised `TaskState`
  - index entry: `{checkpoint_id, label, task_id, session_id, status, completed_steps, created_at}`
- Created:
  - Every 3 execution loop iterations.
  - Before any handoff (`label="pre_handoff"`).
- Restored via `relaycoder rollback <session_id>` → restores files via `FileManager.restore_from_snapshot` + deserialises `_state.json`.

**Subtle issue**: `restore_from_snapshot` wipes all non-`.snapshots` workspace files before copying back. If the user has uncommitted scratch files, they will be deleted.

## 11. Data Files & Their Lifetime

| Path | Lifecycle |
|------|-----------|
| `data/relaycoder.db` | Created on first run, grows monotonically; nothing prunes. |
| `data/project_state_<sid>.json` | Created on session start, updated after every step, never deleted automatically. |
| `data/.checkpoint_index.json` | Updated on every checkpoint create; pruned when count > 10 (per session). |
| `workspace/session_<sid>/` | Created on session start, never deleted. |
| `workspace/session_<sid>/.snapshots/<cid>/` | Created on each checkpoint; pruned when count > 10. |
| `logs/relaycoder_<sid>.log` | Rotated only if you delete it manually. |
| `logs/relaycoder.log` | Global log; can grow large (~700 KB observed). |

There is no garbage collector. Long-running deployments would accumulate `workspace/`, `data/`, and `logs/` indefinitely.
