# 10 — Dependencies

## 1. Runtime Stack

| Package | Used For | Risk |
|---------|----------|------|
| **`click` ≥ 8.x** | CLI command framework (`main.py`). | Low |
| **`rich`** | Terminal output (banners, panels, tables). | Low |
| **`pydantic` v2** | All state models (`core/state.py`, `engineering/project_state.py`). | Low — but a v3 upgrade would require migration of `BaseModel.model_dump_json()` etc. |
| **`pydantic-settings` v2** | `Settings` class reads `.env`. | Low |
| **`httpx`** | Async HTTP client for all providers. | Low |
| **`aiohttp`** | Listed but **not the primary client** in current code; only used in OpenRouter health/wrapping paths if at all. Consider removing. | Cleanup |
| **`aiosqlite`** | Default persistence backend (`memory/sqlite_store.py`). | Low |
| **`structlog`** | Structured logging (`utils/logger.py`). | Low — but key-masking is incomplete (KI-018). |
| **`pyyaml`** | `providers.yaml` + skill YAMLs (`config.py`, `skills/registry.py`). | **MEDIUM** — historically omitted from `requirements.txt`; verify locally. |
| **`tiktoken`** | Optional token counting in `core/token_tracker.py`. Falls back to `len(text)//4`. | Low |
| **`redis`** (async) | Optional Redis store (`memory/redis_store.py`). Activated only if `REDIS_URL` set. | Low |
| **`python-dotenv`** | Transitive via `pydantic-settings` to load `.env`. | Low |

### Standard library
- `asyncio`, `pathlib`, `hashlib`, `subprocess`, `ast`, `json`, `re`, `enum`, `dataclasses`, `datetime`, `typing`, `uuid`, `shutil`, `difflib`, `time`.

## 2. Why Each Critical Library Exists

| Library | Used By | Alternative |
|---------|---------|-------------|
| `click` | `main.py` CLI | Could swap for `typer` (typed Click wrapper) — no functional reason to change. |
| `rich` | `main.py` panels and tables | `prompt_toolkit` for richer interactivity if Grill Me is ever rebuilt. |
| `pydantic` v2 | every state model | Hard to replace without rewriting half the codebase. v3 upgrade is non-trivial. |
| `pydantic-settings` | `config.py` | Could use `attrs` + `python-dotenv` directly. Not worth the change. |
| `httpx` | provider HTTP | `aiohttp` (already imported in some legacy paths). Keep one or the other. |
| `aiosqlite` | `SQLiteStore` | `sqlalchemy[asyncio]` if you want migrations and richer queries. |
| `structlog` | structured logging | Python `logging` + custom formatter, but worse. |
| `pyyaml` | `providers.yaml` + skill YAMLs | `ruamel.yaml` for nested-aware fallback; current code has a brittle regex fallback for when PyYAML is missing entirely. |
| `tiktoken` | token counting | `transformers` would be heavy overkill. Acceptable to keep optional. |

## 3. Dangerous / Risky Dependency Patterns

### `pyyaml` missing from `requirements.txt` (historical)
- `setup.py` lists it; `requirements.txt` may not. Verify with `grep -i pyyaml requirements.txt`.
- If absent, `config.load_providers_yaml()` silently logs a warning and returns `{}` — routing overrides + fallback chain from `providers.yaml` are ignored.
- **Action**: ensure `pyyaml>=6.0` is in both files.

### Two virtualenvs in the tree
- `/.venv/` is Python 3.14 with all deps installed (the working one).
- `/venv/` is Python 3.14 with only `pip`/`python` (no deps). **Vestigial — delete or document.**
- Future sessions will be confused; clean it up.

### Real API keys in `.env`
- The `.env` at the repo root has live keys for Groq, Gemini, Mistral, Cohere, OpenRouter, MiniMax.
- **Action**: ensure `.env` is in `.gitignore` (verify); rotate any key that has been committed historically.

### Stale `.env_old`
- Suggests credential cycling. Either delete or document its purpose.

### `aiohttp` vs `httpx`
- Both are async HTTP libs. RelayCoder ships both. Pick one (prefer `httpx` since the provider layer is built on it) and remove the other to shrink the surface.

### `redis` is optional but always importable
- `relaycoder/memory/redis_store.py` imports `redis.asyncio` at module-level. If `REDIS_URL` is empty *and* `redis` is not installed, the import succeeds because `redis_store.py` isn't imported. Verify by deleting the package and running with SQLite only.

### `pydantic-settings` v2 schema drift
- `BaseSettings` API changed between v1 → v2. Any future bump must re-check `Field(default=…, alias=…)` semantics.

### `structlog` masking dependency
- Key masking is regex-only; library does not provide any built-in scrubbing. A future structlog change to its processor pipeline could silently disable masking. **Pin** `structlog` version.

## 4. Recommended Upgrades

| Upgrade | Reason | Effort |
|---------|--------|--------|
| Add `instructor` (Pydantic + OpenAI structured output) | Eliminates KI-002, KI-003, KI-004 in one stroke — Pydantic-validated tool calls per provider. | Medium — wrapping needs each provider's tool API |
| Add `tenacity` for HTTP retries | Replace home-grown exponential backoff with battle-tested decorators. | Small |
| Add `litellm` as an optional aggregator | Could replace 7 of 8 provider files with one library. Trade-off: opinionated about format. | Large |
| Add `sqlite-vec` (or `lancedb`) | Enables semantic retrieval over code (currently absent). | Medium |
| Add `Docker` SDK + a base sandbox image | Required for safe code execution (KI-019). | Medium-Large |
| Add `pytest-asyncio` | Already partially used in tests; explicit requirement. | Trivial |
| Add `prometheus-client` | Surface metrics from `08_DEBUGGING_GUIDE § Observability`. | Small |
| Replace regex key masking with `structlog`'s `ProcessorFormatter` + a dedicated `redact_secrets` processor | More robust than per-pattern regex; covers future provider key formats. | Small |

## 5. Pin / Bound Strategy (Recommended)

Current `requirements.txt` is permissive. Recommend pin or floor:

```
click>=8.1,<9
rich>=13,<14
pydantic>=2.5,<3
pydantic-settings>=2.1,<3
httpx>=0.27,<1
aiosqlite>=0.20
structlog>=24
pyyaml>=6
tiktoken>=0.7
# optional:
redis>=5
```

Bound the major versions to avoid the v3 surprises (pydantic, click), but allow minor updates for security patches.

## 6. Build / Distribution

- `setup.py` declares `entry_points = {"console_scripts": ["relaycoder=relaycoder.main:main"]}`.
- `pip install -e .` from the repo root installs the CLI in the active venv.
- No PyPI release. No version metadata beyond the `--version 0.2.0` literal in `main.py:cli` decorator.
- No wheel-building configuration. If you need to distribute, switch to `pyproject.toml` + `hatchling`.

## 7. Python Version Compatibility

| Version | Status |
|---------|--------|
| **3.11** | Supported (tested). `from __future__ import annotations` used throughout for forward-compat. |
| **3.12** | Should work; not explicitly tested. |
| **3.14** | The shipped `.venv` is 3.14. Compiled wheels (pydantic_core, aiosqlite) were built for 3.14 — incompatible with 3.11 system Python (you must re-install). |
| < 3.11 | Not supported — relies on `|` union types in Pydantic v2 models. |

## 8. Optional Dependencies Worth Knowing

| Package | Triggered by | Function |
|---------|--------------|----------|
| `tiktoken` | always tried; falls back if missing | accurate token counting |
| `redis` | `REDIS_URL` env var set | swap SQLite store for Redis |
| `pyyaml` | YAML config / skill loading; falls back to JSON or brittle regex | configuration parsing |
| Anthropic SDK | not used — `AnthropicProvider` calls REST directly | — |
| OpenAI SDK | not used — `OpenAICompatProvider` calls REST directly | — |

## 9. Removing Orphan Dependencies

Look for these and consider removing if unused after cleanup:

- `aiohttp` — only OpenRouter legacy paths might touch it; verify with `grep -rn "import aiohttp" relaycoder/`.
- `crypto`/`cryptography` (if listed) — `utils/crypto.py` exposes encryption helpers but they're not used at runtime; keys are read plaintext from `.env`.

## 10. Recommended `requirements.txt` (post-cleanup)

```
click>=8.1,<9
rich>=13,<14
pydantic>=2.5,<3
pydantic-settings>=2.1,<3
httpx>=0.27,<1
aiosqlite>=0.20
structlog>=24
pyyaml>=6
tiktoken>=0.7
```

Optional extras:
```
redis>=5         # only if REDIS_URL configured
instructor>=1    # if migrating to structured-output mode (recommended)
tenacity>=8     # if migrating retries
```
