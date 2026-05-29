<div align="center">

# 🚦 RelayCoder

**A free-tier-first multi-provider LLM router + autonomous coding system.**

*11 LLM providers behind one OpenAI-compatible endpoint, with smart health-aware fallback.*
*Run it standalone, or plug it into [opencode.ai](https://opencode.ai) / [aider](https://aider.chat) / any OpenAI client.*

[![Python](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](#-license)
[![Providers](https://img.shields.io/badge/providers-11-orange.svg)](#-providers)
[![Tests](https://img.shields.io/badge/tests-25%2F25%20passing-brightgreen.svg)](#-tests)
[![Status](https://img.shields.io/badge/status-active-success.svg)](#)

[**⚡ Quick Start**](#-quick-start) ·
[**🏗️ Architecture**](#-architecture) ·
[**🎯 Modes**](#-two-ways-to-use-it) ·
[**📋 CLI**](#-cli-reference) ·
[**🧪 Examples**](#-sample-usage) ·
[**📚 Docs**](#-documentation)

</div>

---

## ✨ What is this?

RelayCoder lets you stop caring about which LLM provider is up. You give it a coding task; it routes through whichever of 11 providers is healthy right now, with automatic failover when one hits a rate limit or runs out of free credits.

You can use it **two ways**:

| Mode | What you get | Best for |
|------|--------------|----------|
| **🔀 Hybrid** | RelayCoder runs as an HTTP proxy. [opencode.ai](https://opencode.ai) (or aider/continue/curl) talks to it as if it were OpenAI. opencode handles the agent loop + tool calls; RelayCoder handles routing + fallback. | Real coding work today. **Recommended.** |
| **🤖 Standalone** | `relaycoder run "<task>"` runs the built-in Planner → Coder → Debugger → Reviewer multi-agent relay against the same provider chain. | Multi-agent orchestration research. |

### 🌟 What makes it cool

- **11 providers, one endpoint.** Groq, Gemini, Cohere, SambaNova, Cerebras, GitHub Models, Hugging Face, Mistral, OpenRouter, MiniMax, and local Ollama — all behind `http://localhost:8000/v1`.
- **Smart fallback.** When Groq hits a 30-minute cooldown, your request silently routes to Cerebras. When that's degraded, falls to SambaNova. When all cloud is down, falls to local Ollama. No code changes, no client-side retry logic.
- **Free-tier first.** Every provider is configured around free quotas; max_tokens auto-clamping prevents request rejections; per-provider model lists match what's actually available on the free tier (verified by live API probes).
- **Drop-in OpenAI compatibility.** The proxy speaks fluent `/v1/chat/completions` + streaming SSE. Works with opencode.ai, aider, continue, custom Python scripts, anything.
- **Per-session checkpoints + rollback.** Every 3 steps, full workspace snapshot. `relaycoder rollback <session>` restores it.
- **Compressed AI knowledge base.** [`project_summary/`](project_summary/) is a 15-file 252KB knowledge base that lets future AI sessions understand the codebase without re-reading 10k LOC. Boot prompt included.
- **Deep audit & roadmap.** [`RELAYCODER_AUDIT_AND_REDESIGN.md`](RELAYCODER_AUDIT_AND_REDESIGN.md) catalogues every known issue (34) with line citations and a 4-tier fix plan.

---

## 🏗️ Architecture

### The whole system at a glance

```mermaid
flowchart TB
    subgraph CLIENTS["🖥️  Client Layer"]
        OC[opencode.ai TUI]
        RC[relaycoder CLI<br/>run / resume / status]
        EXT[aider · continue · curl · custom]
    end

    subgraph PROXY["🚦 RelayCoder Proxy  &nbsp;<br/><sub>FastAPI · OpenAI-compatible · localhost:8000</sub>"]
        EP1[/v1/chat/completions/]
        EP2[/v1/models/]
        EP3[/health/]
        EP4[/providers/]
    end

    subgraph CORE["🧠 RelayManager Core"]
        RM[RelayManager<br/>_run_loop]
        SUB1[Planner · Coder · Debugger · Reviewer]
        SUB2[ContextAssembler<br/>SkillLoader · EngineeringMemory]
    end

    subgraph ROUTING["⚙️  ProviderManager + ModelRouter"]
        PM[Health tracking<br/>Priority ordering<br/>Cooldown timers<br/>Auto-fallback]
    end

    subgraph PROVIDERS["🔌 11 LLM Providers"]
        direction LR
        P1["🟢 Groq<br/>p=1"]
        P2["🔵 Gemini<br/>p=2"]
        P3["🟣 Mistral<br/>p=3"]
        P4["🟠 Cohere<br/>p=4"]
        P5["🟢 Cerebras<br/>p=7"]
        P6["🔵 SambaNova<br/>p=8"]
        P7["🟣 GitHub<br/>Models p=9"]
        P8["🟠 HuggingFace<br/>p=10"]
        P9["🏠 Ollama<br/>local p=20"]
        P10["🌐 OpenRouter<br/>p=90"]
        P11["⚪ MiniMax<br/>p=95"]
    end

    subgraph STORE["💾 Persistence"]
        SQ[SQLite<br/>sessions · task_states · handoffs]
        EM[Engineering Memory<br/>per-session JSON]
        WS[Workspace<br/>session_id/ + .snapshots/]
    end

    OC -->|OpenAI HTTP| EP1
    EXT -->|OpenAI HTTP| EP1
    RC --> RM
    EP1 --> PM
    EP2 --> PM
    RM --> SUB1
    SUB1 --> SUB2
    SUB1 --> PM
    PM --> P1 & P2 & P3 & P4 & P5 & P6 & P7 & P8 & P9 & P10 & P11
    RM --> SQ
    RM --> EM
    RM --> WS

    style PROXY fill:#1e293b,stroke:#3b82f6,stroke-width:2px,color:#fff
    style CORE fill:#1e1b4b,stroke:#8b5cf6,stroke-width:2px,color:#fff
    style ROUTING fill:#422006,stroke:#f59e0b,stroke-width:2px,color:#fff
    style PROVIDERS fill:#052e16,stroke:#22c55e,stroke-width:2px,color:#fff
    style STORE fill:#450a0a,stroke:#ef4444,stroke-width:2px,color:#fff
```

### Request lifecycle (hybrid mode)

```mermaid
sequenceDiagram
    autonumber
    participant U as 👤 User
    participant OC as opencode.ai
    participant P as RelayCoder Proxy
    participant PM as ProviderManager
    participant G as Groq (primary)
    participant C as Cerebras (fallback)
    participant S as SambaNova (fallback²)

    U->>OC: "build a flask calculator"
    OC->>OC: Plan with build agent
    OC->>P: POST /v1/chat/completions<br/>{model: "Meta-Llama-3.3-70B-Instruct",<br/>stream: true, max_tokens: 32000}
    P->>P: Clamp max_tokens 32000 → 4096
    P->>PM: complete(messages, model)
    PM->>G: try Groq (priority 1)
    G-->>PM: ❌ HTTP 429 cooldown 1800s
    PM->>PM: Mark Groq COOLDOWN
    PM->>C: try Cerebras (priority 7)
    C-->>PM: ❌ HTTP 404 model not supported
    PM->>S: try SambaNova (priority 8)
    S-->>PM: ✅ 200 OK + content + usage
    PM-->>P: CompletionResult(success=true)
    P-->>OC: SSE stream:<br/>data: {delta: "..."}<br/>data: [DONE]
    OC->>OC: Parse tool calls<br/>(write_file, edit, bash)
    OC->>U: ✨ flask app created
```

### Standalone mode loop

```mermaid
flowchart LR
    Start([relaycoder run]) --> Plan
    Plan[🧠 Planner<br/>Gemini 2.5 Pro<br/>+ Grill Me Q&A] --> Decide{decide<br/>next}
    Decide -->|pending tasks| Code[👨‍💻 Coder<br/>Mistral / SambaNova]
    Decide -->|errors found| Debug[🐞 Debugger<br/>Groq Llama 70B]
    Decide -->|files ready| Review[🔍 Reviewer<br/>Cohere Command-R]
    Code --> Files[📝 File ops via<br/>SEARCH/REPLACE patches]
    Debug --> Files
    Files --> CP{every 3<br/>steps}
    CP -->|yes| Snap[📸 Workspace snapshot<br/>+ TaskState save]
    CP -->|no| Decide
    Snap --> Decide
    Review -->|passed| Done([✅ COMPLETED])
    Review -->|failed| Decide

    style Plan fill:#1e293b,color:#fff
    style Code fill:#052e16,color:#fff
    style Debug fill:#422006,color:#fff
    style Review fill:#1e1b4b,color:#fff
    style Done fill:#14532d,color:#fff
```

> 🔍 **Deeper diagrams**: See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for layered architecture, full call graph, persistence schema, and provider abstraction internals.

---

## ⚡ Quick Start

### Prerequisites
- Python **3.11+** (the bundled `.venv` is 3.14)
- macOS or Linux (Windows works too; commands below use bash)
- One or more LLM provider API keys ([free signup guide](free_providers_guide/SIGNUP_GUIDE.md))
- Optional: [opencode.ai](https://opencode.ai) for hybrid mode

### 1. Clone & install
```bash
git clone <your-repo-url>.git
cd agentic_system
pip install -e .
pip install fastapi uvicorn   # for hybrid mode
```

### 2. Add API keys to `.env`
```bash
# Edit .env with at least one provider key.
# Sign up for free at:
#   https://console.groq.com           → GROQ_API_KEY
#   https://aistudio.google.com        → GEMINI_API_KEY
#   https://cloud.cerebras.ai          → CEREBRAS_API_KEY
#   https://cloud.sambanova.ai         → SAMBANOVA_API_KEY
#   https://github.com/settings/tokens → GITHUB_TOKEN
#   ... see free_providers_guide/SIGNUP_GUIDE.md for all 11
```

### 3. Verify your keys work
```bash
PYTHONPATH=. python3 free_providers_guide/smoke_test.py 2>/dev/null
```
You'll see `✅ ok` or `❌ <error>` per provider.

### 4. Pick your mode

**Hybrid mode (recommended):**
```bash
brew install sst/tap/opencode       # one-time install
./opencode_hybrid/start_hybrid.sh   # launches proxy + opencode TUI
```

**Standalone mode:**
```bash
relaycoder run "Build a Flask REST API for a todo list" --session demo01
```

That's it. 🚀

---

## 🎯 Two ways to use it

### 🔀 Hybrid mode (opencode.ai + RelayCoder)

The proxy turns RelayCoder's 11-provider chain into a single OpenAI endpoint. opencode.ai (or any OpenAI-compatible client) talks to that endpoint and never has to think about provider failures.

```mermaid
flowchart LR
    A[opencode.ai TUI<br/>build · plan · review agents] -->|HTTP| B[RelayCoder Proxy<br/>localhost:8000/v1]
    B --> C{ProviderManager}
    C -->|primary| D[Groq]
    C -->|fallback 1| E[Cerebras]
    C -->|fallback 2| F[SambaNova]
    C -->|fallback 3| G[GitHub Models]
    C -.->|...| H[7 more]

    style A fill:#1e293b,color:#fff
    style B fill:#0c4a6e,color:#fff
    style C fill:#422006,color:#fff
```

opencode agent assignments (in [`opencode_hybrid/opencode.json`](opencode_hybrid/opencode.json)):

| opencode agent | Routed model | Underlying provider |
|----------------|--------------|---------------------|
| `build` (writes code) | `Meta-Llama-3.3-70B-Instruct` | SambaNova (131k context) |
| `plan` (read-only) | `gemini-2.5-pro` | Gemini (1M context) |
| `review` (read-only) | `command-r-08-2024` | Cohere (structured output) |
| default chat | `Meta-Llama-3.3-70B-Instruct` | SambaNova |
| small/cheap | `llama-3.1-8b-instant` | Groq |

Full walkthrough: [`opencode_hybrid/README.md`](opencode_hybrid/README.md)

### 🤖 Standalone mode (built-in multi-agent relay)

The original `relaycoder run` workflow runs a Planner → Coder → Debugger → Reviewer loop with handoffs, checkpoints, and engineering memory across sessions.

```mermaid
flowchart TB
    A[relaycoder run] --> B[RelayManager._run_loop]
    B --> C[Planner]
    C --> D{Grill Me<br/>clarifying<br/>questions?}
    D -->|yes| E[Wait for user<br/>asyncio.to_thread input]
    D -->|no| F
    E --> F[Plan steps + pending_tasks]
    F --> G[Decision engine]
    G --> H[Coder writes code]
    G --> I[Debugger fixes errors]
    G --> J[Reviewer scores]
    H --> K[FileManager<br/>atomic write + patch]
    I --> K
    J --> L{passed?}
    L -->|yes| M[✅ COMPLETED]
    L -->|no max 2 retries| G

    style B fill:#1e293b,color:#fff
    style M fill:#14532d,color:#fff
```

⚠️ Standalone mode has documented orchestration bugs ([`project_summary/07_KNOWN_ISSUES.md`](project_summary/07_KNOWN_ISSUES.md) KI-001 through KI-005). For production-quality results, prefer hybrid mode — opencode.ai's agent loop sidesteps those bugs entirely.

---

## 🔌 Providers

11 providers across 5 priority tiers. Add a key in `.env` → provider is auto-registered on next start.

| Provider | Priority | Best for | Free tier | Signup |
|----------|---------:|----------|-----------|--------|
| 🟢 **Groq** | 1 | Triage / debugger | 30 RPM, 6K TPM | [console.groq.com](https://console.groq.com/) |
| 🔵 **Gemini** | 2 | Planner (1M context) | ~10 RPM | [aistudio.google.com](https://aistudio.google.com/) |
| 🟣 **Mistral** | 3 | Coder (Codestral) | ~1 RPS | [console.mistral.ai](https://console.mistral.ai/) |
| 🟠 **Cohere** | 4 | Reviewer (structured) | ~1000 calls/mo | [dashboard.cohere.com](https://dashboard.cohere.com/) |
| ⭐ **Anthropic** | 5 | Premium fallback | $5 trial | [console.anthropic.com](https://console.anthropic.com/) |
| ⭐ **OpenAI** | 6 | Premium fallback | varies | [platform.openai.com](https://platform.openai.com/) |
| 🟢 **Cerebras** | 7 | Fastest inference (2k+ tok/s) | 30 RPM, ~1M tokens/day | [cloud.cerebras.ai](https://cloud.cerebras.ai/) |
| 🔵 **SambaNova** | 8 | DeepSeek-V3.2, Llama-4-Maverick | ~10 RPM | [cloud.sambanova.ai](https://cloud.sambanova.ai/) |
| 🟣 **GitHub Models** | 9 | GPT-4o, Llama-405B via your PAT | per GH Copilot tier | [github.com/marketplace/models](https://github.com/marketplace/models) |
| 🟠 **Hugging Face** | 10 | Community fine-tunes | monthly cap | [huggingface.co](https://huggingface.co/) |
| 🏠 **Ollama** | 20 | Local, zero quota | unlimited (your hw) | [ollama.com](https://ollama.com) |
| 🌐 **OpenRouter** | 90 | Aggregator fallback | `:free` models only | [openrouter.ai](https://openrouter.ai/) |
| ⚪ **MiniMax** | 95 | Last resort | small free quota | [platform.minimax.io](https://platform.minimax.io/) |

Full signup walkthrough + rate-limit details: [`free_providers_guide/SIGNUP_GUIDE.md`](free_providers_guide/SIGNUP_GUIDE.md).

### How the fallback chain works

```mermaid
stateDiagram-v2
    [*] --> ROUTE: request arrives
    ROUTE --> Sorted: get providers<br/>by priority (asc)
    Sorted --> TRY: pick next provider
    TRY --> CHECK_HEALTH
    CHECK_HEALTH --> SKIP_PROV: COOLDOWN<br/>or DISABLED
    CHECK_HEALTH --> SEND: HEALTHY<br/>or DEGRADED
    SEND --> SUCCESS: 200 OK
    SEND --> RETRY: 429 / 5xx<br/>(up to 3x)
    SEND --> FAIL_PROV: 401 / 402 / 404
    RETRY --> SEND: exponential backoff
    RETRY --> FAIL_PROV: retries exhausted
    FAIL_PROV --> TRY: record failure,<br/>try next provider
    SKIP_PROV --> TRY
    SUCCESS --> [*]
    TRY --> EXHAUSTED: no providers left
    EXHAUSTED --> [*]: HTTP 502
```

---

## 📋 CLI Reference

All commands available via `relaycoder <command>` (after `pip install -e .`) or `python -m relaycoder.main <command>`.

| Command | What it does |
|---------|--------------|
| [`run`](#relaycoder-run) | Start a new multi-agent coding task |
| [`resume`](#relaycoder-resume-session_id) | Resume an interrupted session |
| [`status`](#relaycoder-status-session_id) | Show status of a session |
| [`list`](#relaycoder-list) | List all sessions |
| [`rollback`](#relaycoder-rollback-session_id) | Rollback workspace to last checkpoint |
| [`config`](#relaycoder-config) | Show current configuration |
| [`providers`](#relaycoder-providers) | Show provider health + model routing |
| [`skills`](#relaycoder-skills) | List available skills |
| [`memory`](#relaycoder-memory-session_id) | Show engineering memory for a session |
| [`serve`](#relaycoder-serve) | **Start the OpenAI-compatible proxy server** |

### `relaycoder run`
```bash
relaycoder run "<task description>" [OPTIONS]
```
**Options:**
- `--file, -f PATH` — read task from a file instead of an argument
- `--session, -s ID` — custom session ID (auto-generated if omitted)
- `--model, -m MODEL` — override default model
- `--dry-run` — run without real API calls (uses mock responses)
- `--verbose, -v` — enable DEBUG logging

**Examples:**
```bash
relaycoder run "Build a Python REST API for user management"
relaycoder run --file task.md --session my-task-01
relaycoder run "Debug my script" --dry-run
```

### `relaycoder resume SESSION_ID`
Resume an interrupted session from saved state.
```bash
relaycoder resume abc123def456
```

### `relaycoder status SESSION_ID`
Show task goal, status, completed/pending steps, file count, token usage.

### `relaycoder list`
Table of all sessions with status + last updated.

### `relaycoder rollback SESSION_ID`
Restore workspace to the last checkpoint. Add `--confirm` to skip the prompt.

### `relaycoder config`
Print configuration panel: providers, models, routing, paths, execution settings.

### `relaycoder providers`
Table of provider health (status, requests, errors, tokens) + model routing.

### `relaycoder skills`
List the 8 shipped skills with triggers.

### `relaycoder memory [SESSION_ID]`
Show engineering memory state — bugs, decisions, file relationships, recent failures.

### `relaycoder serve`
**Start the OpenAI-compatible proxy server.** This is the heart of hybrid mode.
```bash
relaycoder serve --host 127.0.0.1 --port 8000 --log-level info
```
**Endpoints exposed:**
| Endpoint | Purpose |
|----------|---------|
| `POST /v1/chat/completions` | OpenAI-format chat (with streaming SSE support) |
| `GET /v1/models` | Union of every registered provider's supported models |
| `GET /health` | Liveness + list of registered providers |
| `GET /providers` | Per-provider health snapshot |

**Tune output cap** (default 4096, raise if needed):
```bash
RELAYCODER_MAX_OUTPUT_TOKENS=8192 relaycoder serve
```

---

## 🧪 Sample Usage

### Sample 1 — Quick hybrid run
```bash
# Terminal 1: launch the hybrid (proxy + opencode TUI)
./opencode_hybrid/start_hybrid.sh

# In opencode TUI:
> build a flask calculator with html/css/js working buttons
```
opencode plans with Gemini, builds with Llama-3.3-70B (SambaNova), reviews with Cohere. All through the RelayCoder proxy. When one provider rate-limits, the next takes over invisibly.

### Sample 2 — Standalone multi-agent
```bash
relaycoder run "Write a Python module that parses RFC 3339 timestamps with full error handling and unit tests" --session rfc01

# Watch progress in another terminal:
tail -f logs/relaycoder_rfc01.log | python3 -c "
import sys, json
for line in sys.stdin:
    d = json.loads(line)
    print(d.get('event'), '·', {k:v for k,v in d.items() if k not in ('event','timestamp','logger','level')})
"

relaycoder status rfc01
ls workspace/session_rfc01/
```

### Sample 3 — Use the proxy from your own Python script
```python
import openai

client = openai.OpenAI(
    base_url="http://127.0.0.1:8000/v1",
    api_key="not-needed",   # proxy doesn't auth
)

# Start `relaycoder serve` in another terminal first.
response = client.chat.completions.create(
    model="DeepSeek-V3.2",   # any model from /v1/models
    messages=[{"role": "user", "content": "Write a Python decorator that retries on exception"}],
    max_tokens=512,
)
print(response.choices[0].message.content)
```

### Sample 4 — Use the proxy from aider
```bash
relaycoder serve --port 8000 &

aider --openai-api-base http://127.0.0.1:8000/v1 \
      --openai-api-key dummy \
      --model Meta-Llama-3.3-70B-Instruct
```

### Sample 5 — Verify a single provider directly
```bash
PYTHONPATH=. python3 -c "
import asyncio
from relaycoder.config import get_settings
from relaycoder.providers.cerebras import CerebrasProvider

async def main():
    s = get_settings()
    p = CerebrasProvider(api_key=s.cerebras_api_key)
    r = await p.complete(
        messages=[{'role':'user','content':'Reply OK'}],
        model='gpt-oss-120b', max_tokens=8,
    )
    print('success:', r.success, '| reply:', r.content[:40])
    await p.close()

asyncio.run(main())
"
```

### Sample 6 — Curl the proxy directly
```bash
curl http://127.0.0.1:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "llama-3.1-8b-instant",
    "messages": [{"role":"user","content":"Hello, world"}],
    "max_tokens": 32
  }'
```

---

## 🎁 Built-in Skills

8 YAML-defined skill catalogues that the orchestrator auto-selects per task (top-2 by trigger-keyword match):

| Skill | Triggers | Used by |
|-------|----------|---------|
| `architecture_design` | architecture, design, layered, refactor | Planner |
| `backend_development` | flask, django, fastapi, api, database | Coder |
| `frontend_development` | html, css, javascript, react, ui | Coder |
| `systematic_debugging` | debug, error, traceback, exception | Debugger |
| `test_driven_development` | test, pytest, coverage, tdd | Coder, Reviewer |
| `documentation` | docs, readme, docstring | Reviewer |
| `refactoring` | refactor, simplify, extract | Coder |
| `deployment` | deploy, dockerfile, ci/cd, k8s | Planner |

Each lives in `relaycoder/skills/<name>/skill.yaml`. Add your own — they're auto-discovered on next start.

---

## 📁 Repository Layout

```
agentic_system/
├── 📄 README.md                       ← you are here
├── 📄 RELAYCODER_AUDIT_AND_REDESIGN.md ← deep 60KB audit + redesign
├── 📄 .env                            ← API keys (gitignored)
├── 📄 .gitignore
├── 📄 providers.yaml                  ← optional routing overrides
├── 📄 pytest.ini, requirements.txt, setup.py
│
├── 📦 relaycoder/                     ← source (~10K LOC)
│   ├── main.py                        ← Click CLI (10 commands)
│   ├── config.py                      ← Pydantic settings
│   ├── core/                          ← orchestrator, state machine, tokens
│   ├── agents/                        ← Planner · Coder · Debugger · Reviewer
│   ├── providers/                     ← 11 LLM providers + abstractions
│   ├── proxy/                         ← 🆕 FastAPI OpenAI-compat server
│   ├── engineering/                   ← memory + workspace tracker
│   ├── memory/                        ← SQLite / Redis persistence
│   ├── skills/                        ← 8 YAML skill catalogs
│   ├── workspace/                     ← file manager + checkpoint + executor
│   └── utils/                         ← logger, sanitizer
│
├── 📚 project_summary/                ← 15 markdown files: AI knowledge base
│   ├── SESSION_BOOT_PROMPT.md         ← READ FIRST for AI agents
│   ├── 00_PROJECT_OVERVIEW.md
│   ├── 01_ARCHITECTURE.md
│   ├── 02_REPOSITORY_MAP.md
│   ├── 03_AGENT_SYSTEM.md
│   ├── 04_PROVIDER_SYSTEM.md
│   ├── 05_EXECUTION_PIPELINE.md
│   ├── 06_MEMORY_SYSTEM.md
│   ├── 07_KNOWN_ISSUES.md             ← 34 catalogued defects (KI-001 → KI-034)
│   ├── 08_DEBUGGING_GUIDE.md
│   ├── 09_API_CONTRACTS.md
│   ├── 10_DEPENDENCIES.md
│   ├── 11_ENVIRONMENT_SETUP.md
│   ├── 12_FUTURE_ROADMAP.md
│   └── CRITICAL_FILES.md
│
├── 🔑 free_providers_guide/           ← signup walkthrough + smoke test
│   ├── SIGNUP_GUIDE.md, ENV_TEMPLATE.md
│   ├── USAGE_TIPS.md, TROUBLESHOOTING.md
│   ├── OLLAMA_LOCAL.md
│   └── smoke_test.py
│
├── 🔀 opencode_hybrid/                ← hybrid mode bundle
│   ├── opencode.json                  ← opencode config pointing at the proxy
│   ├── start_hybrid.sh                ← one-command launcher
│   └── README.md
│
├── 🛠️  scripts/                       ← ad-hoc REPL scripts
├── 🧪 tests/                          ← pytest suite (25 tests, all passing)
├── 📖 docs/
│   ├── ARCHITECTURE.md                ← 🆕 deep system-design diagrams
│   └── history/                       ← archived pre-2026-05 audits
│
├── 💾 data/                           ← SQLite + engineering memory JSONs (gitignored)
├── 📜 logs/                           ← per-session structlog JSON (gitignored)
├── 🏠 workspace/                      ← generated code per session (gitignored)
└── 🐍 .venv/                          ← Python 3.14 venv (gitignored)
```

---

## 📚 Documentation

| Audience | Read |
|----------|------|
| **You, today** | This README |
| **Deep system design** | [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) |
| **AI agent working on the codebase** | [`project_summary/SESSION_BOOT_PROMPT.md`](project_summary/SESSION_BOOT_PROMPT.md) |
| **Setting up free-tier providers** | [`free_providers_guide/SIGNUP_GUIDE.md`](free_providers_guide/SIGNUP_GUIDE.md) |
| **Running the hybrid** | [`opencode_hybrid/README.md`](opencode_hybrid/README.md) |
| **Debugging a run** | [`project_summary/08_DEBUGGING_GUIDE.md`](project_summary/08_DEBUGGING_GUIDE.md) |
| **Current defects** | [`project_summary/07_KNOWN_ISSUES.md`](project_summary/07_KNOWN_ISSUES.md) |
| **Roadmap (P0→P3)** | [`project_summary/12_FUTURE_ROADMAP.md`](project_summary/12_FUTURE_ROADMAP.md) |
| **Full audit + redesign** | [`RELAYCODER_AUDIT_AND_REDESIGN.md`](RELAYCODER_AUDIT_AND_REDESIGN.md) |
| **Original task spec** | [`task.txt`](task.txt) |

---

## 🛠️ Tech Stack

| Layer | Stack |
|-------|-------|
| Language | Python 3.11+ (asyncio-first) |
| CLI | [`click`](https://click.palletsprojects.com) + [`rich`](https://rich.readthedocs.io) for TUI panels |
| HTTP server (proxy) | [`fastapi`](https://fastapi.tiangolo.com) + [`uvicorn`](https://www.uvicorn.org) |
| HTTP client (providers) | [`httpx`](https://www.python-httpx.org) |
| Data models | [`pydantic`](https://docs.pydantic.dev) v2 + [`pydantic-settings`](https://docs.pydantic.dev/latest/concepts/pydantic_settings/) |
| Persistence | [`aiosqlite`](https://aiosqlite.omnilib.dev) (default), `redis` (optional) |
| Logging | [`structlog`](https://www.structlog.org) with per-session JSON files |
| Tokens | [`tiktoken`](https://github.com/openai/tiktoken) (optional) |
| Config | [`pyyaml`](https://pyyaml.org) for skills + providers.yaml |
| Testing | [`pytest`](https://docs.pytest.org) + `pytest-asyncio` |

---

## 🐛 Known Issues

Currently 34 catalogued defects across 4 severity tiers (CRITICAL → LOW). Full catalogue with file:line citations and proposed fixes in [`project_summary/07_KNOWN_ISSUES.md`](project_summary/07_KNOWN_ISSUES.md).

Most user-visible ones, with status:

| ID | Issue | Status |
|----|-------|--------|
| KI-001 | Silent fail-open in review loop (standalone mode) | ⚠️ open · sidestepped in hybrid mode |
| KI-002 | Reviewer parser defaults to pass on JSON parse failure | ⚠️ open · sidestepped in hybrid mode |
| KI-003 | Phantom files like `.calculator {` from regex misparse | ⚠️ open · sidestepped in hybrid mode |
| KI-004 | Patch concatenation produces `SyntaxError` | ⚠️ open · sidestepped in hybrid mode |
| KI-005 | Single-model convergence under provider failure | ✅ mitigated by 11-provider chain + health gating |
| KI-013 | Cohere v2 response parser inheritance bug | ✅ **fixed 2026-05-29** |

The hybrid-mode "sidestep" for KI-001 through KI-004 means: opencode.ai's agent loop uses real tool calls (not regex) and treats reviews authoritatively, so those bugs don't surface during a hybrid run.

---

## 🗺️ Roadmap

Full P0→P3 plan with effort estimates in [`project_summary/12_FUTURE_ROADMAP.md`](project_summary/12_FUTURE_ROADMAP.md). Highlights:

**Near-term (P0, ~6 days):**
- [ ] Tool-calling enforcement at the provider layer (eliminates parsing bugs at the source)
- [ ] `relaycoder doctor` subcommand — automated key validation cron
- [ ] AST-validate patches before write

**Mid-term (P1, ~2 weeks):**
- [ ] Health-aware ModelRouter (don't propose models nobody can serve)
- [ ] Diff-based reviews in standalone mode
- [ ] `--budget-tokens` + `--max-runtime` task caps

**Long-term (P2/P3):**
- [ ] Docker-sandboxed code execution
- [ ] Semantic retrieval (sqlite-vec) replacing keyword file selection
- [ ] Multi-session multiplexing
- [ ] DAG-aware planner enabling parallel agent execution

---

## 🧪 Tests

```bash
PYTHONPATH=. pytest tests/ -v
```
25 tests across `tests/test_{state,token_tracker,model_fallback,relay_manager}.py`. Coverage is partial — agents and `file_manager` are gaps (tracked in roadmap).

---

## 🤝 Contributing

PRs welcome. Before any non-trivial change:
1. Read [`project_summary/SESSION_BOOT_PROMPT.md`](project_summary/SESSION_BOOT_PROMPT.md)
2. Check [`project_summary/07_KNOWN_ISSUES.md`](project_summary/07_KNOWN_ISSUES.md) — your bug may already be catalogued
3. Run the smoke test + tests before pushing
4. Update relevant `project_summary/*.md` files if you change architecture

For new providers:
- Inherit from `relaycoder/providers/openai_compat.py:OpenAICompatProvider`
- Override only what differs (`base_url`, `supported_models`, `_parse_response` if non-OpenAI shape)
- Register in `relaycoder/core/relay_manager.py:_build_provider_manager()`
- Add models to `relaycoder/config.py:ModelConfig.CONTEXT_WINDOWS`
- Add a smoke-test entry to `free_providers_guide/smoke_test.py`

---

## ⚠️ Security Notes

- **`.env` is in `.gitignore`** — never commit it. Real API keys are in there.
- **Code execution is enabled by default** (`ALLOW_CODE_EXECUTION=true`). Generated Python runs on your host with no sandbox. See `KI-019` for the documented risk and roadmap item P2.1 for Docker isolation.
- **The proxy binds to `127.0.0.1` by default** — only accessible from your local machine. Don't expose it without adding auth.

---

## 📄 License

MIT — see [`LICENSE`](LICENSE) (or just the `## License` section above).

---

<div align="center">

**Built around the idea that LLM provider keys shouldn't be a coding bottleneck.**

🌟 **If this saved you from rate-limit hell, star the repo.** 🌟

</div>
