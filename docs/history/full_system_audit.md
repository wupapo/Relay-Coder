# RelayCoder System Audit Report

This document presents a deep architectural inspection, orchestration analysis, and security audit of the **RelayCoder** multi-agent autonomous engineering platform.

---

## Executive Summary & System Scores

RelayCoder has been migrated from a single-aggregator model (OpenRouter) to a multi-provider setup (Groq, Gemini, Mistral, Cohere). However, the migration has left the codebase in a fractured, unstable state. The system suffers from critical runtime bugs, silent failures, severe performance bottlenecks (such as recursive codebase hashing of library files), async-blocking TTY interactions, and deep security flaws that block it from being production-ready.

Based on our inspection, we have graded the current codebase across five dimensions on a 0-100 scale:

### 1. Architecture Score: 52/100
*   **Strengths:** Decoupled agent roles (Planner, Coder, Debugger, Reviewer) and a decoupled Pydantic-based state object (`TaskState`).
*   **Weaknesses:** High architectural fragmentation. Multiple components (such as `TaskQueue`, `ProjectMapper`, and `OpenRouterClient`) are initialized or imported but never actually integrated into the execution pipeline. The "unified provider abstraction" is leaky; every direct provider inherits from `OpenAICompatProvider` but overrides base behavior in non-standard ways.

### 2. Stability Score: 40/100
*   **Strengths:** Simple error-tracking arrays in `TaskState` and retry logic at the HTTP request layer.
*   **Weaknesses:** The system is vulnerable to unexpected termination. The CLI `config` command immediately crashes due to a `NameError`. Cooldown states for rate-limited providers trigger infinite retry loops. Silent database descriptor leaks will crash long-running executions.

### 3. Scalability Score: 30/100
*   **Strengths:** Database-agnostic interfaces supporting SQLite or Redis.
*   **Weaknesses:** Severe context-scaling issues. The workspace tracker naively walks and hashes the entire workspace (including `.venv`, `venv`, and `node_modules` folders) at every step of the orchestration loop. In larger projects, this causes CPU thrashing and memory bloat. The Coder's file-context selection algorithm fills the prompt budget with arbitrary, irrelevant files, leading to truncated code files.

### 4. Production Readiness Score: 25/100
*   **Strengths:** Structured logging via `structlog` and basic command sanitization.
*   **Weaknesses:** Totally unsafe. The codebase lacks shell or execution sandboxing, exposing the host machine to arbitrary command execution or destructive scripts. Sensitive API keys for Gemini, Groq, Mistral, and Cohere are not redacted in log outputs, presenting major leakage risks.

### 5. Maintainability Score: 48/100
*   **Strengths:** Modular folder structure dividing agents, providers, memory, and skills.
*   **Weaknesses:** Bloated codebase containing duplicate classes (`openrouter_client.py` in `core` vs `openrouter.py` in `providers`). Lack of dependency consistency (e.g. `pyyaml` is omitted from `requirements.txt` but imported by core modules).

---

## Detailed Audit Findings

---

### Issue 1: CLI Configuration Command NameError Crash (CRITICAL FAILURE)
*   **Severity:** Critical (Crash on startup)
*   **Exact Location:** [relaycoder/main.py:352](file:///Users/samandar/Downloads/agentic_system/relaycoder/main.py#L352) (inside `config()` function)
*   **Root Cause:** The `config` command attempts to print the workspace directory by calling `relay.get_workspace_dir(session_id)`. However, neither the `relay` manager instance nor the `session_id` string variable is defined or instantiated anywhere inside the `config` CLI command context.
*   **Runtime Consequences:** Executing `relaycoder config` immediately crashes with `NameError: name 'relay' is not defined` and aborts execution, preventing users from inspecting their current settings.
*   **Reproduction Conditions:** Run `relaycoder config` from the command line in the project workspace.
*   **Best-Practice Solution:** Read properties directly from the Pydantic `Settings` class instead of referencing an uninstantiated manager.
*   **Code-Level Fix:**
```diff
-        f"  Workspace: {relay.get_workspace_dir(session_id)}\n"
+        f"  Workspace: {settings.workspace_dir}\n"
```

---

### Issue 2: Incompatible Cohere V2 Endpoint Configuration (PROVIDER INTEGRATION ISSUE)
*   **Severity:** High (Provider Failure)
*   **Exact Location:** [relaycoder/providers/cohere.py:65](file:///Users/samandar/Downloads/agentic_system/relaycoder/providers/cohere.py#L65) and [relaycoder/providers/openai_compat.py:120](file:///Users/samandar/Downloads/agentic_system/relaycoder/providers/openai_compat.py#L120)
*   **Root Cause:** `CohereProvider` inherits from `OpenAICompatProvider` and configures `base_url = "https://api.cohere.com/v2"`. The base `OpenAICompatProvider` constructs request URLs by appending `/chat/completions`, leading to `https://api.cohere.com/v2/chat/completions`. However, Cohere's V2 API does not expose `/chat/completions`; its actual chat endpoint is `/v2/chat`.
*   **Runtime Consequences:** Any attempt to use Cohere for task state summarization or context compression fails immediately with an `HTTP 404 Not Found` response. The system is forced to fall back immediately or abort execution entirely.
*   **Reproduction Conditions:** Enable the Cohere provider via `.env` and trigger a summary or compression task.
*   **Best-Practice Solution:** Override the API path inside `CohereProvider` or implement a custom endpoint path resolver inside the base `OpenAICompatProvider`.
*   **Code-Level Fix:**
Modify the HTTP request construction inside `OpenAICompatProvider`:
```python
    # In relaycoder/providers/openai_compat.py
    async def complete(self, ...):
        # Allow subclasses to specify a custom chat completions path
        completions_path = getattr(self, "completions_path", "/chat/completions")
        # Then post to that endpoint
        response = await client.post(completions_path, ...)
```
And inside `relaycoder/providers/cohere.py`:
```python
class CohereProvider(OpenAICompatProvider):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.completions_path = "/chat"
```

---

### Issue 3: Ineffective File Selection and Context Poisoning (CONTEXT MANAGEMENT)
*   **Severity:** High (LLM Hallucinations / Truncation)
*   **Exact Location:** [relaycoder/agents/coder.py:241-264](file:///Users/samandar/Downloads/agentic_system/relaycoder/agents/coder.py#L241-L264) (`_select_relevant_files`)
*   **Root Cause:** To supply file contents to the Coder Agent, the selection loop checks `if basename in step_lower or len(relevant) < 3`. This means if fewer than three files have been loaded, it will pull the first three files from the workspace hash dictionary *regardless of their relevance*. Since dict iteration is unordered, this arbitrary selection fills up the strict 8,000-character token limit budget (`max_total = 8000`), blocking the target files from being loaded at all.
*   **Runtime Consequences:** The Coder Agent receives irrelevant files (e.g. log files or utility modules) in its context, while the actual file to edit is skipped because the token budget is exhausted. The agent then writes incorrect code blocks or fails to locate the target files.
*   **Reproduction Conditions:** Run the system on a repository containing more than 3 files and request an edit in a file that happens to sit at the end of the workspace dictionary keys.
*   **Best-Practice Solution:** Implement a relevance-based ranking system (e.g., using import/export maps or keyword occurrences) and remove the arbitrary "first 3 files" fallback logic.
*   **Code-Level Fix:**
```python
    def _select_relevant_files(self, state: TaskState, step_desc: str) -> list[tuple[str, str]]:
        relevant = []
        step_lower = step_desc.lower()
        total_chars = 0
        max_total = 8000

        # Prioritize files whose names or folders are explicitly mentioned in the description
        candidates = []
        for rel_path in state.current_files.keys():
            basename = rel_path.split("/")[-1].split(".")[0].lower()
            if basename in step_lower or any(p in step_lower for p in rel_path.lower().split("/")):
                candidates.append((0, rel_path)) # high priority
            else:
                candidates.append((1, rel_path)) # lower priority

        candidates.sort(key=lambda x: x[0])

        for _, rel_path in candidates:
            if total_chars >= max_total:
                break
            try:
                content = self.file_manager.read_file(rel_path)
                # Only load if it matches description OR is highly relevant
                is_explicit = (rel_path in step_lower or rel_path.split("/")[-1].split(".")[0].lower() in step_lower)
                if is_explicit or len(relevant) < 1:  # Only fall back to 1 baseline file if nothing matches
                    if len(content) < 4000 and total_chars + len(content) < max_total:
                        relevant.append((rel_path, content))
                        total_chars += len(content)
            except Exception:
                pass
        return relevant
```

---

### Issue 4: Naive Full-Workspace Hashing of Library Dependencies (PERFORMANCE BOTTLENECK)
*   **Severity:** High (Slow execution / CPU thrashing)
*   **Exact Location:** [relaycoder/engineering/workspace_tracker.py:95-120](file:///Users/samandar/Downloads/agentic_system/relaycoder/engineering/workspace_tracker.py#L95-L120) (`snapshot_hashes`)
*   **Root Cause:** The `snapshot_hashes` method uses `workspace_dir.rglob("*")` to recursively gather all files in the workspace and compute content hashes. The only folder it ignores is `.snapshots`. It fails to exclude massive, auto-generated directories such as virtual environments (`venv`, `.venv`), package caches (`node_modules`), or version control (`.git`).
*   **Runtime Consequences:** If a user initializes a virtual environment inside the workspace, the system reads and hashes tens of thousands of external dependency files on *every step* of the agent loop. This leads to high CPU thrashing, major I/O bottlenecks, memory bloat, and eventually out-of-memory or file-descriptor crashes.
*   **Reproduction Conditions:** Create a Python `.venv` directory with installed dependencies inside `./workspace` and execute any command.
*   **Best-Practice Solution:** Filter paths using an ignore list (re-using the logic from `ProjectMapper._should_ignore`) before checking files or executing read operations.
*   **Code-Level Fix:**
```python
    def snapshot_hashes(self, workspace_dir: Path) -> dict[str, str]:
        hashes = {}
        if not workspace_dir.exists():
            return hashes

        ignore_dirs = {
            "__pycache__", ".git", ".snapshots", "node_modules",
            ".venv", "venv", ".env", ".mypy_cache", ".pytest_cache",
            ".tox", "dist", "build",
        }

        for p in workspace_dir.rglob("*"):
            # Check if any parent folder is in the ignore list
            if any(part in ignore_dirs or part.endswith(".egg-info") for part in p.parts):
                continue
            if p.is_file() and not p.name.endswith(".tmp"):
                rel = str(p.relative_to(workspace_dir))
                try:
                    content = p.read_text(encoding="utf-8")
                    hashes[rel] = _sha256(content)
                except (UnicodeDecodeError, PermissionError):
                    pass
        return hashes
```

---

### Issue 5: Blocking Console I/O within the Async Event Loop (CRITICAL FAILURE / SILENT EXIT)
*   **Severity:** High (Orchestrator Hang)
*   **Exact Location:** [relaycoder/core/relay_manager.py:588](file:///Users/samandar/Downloads/agentic_system/relaycoder/core/relay_manager.py#L588) (inside `_run_planning` function)
*   **Root Cause:** When eliciting answers for the "Grill Me" interactive task phase, the system calls the synchronous `input()` function directly. Because this is executed inside the async `_run_planning` method, it completely blocks the single-threaded asyncio event loop.
*   **Runtime Consequences:** The entire program blocks until a user types an answer. If RelayCoder is running inside a background daemon, web API handler, or automated CI runner, the system freezes permanently or exits silently on EOFError. Furthermore, any concurrent async operations (such as logger updates or background timeouts) are frozen.
*   **Reproduction Conditions:** Run a task that triggers clarifying questions ("Grill Me") and observe that the event loop blocks entirely.
*   **Best-Practice Solution:** Run synchronous terminal interactions in an asynchronous thread executor using `asyncio.to_thread`.
*   **Code-Level Fix:**
```python
    # In relaycoder/core/relay_manager.py
    answer = await asyncio.to_thread(input, "  ➜  Your answer (Enter to skip): ")
    answer = answer.strip()
```

---

### Issue 6: Cooldown Provider Retry Loop (CRITICAL FAILURE / RETRY STORM)
*   **Severity:** High (Timeout / API Thrashing)
*   **Exact Location:** [relaycoder/providers/provider_manager.py:181-207](file:///Users/samandar/Downloads/agentic_system/relaycoder/providers/provider_manager.py#L181-L187) (`_get_providers_for_request`)
*   **Root Cause:** When selecting providers for a model request, the manager checks `if provider.is_available:`. If a provider is in `COOLDOWN` (meaning it failed repeatedly), `is_available` returns `False`. The check then falls through to the `elif provider.health.status == ProviderStatus.COOLDOWN:` block. Inside this block, the code calls `if provider.health.is_available:` (which will evaluate to `False`), and appends the provider to the `fallback` candidate list anyway!
*   **Runtime Consequences:** Providers currently cooling down after rate limits or API outages are still added to the fallback chain. The system immediately makes calls to these failed providers, resulting in retry storms, increased task timeouts, and further API rate-limiting.
*   **Reproduction Conditions:** Force a provider to fail repeatedly (causing it to enter cooldown), then trigger subsequent model completion requests.
*   **Best-Practice Solution:** Do not append providers that are in an active cooldown state to any execution chain.
*   **Code-Level Fix:**
```diff
                 elif provider.health.status == ProviderStatus.COOLDOWN:
                     # Check if cooldown has expired
                     if provider.health.is_available:
                         candidates.append(provider)
-                    else:
-                        fallback.append(provider)
```

---

### Issue 7: Unrestricted Host Execution of Arbitrary Code (SECURITY RISK)
*   **Severity:** Critical (Arbitrary Code Execution)
*   **Exact Location:** [relaycoder/workspace/executor.py:63-147](file:///Users/samandar/Downloads/agentic_system/relaycoder/workspace/executor.py#L63-L147) (`execute_python`)
*   **Root Cause:** When executing Python scripts generated by LLMs, the system runs them directly on the host OS via `sys.executable, "-c", code`. The `check_dangerous_command` sanitizer only screens against basic shell patterns (such as `rm -rf /` or `curl | bash`). It does not catch Python-native filesystem deletions, network exploits, or library-level script executions.
*   **Runtime Consequences:** A compromised or hallucinating model can execute destructive Python payloads (e.g. `shutil.rmtree('/')`, socket communication, or variable exfiltration) directly on the host machine.
*   **Reproduction Conditions:** Request the Coder agent to execute a task that deletes files on the host filesystem outside the workspace.
*   **Best-Practice Solution:** Execute all scripts within a sandboxed environment (such as a Docker container, gVisor, or restricted VM) rather than directly on the developer's local host machine.
*   **Code-Level Fix:**
Disable host code execution by default, requiring explicit docker isolation configurations in `.env`. Prohibit execution of local python scripts directly on the host filesystem when `allow_code_execution` is true.

---

### Issue 8: Missing Log Redaction for Gemini, Groq, Mistral, and Cohere Keys (SECURITY RISK)
*   **Severity:** High (Credential Leakage)
*   **Exact Location:** [relaycoder/utils/logger.py:18-31](file:///Users/samandar/Downloads/agentic_system/relaycoder/utils/logger.py#L18-L31) (`_mask_sensitive`)
*   **Root Cause:** The structured logger uses regular expressions to redact API keys. However, the regex patterns only match strings starting with `sk-or-v1-`, `sk-ant-`, `sk-proj-`, and `sk-`. It does not match Google AI Studio keys (`AIzaSy...`), Groq keys (`gsk_...`), Mistral keys (`x3...`), or Cohere keys.
*   **Runtime Consequences:** If payload dumps or environment contexts are written to standard logs, Google, Groq, Mistral, and Cohere credentials are printed in plaintext. If these logs are uploaded to external aggregators, credentials can easily leak.
*   **Reproduction Conditions:** Run the system in verbose logging mode while printing provider initialization payloads.
*   **Best-Practice Solution:** Add comprehensive regex masks for all supported API provider key formats.
*   **Code-Level Fix:**
```python
# Add Groq, Gemini, and general API key patterns
_GROQ_KEY_PATTERN = re.compile(r"(gsk_[a-zA-Z0-9]{40,})")
_GEMINI_KEY_PATTERN = re.compile(r"(AIzaSy[a-zA-Z0-9_-]{35})")

def _mask_sensitive(value: str) -> str:
    result = _API_KEY_PATTERN.sub(lambda m: m.group()[:12] + "****", value)
    result = _ANTHROPIC_KEY_PATTERN.sub(lambda m: m.group()[:10] + "****", result)
    result = _OPENAI_KEY_PATTERN.sub(lambda m: m.group()[:10] + "****", result)
    result = _GROQ_KEY_PATTERN.sub(lambda m: m.group()[:8] + "****", result)
    result = _GEMINI_KEY_PATTERN.sub(lambda m: m.group()[:10] + "****", result)
    result = _GENERIC_KEY_PATTERN.sub(lambda m: m.group()[:8] + "****", result)
    return result
```

---

### Issue 9: SQLite Database Connection Leak (ENGINEERING QUALITY)
*   **Severity:** Medium (Resource Exhaustion)
*   **Exact Location:** [relaycoder/core/relay_manager.py:528-533](file:///Users/samandar/Downloads/agentic_system/relaycoder/core/relay_manager.py#L528-L533) (inside `_run_loop` finally block)
*   **Root Cause:** The `_run_loop` method includes a `finally` block to clean up resources, which closes the provider manager connections (`await self.provider_manager.close_all()`). However, it never calls `await self.store.close()` to shut down the SQLite database connection managed by `SQLiteStore`.
*   **Runtime Consequences:** In a multi-user environment or long-running daemon where sessions are repeatedly run or resumed, the system continuously leaks database connections and file descriptors. The system will eventually crash with an OS-level "Too many open files" error.
*   **Reproduction Conditions:** Run a script that opens and runs dozens of tasks in sequence within the same process.
*   **Best-Practice Solution:** Call `await self.store.close()` inside the orchestrator's shutdown lifecycle block.
*   **Code-Level Fix:**
```diff
         finally:
             # Final save
             self._sync_files_to_state(state)
             await self.store.save_state(state)
             self.engineering_memory.save(session_id=state.session_id)
             await self.provider_manager.close_all()
+            if hasattr(self.store, "close"):
+                await self.store.close()
```

---

### Issue 10: Inconsistent Checkpoint Index Deletion (STABILITY RISK)
*   **Severity:** Medium (Rollback Data Loss)
*   **Exact Location:** [relaycoder/workspace/file_manager.py:206-226](file:///Users/samandar/Downloads/agentic_system/relaycoder/workspace/file_manager.py#L206-L226) (`restore_from_snapshot`) and [relaycoder/workspace/checkpoint.py:36](file:///Users/samandar/Downloads/agentic_system/relaycoder/workspace/checkpoint.py#L36)
*   **Root Cause:** The checkpoint index file `.checkpoint_index.json` is stored inside the active workspace directory. When restoring from a snapshot, `restore_from_snapshot` deletes all files in the workspace (excluding `.snapshots`). Because the checkpoint index file sits in the workspace root, it is unlinked during restore.
*   **Runtime Consequences:** Restoring a checkpoint wipes the index file. The system loses track of all other checkpoints, making it impossible to perform subsequent rollbacks or list existing sessions correctly.
*   **Reproduction Conditions:** Run a task, create multiple checkpoints, then perform a rollback to the first checkpoint.
*   **Best-Practice Solution:** Move `.checkpoint_index.json` out of the active user workspace and store it in the database or the persistent session directory.
*   **Code-Level Fix:**
```diff
    # In relaycoder/workspace/checkpoint.py
    def __init__(self, file_manager: FileManager, data_dir: Path):
        self.fm = file_manager
-       self._index_path = file_manager.workspace_dir / _CHECKPOINT_INDEX_FILE
+       self._index_path = data_dir / _CHECKPOINT_INDEX_FILE
```

---

### Issue 11: Missing PyYAML Package in requirements.txt (ENGINEERING QUALITY)
*   **Severity:** Medium (Silent Config Ignored)
*   **Exact Location:** [requirements.txt](file:///Users/samandar/Downloads/agentic_system/requirements.txt) vs [relaycoder/config.py:207](file:///Users/samandar/Downloads/agentic_system/relaycoder/config.py#L207)
*   **Root Cause:** `config.py` attempts to load `providers.yaml` using PyYAML. However, `pyyaml` is omitted from `requirements.txt` (though listed under `setup.py`), causing the import to fail silently for standard pip users.
*   **Runtime Consequences:** The system falls back to default settings without custom routing, role overrides, or priority hierarchies, rendering `providers.yaml` useless for standard installations.
*   **Reproduction Conditions:** Install RelayCoder using `pip install -r requirements.txt` and try loading custom configuration settings.
*   **Best-Practice Solution:** Maintain consistency between `requirements.txt` and `setup.py` by listing `pyyaml` in both.
*   **Code-Level Fix:**
Add `pyyaml>=6.0` to [requirements.txt](file:///Users/samandar/Downloads/agentic_system/requirements.txt).

---
