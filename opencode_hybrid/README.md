# RelayCoder + opencode.ai Hybrid

Run **opencode.ai** (a mature open-source agentic coder) on top of **RelayCoder's** multi-provider routing chain. Best of both worlds:

- **opencode.ai** provides: production-grade agent loop, real tool calls, file edits, terminal, TUI, multi-agent (plan/build/review) workflow
- **RelayCoder proxy** provides: health-aware fallback across Groq, Gemini, Cohere, SambaNova, GitHub Models, Cerebras, etc. — opencode sees one stable endpoint, the chain happens underneath

## Architecture

```
   ┌──────────────────────────────────┐
   │  opencode.ai (TUI / agents /     │
   │  tool calls / file edits)        │
   └────────────────┬─────────────────┘
                    │ POST /v1/chat/completions
                    │ (OpenAI-compatible)
                    ▼
   ┌──────────────────────────────────┐
   │  RelayCoder proxy (port 8000)    │
   │  FastAPI + ProviderManager       │
   └────────────────┬─────────────────┘
                    │
   ┌────────────────┴───────────────────────────────────┐
   ▼   ▼   ▼   ▼   ▼   ▼   ▼   ▼   ▼   ▼   ▼   ▼
  Groq Gemini Cohere SambaNova GitHub Cerebras Mistral
                                               OpenRouter MiniMax
   (health-aware, priority-sorted, auto-fallback on rate-limit)
```

When Groq enters a 30-min cooldown, the proxy silently routes the next request to Cerebras or SambaNova. opencode.ai never notices.

## Prerequisites

1. **RelayCoder providers configured.** Run the smoke test first:
   ```bash
   PYTHONPATH=. /usr/local/bin/python3 free_providers_guide/smoke_test.py 2>/dev/null
   ```
   You need at least 2 `✅ ok` providers. (As of this writing: Groq, Gemini, Cohere, SambaNova, GitHub Models, and Cerebras are all working.)

2. **opencode.ai installed.** Pick one:
   ```bash
   brew install sst/tap/opencode               # macOS
   curl -fsSL https://opencode.ai/install | bash   # cross-platform
   npm install -g opencode-ai                  # via npm
   ```
   Verify: `opencode --version`

3. **FastAPI + uvicorn installed.** Already installed during setup; if not:
   ```bash
   /usr/local/bin/python3 -m pip install --user fastapi uvicorn
   ```

## Quick Start

```bash
cd /Users/user1/agentic_system
./opencode_hybrid/start_hybrid.sh
```

The script:
1. Starts the RelayCoder proxy on port 8000 (background, logs to `logs/proxy.log`)
2. Waits for `/health` to respond
3. Launches `opencode` from inside `opencode_hybrid/` so it picks up `opencode.json`
4. On exit (Ctrl-D in opencode), kills the proxy

## Manual mode (two terminals)

If you want to see proxy logs live while using opencode:

**Terminal 1 — proxy**:
```bash
cd /Users/user1/agentic_system
PYTHONPATH=. /usr/local/bin/python3 -m relaycoder.proxy --port 8000
# or equivalently:
# relaycoder serve --port 8000     # (if `relaycoder` is on PATH)
```

**Terminal 2 — opencode**:
```bash
cd /Users/user1/agentic_system/opencode_hybrid
opencode
```

## Routing Configuration

The `opencode.json` in this folder assigns each opencode "agent" to a specific RelayCoder-routed model:

| opencode agent | Routed model | Underlying provider |
|----------------|--------------|---------------------|
| **plan** (read-only) | `gemini-2.5-pro` | Gemini (1M context) |
| **build** (writes code) | `Qwen2.5-Coder-32B-Instruct` | SambaNova (code-specialized) |
| **review** (read-only) | `Cohere-command-r-plus` | GitHub Models (structured) |
| Default chat | `Meta-Llama-3.3-70B-Instruct` | SambaNova |
| Small/cheap | `llama-3.1-8b-instant` | Groq |

You can change any of these in `opencode.json`. **The key insight**: even if SambaNova is rate-limited, the RelayCoder proxy will silently fall back through the chain to find a healthy provider that supports a similar model — opencode just gets a response.

## Available Models

Any model from the `models` block in `opencode.json`. Within opencode, switch models with `/model`:

```
/model relaycoder/gpt-4o                     # Premium reviewer
/model relaycoder/DeepSeek-R1                # Reasoning-heavy
/model relaycoder/gpt-oss-120b               # Cerebras open 120B
/model relaycoder/llama-3.3-70b-versatile    # Groq fast
```

## Verifying the Proxy

Before connecting opencode, verify the proxy directly:

```bash
# Health check
curl -s http://127.0.0.1:8000/health | python3 -m json.tool

# List models
curl -s http://127.0.0.1:8000/v1/models | python3 -m json.tool | head -20

# Test completion
curl -s http://127.0.0.1:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "llama-3.1-8b-instant",
    "messages": [{"role":"user","content":"Reply with one word: OK"}],
    "max_tokens": 8
  }' | python3 -m json.tool
```

Expect a normal OpenAI-format response.

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| `opencode: command not found` | Install opencode.ai (see Prerequisites) |
| Proxy crashes on startup | `tail logs/proxy.log` — usually a missing dep (`pip install fastapi uvicorn`) |
| `502 Bad Gateway` from proxy | All providers in chain failed; check `curl http://127.0.0.1:8000/providers` |
| opencode picks the wrong model | Use `/model` inside opencode, or edit `opencode.json` defaults |
| Slow first request | Some providers (HuggingFace cold) take 10-30s on first call; warm up with curl first |
| Want different roles | Edit the `agent` block in `opencode.json` |

## What This Does NOT Solve

The proxy makes routing/fallback work cleanly, but **does not** fix the upstream issues in RelayCoder's own orchestration (planner→coder→reviewer relay loop). Those are documented in `project_summary/07_KNOWN_ISSUES.md`. If you want multi-agent orchestration too, you have two choices:

1. **Use opencode.ai's agent system** (plan / build / review agents above) — they replace RelayCoder's relay loop with a more mature implementation. **Recommended.**
2. **Keep using `relaycoder run`** for the legacy multi-agent flow and use the proxy + opencode for ad-hoc tasks. Both work simultaneously.

## Files in this folder

| File | Purpose |
|------|---------|
| `opencode.json` | opencode.ai configuration: routes "relaycoder" provider → localhost proxy, defines models, assigns agents |
| `start_hybrid.sh` | One-command launcher (proxy + opencode + cleanup) |
| `README.md` | This file |
