# 11 — Environment Setup

## 1. Environment Variables (full reference)

All set via `.env` at the repo root, or via real env vars. Loaded by `Settings` (`relaycoder/config.py`).

### Required (at least one)

| Variable | Purpose | Format example |
|----------|---------|----------------|
| `GROQ_API_KEY` | Groq LPU inference | `gsk_…` |
| `GEMINI_API_KEY` | Google AI Studio (via OpenAI shim) | `AIzaSy…` |
| `MISTRAL_API_KEY` | Mistral Codestral | mixed-case 32-char |
| `COHERE_API_KEY` | Cohere v2 | mixed-case 40-char |
| `OPENROUTER_API_KEYS` | Comma-separated list of OpenRouter keys | `sk-or-v1-…,sk-or-v1-…` |

### Optional

| Variable | Purpose |
|----------|---------|
| `ANTHROPIC_API_KEY` | Direct Anthropic access |
| `OPENAI_API_KEY` | Direct OpenAI |
| `OPENCODE_API_KEY` | MiniMax (last resort) |
| `OPENCODE_BASE_URL` | Override MiniMax endpoint (default `https://api.minimax.io/v1`) |

### Model / Routing

| Variable | Default | Description |
|----------|---------|-------------|
| `DEFAULT_MODEL` | `llama-3.3-70b-versatile` | Used when router has no role decision |
| `FALLBACK_MODEL` | `google/gemma-4-31b-it:free` | Round-robin target on handoff |
| `BUDGET_MODEL` | `meta-llama/llama-3.1-70b-instruct` (or similar) | Cheapest acceptable |
| `ROUTING_PLANNER` | (empty) | Force planner model (overrides router) |
| `ROUTING_CODER` | (empty) | Force coder model |
| `ROUTING_DEBUGGER` | (empty) | Force debugger model |
| `ROUTING_REVIEWER` | (empty) | Force reviewer model |

### Token & Retries

| Variable | Default | Range |
|----------|---------|-------|
| `TOKEN_THRESHOLD_PCT` | `80` | 10..99 — % of context window before handoff |
| `MAX_RETRIES` | `3` | 1..10 — per-request retries |
| `RETRY_DELAY` | `2.0` | 0.1..30 — base seconds for exponential backoff |

### Paths

| Variable | Default | Description |
|----------|---------|-------------|
| `WORKSPACE_DIR` | `./workspace` | Where generated code lives (subdirs per session) |
| `DB_PATH` | `./data/relaycoder.db` | SQLite database |
| `LOG_DIR` | `./logs` | Per-session structlog files |
| `LOG_LEVEL` | `INFO` | DEBUG / INFO / WARNING / ERROR / CRITICAL |

### Execution

| Variable | Default | Description |
|----------|---------|-------------|
| `EXECUTION_TIMEOUT` | `30` | Seconds for `CodeExecutor.execute_python` |
| `ALLOW_CODE_EXECUTION` | `true` | ⚠ Disable in production |
| `WORKSPACE_MODE` | `isolated` | `"isolated"` per-session subdir; `"flat"` shared workspace |

### Optional Redis

| Variable | Default | Description |
|----------|---------|-------------|
| `REDIS_URL` | empty | If set, replaces SQLite with `RedisStore` |

### Provider Config

| Variable | Default | Description |
|----------|---------|-------------|
| `PROVIDERS_CONFIG` | `./providers.yaml` | Path to YAML for fallback-chain + routing overrides |
| `OPENROUTER_APP_NAME` | `RelayCoder` | Sent as `X-Title` / `HTTP-Referer` header |

## 2. Installation

### Fresh install (recommended)
```bash
cd /path/to/agentic_system
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e .
cp .env.example .env  # if .env.example exists, else create .env manually
# Edit .env with your API keys
```

### Pre-existing `.venv` in this repo (Python 3.14)
```bash
source /Users/user1/agentic_system/.venv/bin/activate
relaycoder --version
```

### If your shell can't access the bundled venv (sandbox restrictions)
```bash
# Install deps into user site of system Python 3.11
/usr/local/bin/python3 -m pip install --user \
    click rich pydantic pydantic-settings \
    aiohttp aiosqlite httpx structlog pyyaml tiktoken
# Run directly via Python:
PYTHONPATH=/Users/user1/agentic_system /usr/local/bin/python3 \
    -c "from relaycoder.main import cli; cli(['config'])"
```
Verified working on 2026-05-27. The `relaycoder` console-script entrypoint may be blocked by macOS code-signing; the `python3 -c "from relaycoder.main import cli; cli([...])"` form bypasses that.

## 3. Quickstart

```bash
# Show banner + config panel + run a task interactively
relaycoder run "Build a Python REST API with FastAPI"

# Dry-run (no API keys needed; uses OpenRouter's built-in mock responses)
relaycoder run "Build a calculator module" --dry-run

# Provide custom session id
relaycoder run "Refactor module X" --session my-task-001

# Resume an interrupted session
relaycoder resume <session_id>

# Inspect status / list sessions
relaycoder status <session_id>
relaycoder list

# Rollback to last checkpoint
relaycoder rollback <session_id> --confirm

# Inspect config
relaycoder config

# Inspect provider health (in-process; resets each invocation)
relaycoder providers

# List available skills
relaycoder skills

# Inspect engineering memory
relaycoder memory                  # default session
relaycoder memory <session_id>
```

## 4. Runtime Configuration via `providers.yaml`

`providers.yaml` (optional) overrides routing decisions and fallback chain:

```yaml
fallback_chain:
  - groq
  - gemini
  - mistral
  - cohere
  - anthropic
  - openai
  - openrouter
  - opencode

routing:
  planner: gemini-2.5-pro
  coder: codestral-latest
  debugger: llama-3.3-70b-versatile
  reviewer: gemini-2.5-flash-lite
```

Path is `./providers.yaml` by default (relative to CWD); override via `PROVIDERS_CONFIG` env var.

## 5. Local Development Workflow

```bash
# 1. Edit code in relaycoder/
# 2. Re-install in editable mode is unnecessary (pip install -e . is one-shot)
# 3. Run tests
pytest -v
# 4. Run with verbose logging
relaycoder run "…" --verbose
# 5. Inspect a specific session's log
tail -f logs/relaycoder_<sid>.log | python3 -c "
import sys, json
for line in sys.stdin:
    d = json.loads(line)
    print(d.get('event','?'), '-', d.get('level','?'), '-', {k:v for k,v in d.items() if k not in ('event','level','timestamp','logger')})
"
```

## 6. Workspace Layout (Generated at Runtime)

```
agentic_system/
├── data/
│   ├── relaycoder.db                        ← SQLite, all sessions
│   ├── project_state_<sid>.json             ← engineering memory per session
│   └── .checkpoint_index.json               ← global checkpoint registry
├── logs/
│   ├── relaycoder.log                       ← global log (grows large)
│   └── relaycoder_<sid>.log                 ← per-session JSON Lines
└── workspace/
    └── session_<sid>/
        ├── <generated files>
        └── .snapshots/
            └── <checkpoint_id>/
                ├── _state.json              ← serialised TaskState
                └── <snapshot of files>
```

`.snapshots/` is excluded from baseline hashing and from workspace wipes during restore.

## 7. Deployment Notes

RelayCoder is **not production-ready**. If you must deploy:

| Concern | Action |
|---------|--------|
| Code execution | Set `ALLOW_CODE_EXECUTION=false`. Better: run the whole process inside a Docker container with a read-only host mount. |
| API key safety | Never bake `.env` into an image. Use mounted secrets (Docker / k8s). |
| Persistence | Replace SQLite with Postgres + add proper migrations. |
| Concurrency | Single-process; if you need throughput, spawn N separate processes with isolated `workspace/` and `data/`. |
| Logging | Pipe `logs/` JSON to a log aggregator (Loki / Vector). Apply secret scrubbing at the aggregator layer too. |
| Monitoring | Add Prometheus metrics (see `08_DEBUGGING_GUIDE.md` § Observability recommendations). |
| Updates | No live-reload; restart the CLI process. |

## 8. Common Setup Failures

### `ModuleNotFoundError: No module named 'click'`
Pip install missed; reactivate venv or `pip install -e .` from repo root.

### `No module named 'pydantic_core._pydantic_core'`
Venv binary was built for a different Python version. Recreate the venv with your active Python.

### `PyYAML not installed` warning in logs
`pyyaml` missing from venv. `pip install pyyaml>=6`.

### `relaycoder: command not found` after install
- Console script entrypoint blocked by macOS code-signing.
- Workaround: `python -m relaycoder.main <args>` or `python -c "from relaycoder.main import cli; cli(['<command>', '<args>'])"`.

### `No providers configured` panel on `relaycoder run`
- `.env` not at the directory you ran from (CWD-sensitive).
- Run from `/Users/user1/agentic_system/` (or wherever `.env` lives).
- Verify with `relaycoder config` — it will print `[red]No providers configured[/red]` if so.

### Grill Me hangs on stdin
- Running in non-TTY environment.
- Workaround: `relaycoder run "…" < /dev/null`.

### "All providers failed" on every step
- All keys invalid or rate-limited. Run the smoke test in `08_DEBUGGING_GUIDE.md` § 5.

## 9. Tear-Down

```bash
# Remove all data
rm -rf data/ logs/ workspace/

# Or selectively
rm -rf workspace/session_<sid>/   # one session
sqlite3 data/relaycoder.db "DELETE FROM sessions WHERE session_id='<sid>'; …"
```

There is no `relaycoder` subcommand for this; data is cleaned manually.

## 10. Minimum Verification After Setup

```bash
# 1. CLI works
relaycoder --version

# 2. Config loads
relaycoder config

# 3. Providers register
relaycoder providers

# 4. Skills load
relaycoder skills | head -5

# 5. Dry-run produces output
relaycoder run "say hi" --dry-run --session smoke01
ls workspace/session_smoke01/   # should have at least one file
```

If steps 1–4 work and step 5 produces *any* file, the install is functional. Real-task quality depends on healthy provider keys.
