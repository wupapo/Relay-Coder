# 08 — Debugging Guide

## 1. The Triage Algorithm

When a run looks wrong, follow this order. Stop as soon as you find the cause.

```
1. Look at the CLI summary panel — what does it claim?
2. Open the session log: logs/relaycoder_<sid>.log
3. Search for error markers (rate_limited, exhausted, failed, max_review_retries)
4. Search for the actual model that served each agent (fallback_model_success)
5. Search for malformed file paths (file_written path=".*[{}<>]")
6. Open the generated files in workspace/session_<sid>/ — inspect for syntax errors
7. Compare ReviewerAgent verdict (review_completed passed=…) with claimed task status
8. Check provider config via: PYTHONPATH=. python3 -c "from relaycoder.main import cli; cli(['providers'])"
9. Validate .env keys with a one-shot ping (see § 5)
10. Reproduce with --session debug<N> and compare outputs
```

## 2. Anatomy of a Session Log

Each session writes `logs/relaycoder_<sid>.log` as **JSON Lines** from `structlog`. Each line:

```json
{"timestamp": "2026-05-27T13:04:09.857347Z",
 "level": "info",
 "logger": "file_manager",
 "event": "file_written",
 "path": "app/routes.py",
 "size": 74,
 "hash": "8a29ce315c80678f"}
```

**Key event names to grep**:

| Event | What it means |
|-------|---------------|
| `task_started` | Run started. Includes goal, provider count, skill count |
| `planning_start` / `planning_done` | Planner agent execution |
| `plan_created` | Planner emitted N steps and M questions |
| `grill_me_questions` | Clarifying Q&A triggered |
| `loop_step` | Each tick of `_run_loop` with `action` (code/debug/review/complete/failed) |
| `coding_step` | Coder agent invoked for a specific step description |
| `coder_execute` | Coder LLM call about to fire |
| `structured_response_parsed` | Coder/Debugger's JSON parsing succeeded — includes `patches=N new_files=M` |
| `file_written` | FileManager wrote a file. Path = relative to session workspace |
| `patch_applied` | A SEARCH/REPLACE patch was applied |
| `json_patch_applied` | Strategy 1 (structured JSON) patch path |
| `json_debug_patch_applied` | Debugger via Strategy 1 |
| `debugger_execute` | Debugger run started |
| `structured_debug_parsed` | Debugger JSON parsing succeeded |
| `skills_selected` | SkillLoader picked top-N skills for this agent role |
| `provider_failed_trying_next` | One provider rejected the request; manager moving on |
| `api_error` | HTTP error from a provider (status, detail) |
| `request_retry` | Same request retried at the HTTP layer |
| `model_failed_trying_fallbacks` | Primary model failed; iterating BaseAgent.fallback_models |
| `trying_fallback_model` | About to try a fallback model name |
| `fallback_model_success` | Fallback model succeeded — `original_model → new_model` |
| `reviewer_execute` | Reviewer agent fired |
| `review_completed` | Reviewer returned a verdict |
| `max_review_retries` | ⚠ Orchestrator giving up on review; accepting as-is |
| `handoff_starting` / `handoff_complete` | Token-threshold handoff |
| `snapshot_created` / `checkpoint_created` | Workspace snapshot for rollback |
| `task_finished` | Final summary (status, steps_completed, total_tokens, writes_total, writes_skipped) |

## 3. Common Failure Signatures

### "Task completed but the code is broken"
- Symptom in log: `review_completed passed=False ...` × 3 → `max_review_retries` → `task_finished status=completed`
- Root cause: KI-001 (silent fail-open).
- Remediation: trust the reviewer; if you see `max_review_retries` in the log, treat the output as suspect.

### "Files appear with weird names like `.calculator {` or `body {`"
- Symptom in log: `file_written path=".calculator {"` (the path looks like a CSS rule fragment or HTML tag).
- Root cause: KI-003.
- Remediation: delete the phantom files from workspace; rerun.

### "Only one model answered everything"
- Symptom in log: `fallback_model_success original_model=<X> new_model=llama-3.3-70b-versatile` for multiple roles.
- Root cause: KI-005 single-model convergence; usually triggered by KI-008 (router/provider mismatch) plus dead provider keys.
- Remediation: check each provider's key independently (§ 5).

### "Task hangs at Grill Me"
- Symptom on stdout: `╭─── 🔥 GRILL ME ───…` then no further progress.
- Cause: `input()` waiting for stdin. If running in CI / non-TTY, EOFError exits the loop but you may not see a clean error.
- Remediation: pipe `</dev/null` to skip; redirect stdin from a file with answers; or modify Planner prompt to not emit questions.

### "Patches succeed but the file looks identical to before"
- Symptom in log: `patch_applied path=foo.py` but `_sync_files_to_state` shows same hash as before.
- Cause: SEARCH/REPLACE failed silently in `apply_patch`; fuzzy match found no candidate; patch was a no-op.
- Remediation: open the file; manually diff against the pre-snapshot in `workspace/session_<sid>/.snapshots/<latest_cid>/`.

### "Mistral / Gemini / OpenRouter rejected the call"
- Symptom in log: `api_error status=<code> detail=...`
- Common codes:
  - **401**: API key invalid → rotate `.env`.
  - **402**: Out of credits (OpenRouter) → top up or drop OpenRouter from chain.
  - **404**: Model not found → wrong model alias on this provider (KI-008).
  - **429**: Rate-limited → wait or use a cheaper model.

### "Cohere never appears in logs"
- Cause: routing degrades to Groq before reaching Cohere; primary roles use Cohere only for SUMMARY which isn't called in current orchestration.
- See KI-013 — Cohere v2 parsing is untested; treat any "Cohere succeeded" with skepticism.

### "Same prompt produces wildly different outputs"
- Cause: temperature ≥ 0.1, no seed (KI-027).
- Remediation: pass `--model llama-3.1-8b-instant` for cheaper experiments; manually edit `agents/<name>.py` to set `temperature=0.0` for reproducibility while debugging.

## 4. Reproducing a Bug Minimally

### Live one-shot reproduction
```bash
# from /Users/user1/agentic_system
PYTHONPATH=. python3 -c "
from relaycoder.main import cli
cli(['run', 'YOUR PROMPT HERE', '--session', 'debug01'])
" </dev/null
```
Outputs go to `workspace/session_debug01/`.

### Reproducing without API calls (dry-run)
- Set all API keys to empty in `.env`.
- Run as above. OpenRouter falls into its built-in dry-run mode that returns context-aware mock responses; useful for testing orchestration logic without quota.

### Reproducing a specific stage (Planner only)
```python
import asyncio
from relaycoder.config import get_settings
from relaycoder.core.relay_manager import RelayManager
from relaycoder.core.state import TaskState, TaskStatus, AgentRole

settings = get_settings()
relay = RelayManager(settings)
state = TaskState(task_goal="build calc", status=TaskStatus.PLANNING)
agents = relay._make_agents(relay._current_model)
result = asyncio.run(agents[AgentRole.PLANNER].execute(state))
print(result.plan_steps, result.questions_for_user)
```

### Reproducing a single provider directly
```python
import asyncio
from relaycoder.providers.groq import GroqProvider
prov = GroqProvider(api_key="…")
result = asyncio.run(prov.complete(
    messages=[{"role":"user","content":"say hi"}],
    model="llama-3.3-70b-versatile",
    max_tokens=64,
))
print(result.success, result.content, result.usage)
asyncio.run(prov.close())
```

## 5. Per-Provider Smoke Test

```bash
PYTHONPATH=. python3 - <<'EOF'
import asyncio
from relaycoder.config import get_settings
from relaycoder.providers.groq import GroqProvider
from relaycoder.providers.gemini import GeminiProvider
from relaycoder.providers.mistral import MistralProvider
from relaycoder.providers.cohere import CohereProvider

async def ping(name, prov, model):
    r = await prov.complete(
        messages=[{"role":"user","content":"one word: OK"}],
        model=model, max_tokens=8)
    print(f"{name}: success={r.success} content={r.content[:50]!r} err={r.error}")
    await prov.close()

s = get_settings()
async def main():
    if s.groq_api_key: await ping("groq", GroqProvider(api_key=s.groq_api_key), "llama-3.1-8b-instant")
    if s.gemini_api_key: await ping("gemini", GeminiProvider(api_key=s.gemini_api_key), "gemini-2.5-flash-lite")
    if s.mistral_api_key: await ping("mistral", MistralProvider(api_key=s.mistral_api_key), "codestral-latest")
    if s.cohere_api_key: await ping("cohere", CohereProvider(api_key=s.cohere_api_key), "command-r-08-2024")

asyncio.run(main())
EOF
```

## 6. Health Monitoring

The CLI exposes provider health:

```bash
PYTHONPATH=. python3 -c "from relaycoder.main import cli; cli(['providers'])"
```

Outputs a table with `Status`, `Enabled`, `Requests`, `Errors`, `Tokens` per provider, plus the current model routing table.

**Note**: `Status` reflects in-process state; restarting the CLI resets to `UNKNOWN` for everyone. Persisted health would require a small SQLite table addition.

## 7. Crash Analysis Workflow

When a run dies with a Python traceback:

1. **Look for `loop_error` in the log** — `RelayManager._run_loop` catches and logs unexpected exceptions before marking task FAILED.
2. **Grep for the last `file_written` or `coder_execute` line** to localise which step crashed.
3. **Check the snapshot index**: `cat data/.checkpoint_index.json | python3 -m json.tool | grep -A 3 <sid>`. Restore via `relaycoder rollback <sid>`.
4. **Check SQLite for the last good state**:
   ```bash
   sqlite3 data/relaycoder.db "SELECT task_id, status, length(state_json) FROM task_states ORDER BY updated_at DESC LIMIT 5"
   ```
5. **Decode the state JSON** for the latest task to see what was in flight:
   ```bash
   sqlite3 data/relaycoder.db "SELECT state_json FROM task_states WHERE task_id='<tid>'" \
     | python3 -m json.tool | head -100
   ```

## 8. Tracing Methods

### Add ad-hoc tracing
```python
import structlog
log = structlog.get_logger("debug_trace")
log.info("here", local_var=x)
```
All `structlog` lines go to the per-session file automatically once `setup_logging(session_id=…)` has run.

### Increase verbosity
```bash
relaycoder run "…" --verbose
# Sets log level to DEBUG; httpx and aiosqlite become chatty.
```

### Trace a specific HTTP call
- Hot-patch `httpx`:
  ```python
  from httpx._client import AsyncClient
  orig = AsyncClient.send
  async def traced(self, req, **kw):
      print("→", req.method, req.url, dict(req.headers.items())[:5])
      r = await orig(self, req, **kw)
      print("←", r.status_code, len(r.content))
      return r
  AsyncClient.send = traced
  ```

## 9. Health Monitoring Recommendations

Currently absent; add for production-readiness:

| Metric | How to compute | Surface |
|--------|----------------|---------|
| Tasks completed per hour | Count `task_finished` events | Prometheus / log aggregator |
| Reviewer accept-as-is rate | Count `max_review_retries` ÷ `task_finished` | Same |
| Provider failure rate | `provider_failed_trying_next` per provider per minute | Per-provider gauge |
| Average task tokens | Sum `task_finished.total_tokens` / count | Histogram |
| Single-model convergence ratio | (# tasks where all 4 agent roles used same model) / total | Custom gauge |
| Phantom-file count | grep `file_written path=".*[{}<>]"` | Counter |

## 10. Useful One-Liners

```bash
# All tasks marked completed but reviewer said no — the silent failures
grep "max_review_retries" logs/*.log | sort -u

# Phantom files ever written
grep -E "file_written.*path=\".*[{}<>]" logs/*.log

# Provider failure breakdown for a session
grep "provider_failed_trying_next" logs/relaycoder_<sid>.log | \
  python3 -c "import sys,json; [print(json.loads(l).get('provider','?')) for l in sys.stdin]" | sort | uniq -c

# Token spend per session
grep "task_finished" logs/*.log | python3 -c "
import sys,json,re
for l in sys.stdin:
    d = json.loads(l)
    print(d.get('task_id','?'), d.get('total_tokens','?'), d.get('status','?'))
"

# Which model actually answered each agent role
grep -E "fallback_model_success|coder_execute|debugger_execute|reviewer_execute|planner_execute" logs/relaycoder_<sid>.log

# Show the current state snapshot for a session
sqlite3 data/relaycoder.db "SELECT state_json FROM task_states WHERE session_id='<sid>' ORDER BY updated_at DESC LIMIT 1" \
  | python3 -m json.tool
```

## 11. Observability Recommendations (Future)

1. **Bind `session_id` and `task_id` as structlog contextvars** so every line carries them automatically.
2. **Emit a separate `metrics` log file** with JSON metrics per task (tokens, latency, retries, model used per role).
3. **Add OTEL spans** around each agent execution and each provider request — feed to Tempo / Jaeger.
4. **Add a `--dry-trace` flag** that records every prompt + response into a `traces/<sid>/` folder for offline replay.
5. **Add `task_finished` exit codes** that reflect reviewer verdict: 0 if `passed`, 2 if `max_review_retries`, 1 on crash.
