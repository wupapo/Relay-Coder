# `.env` Template

Copy-paste-ready `.env` showing every provider that RelayCoder supports.
Fill in the keys you have; leave the others empty. Empty keys = provider is silently skipped at startup.

> **Security**: never commit `.env`. Verify with `cat .gitignore | grep .env`.

---

## Complete `.env` template

```bash
# ============================================================
# RelayCoder — Full Provider Configuration
# ============================================================

# ─── Primary free-tier providers (recommended baseline) ───

# Groq — fast triage, debugging  (https://console.groq.com/)
GROQ_API_KEY=

# Google AI Studio / Gemini — planning, large context  (https://aistudio.google.com/)
GEMINI_API_KEY=

# Mistral / Codestral — code generation  (https://console.mistral.ai/)
MISTRAL_API_KEY=

# Cohere — summaries, structured output  (https://dashboard.cohere.com/)
COHERE_API_KEY=

# ─── Free-tier expansion providers (added 2026-05) ───

# Cerebras — ultra-fast Llama/Qwen, redundant with Groq  (https://cloud.cerebras.ai/)
CEREBRAS_API_KEY=

# SambaNova — Llama/DeepSeek/Qwen, reasoning models  (https://cloud.sambanova.ai/)
SAMBANOVA_API_KEY=

# GitHub Models — GPT-4o/Llama-405B/Cohere via your GH PAT  (https://github.com/marketplace/models)
# A normal PAT with NO scopes works.
GITHUB_TOKEN=

# Hugging Face — community models via unified router  (https://huggingface.co/settings/tokens)
HF_TOKEN=

# Ollama — local models (no key needed)
# Leave empty to disable. Set to default endpoint to enable.
OLLAMA_BASE_URL=

# ─── Optional premium providers ───

# Anthropic — Claude Sonnet/Opus  (https://console.anthropic.com/)
ANTHROPIC_API_KEY=

# OpenAI — GPT-4o/GPT-5  (https://platform.openai.com/)
OPENAI_API_KEY=

# ─── Last-resort aggregators ───

# OpenRouter — comma-separated keys  (https://openrouter.ai/)
OPENROUTER_API_KEYS=

# OpenCode / MiniMax — last resort  (https://platform.minimax.io/)
OPENCODE_API_KEY=
OPENCODE_BASE_URL=https://api.minimax.io/v1

# ─── Model defaults (only used as last-resort defaults if router has nothing) ───
DEFAULT_MODEL=llama-3.3-70b-versatile
FALLBACK_MODEL=meta-llama/llama-3.3-70b-instruct:free
BUDGET_MODEL=qwen/qwen-2.5-coder-32b-instruct:free

# Optional: force routing per role (overrides ModelRouter)
# ROUTING_PLANNER=gemini-2.5-pro
# ROUTING_CODER=Qwen2.5-Coder-32B-Instruct
# ROUTING_DEBUGGER=llama-3.3-70b
# ROUTING_REVIEWER=Cohere-command-r-plus

# ─── Token & runtime config ───
TOKEN_THRESHOLD_PCT=80
MAX_RETRIES=3
RETRY_DELAY=2.0

# ─── Paths ───
WORKSPACE_DIR=./workspace
DB_PATH=./data/relaycoder.db
LOG_DIR=./logs
LOG_LEVEL=INFO

# ─── Execution ───
EXECUTION_TIMEOUT=30
ALLOW_CODE_EXECUTION=true

# ─── Redis (optional) ───
REDIS_URL=
```

---

## Three Worked Setups

### A. Minimum viable (1 provider)
```bash
GROQ_API_KEY=gsk_xxx
DEFAULT_MODEL=llama-3.3-70b-versatile
```
Everything routes to Groq. Works, but you'll hit cooldowns on long tasks.

### B. Recommended free-tier stack (5 providers)
```bash
GROQ_API_KEY=gsk_xxx
GEMINI_API_KEY=AIzaSyXXX
CEREBRAS_API_KEY=csk-xxx
SAMBANOVA_API_KEY=xxx
GITHUB_TOKEN=ghp_xxx
DEFAULT_MODEL=llama-3.3-70b-versatile
FALLBACK_MODEL=meta-llama/llama-3.3-70b-instruct:free
```
Solid coverage; each role can usually find a healthy provider.

### C. Maximum resilience (everything + local)
Set every key above, plus:
```bash
OLLAMA_BASE_URL=http://localhost:11434/v1
```
After `ollama pull qwen2.5-coder:7b llama3.1:8b`, you have unlimited offline fallback even when every cloud provider is throttled.

---

## Force-Routing Specific Models per Role

If you have a strong opinion about which model handles which agent, override `ModelRouter` via `.env`:

```bash
ROUTING_PLANNER=gemini-2.5-pro
ROUTING_CODER=Qwen2.5-Coder-32B-Instruct     # SambaNova
ROUTING_DEBUGGER=llama-3.3-70b               # Cerebras
ROUTING_REVIEWER=Cohere-command-r-plus       # GitHub Models
```

The model name must match a `supported_models` entry on at least one registered provider (see `USAGE_TIPS.md` for the full list per provider).

---

## Verifying Your `.env` Loads

```bash
cd /Users/user1/agentic_system
PYTHONPATH=. python3 -c "from relaycoder.config import get_settings; s = get_settings(); \
  print('groq:', bool(s.groq_api_key)); \
  print('gemini:', bool(s.gemini_api_key)); \
  print('mistral:', bool(s.mistral_api_key)); \
  print('cohere:', bool(s.cohere_api_key)); \
  print('cerebras:', bool(s.cerebras_api_key)); \
  print('sambanova:', bool(s.sambanova_api_key)); \
  print('github_token:', bool(s.github_token)); \
  print('hf_token:', bool(s.hf_token)); \
  print('ollama:', bool(s.ollama_base_url))"
```

Expected: `True` for each key you filled in, `False` for the rest. If everything prints `False`, the working directory isn't where `.env` lives — run from `/Users/user1/agentic_system/`.
