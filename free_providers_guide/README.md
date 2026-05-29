# Free LLM Providers — Setup Guide for RelayCoder

This folder is the **single source of truth** for setting up free-tier LLM providers in RelayCoder. It accompanies the 5 new provider integrations added on 2026-05-27:

1. **Cerebras** — ultra-fast Llama/Qwen
2. **SambaNova** — Llama/DeepSeek/Qwen
3. **GitHub Models** — multi-vendor via your GitHub PAT
4. **Hugging Face** — community models via unified router
5. **Ollama** — local (no key, no quota, no internet)

All five are wired into `RelayCoder` and auto-register when you put a key in `.env`. You can use any subset; the more you add, the more resilient the fallback chain becomes.

---

## 0. Workflow — How to Use This Folder

1. Read **`SIGNUP_GUIDE.md`** → get the keys you want.
2. Paste them into **`.env`** at the repo root (template in `ENV_TEMPLATE.md`).
3. Run **`smoke_test.py`** to verify every key works.
4. Skim **`USAGE_TIPS.md`** for which model to use for which agent role.
5. If anything misbehaves, **`TROUBLESHOOTING.md`**.
6. If you want zero-cost / offline use, **`OLLAMA_LOCAL.md`** walks through local setup.

---

## 1. File Index

| File | When to read |
|------|--------------|
| `README.md` | You're here — overview |
| `SIGNUP_GUIDE.md` | Step-by-step signup for each of the 5 new providers + free-tier limits |
| `ENV_TEMPLATE.md` | Copy-paste `.env` entries with sensible defaults |
| `USAGE_TIPS.md` | Which model to route to which agent role; how to override routing per task |
| `TROUBLESHOOTING.md` | Common errors (401, 429, 404) and how to fix them |
| `OLLAMA_LOCAL.md` | Full local-only setup using Ollama (no API keys at all) |
| `smoke_test.py` | Executable Python script that pings every configured provider |

---

## 2. Provider Quick Reference

| Provider | Priority | Best for | Free tier | Signup URL |
|----------|---------:|----------|-----------|------------|
| Groq (existing) | 1 | Debugger, triage | 30 RPM, 6K TPM, 14K RPD | https://console.groq.com/ |
| Gemini (existing) | 2 | Planner (1M context) | ~10 RPM | https://aistudio.google.com/ |
| Mistral (existing) | 3 | Coder | ~1 RPS | https://console.mistral.ai/ |
| Cohere (existing) | 4 | Reviewer | ~1000 calls/mo | https://dashboard.cohere.com/ |
| **Cerebras** | **7** | Debugger, Reviewer (very fast) | 30 RPM, ~1M tokens/day | https://cloud.cerebras.ai/ |
| **SambaNova** | **8** | Reasoning (DeepSeek-R1), Coder (Qwen-Coder) | ~10 RPM | https://cloud.sambanova.ai/ |
| **GitHub Models** | **9** | Premium fallback (GPT-4o, Llama-405B) | Daily quota per GitHub tier | https://github.com/marketplace/models |
| **Hugging Face** | **10** | Community models | Monthly request cap | https://huggingface.co/ |
| **Ollama** | **20** | Anything (offline, no quota) | Local — no limits | https://ollama.com/ |
| OpenRouter (existing) | 90 | Aggregator fallback | Free models only without credits | https://openrouter.ai/ |
| OpenCode/MiniMax (existing) | 95 | Last resort | Free MiniMax-M2.5 | https://platform.minimax.io/ |

---

## 3. Verification (1 minute)

```bash
cd /Users/user1/agentic_system
PYTHONPATH=. python3 free_providers_guide/smoke_test.py
```

Expected output: one line per configured provider with `✅ ok` or `❌ <error>`. The script does not consume meaningful tokens (asks for 1 word).

---

## 4. The Underlying Code

Each provider lives in a single ~80-line file in `relaycoder/providers/`. All inherit from `OpenAICompatProvider` and override only what differs:

```
relaycoder/providers/
├── cerebras.py        ← NEW
├── sambanova.py       ← NEW
├── github_models.py   ← NEW
├── huggingface.py     ← NEW
├── ollama.py          ← NEW
├── groq.py, gemini.py, mistral.py, cohere.py, ...  (existing)
```

Registration happens in `relaycoder/core/relay_manager.py:_build_provider_manager()`. Each provider is registered only if its env var is non-empty, so leaving a key blank does *not* slow you down.

---

## 5. Design Choices (Why These 5)

- **Cerebras + SambaNova** were chosen because they sit in the same "ultra-fast Llama-70b" niche as Groq, giving you redundancy when Groq hits a 30-minute cooldown.
- **GitHub Models** was chosen because one PAT gives you GPT-4o, Llama-405B, Mistral-Large, Cohere Command-R+, and Phi all under one quota — it's a multiplier on coverage.
- **Hugging Face** was chosen because it's the easiest way to access community fine-tunes and reasoning models (DeepSeek-R1 distills) without managing N keys.
- **Ollama** was chosen because **it removes the free-tier game entirely** — once you've pulled a model, you have unlimited offline access bound only by RAM/VRAM.

---

## 6. What This Folder Does *Not* Cover

- Provider-specific tool-calling formats (still a roadmap item — see `/project_summary/12_FUTURE_ROADMAP.md` § P0.2)
- Production deployment (`docs/` or `/project_summary/11_ENVIRONMENT_SETUP.md`)
- Refactoring RelayCoder itself — this is about adding *more* keys to the existing system
