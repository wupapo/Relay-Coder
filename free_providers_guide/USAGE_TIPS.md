# Usage Tips — Picking Models for Roles

How to get the best output quality without burning quota.

---

## 1. Default Behaviour

When `RelayCoder` starts a task, `ModelRouter.route(role)` picks a model based on `ROLE_PROVIDER_MAP` (in `relaycoder/providers/model_router.py`). If the routed provider is unavailable, the request falls through the priority chain.

After this update, the chain looks like:
```
Priority 1   → Groq            (existing, primary)
Priority 2   → Gemini          (existing, primary)
Priority 3   → Mistral         (existing, primary)
Priority 4   → Cohere          (existing, primary)
Priority 5   → Anthropic       (premium, if key set)
Priority 6   → OpenAI          (premium, if key set)
Priority 7   → Cerebras        ← NEW (free tier)
Priority 8   → SambaNova       ← NEW (free tier)
Priority 9   → GitHub Models   ← NEW (free tier)
Priority 10  → Hugging Face    ← NEW (free tier)
Priority 20  → Ollama          ← NEW (local, no key)
Priority 90  → OpenRouter      (existing, aggregator)
Priority 95  → OpenCode/MiniMax (existing, last resort)
```

A provider is registered only if its key is set, so missing keys don't slow anything down.

---

## 2. Recommended Role → Model Mapping

If you want to override `ModelRouter` and force specific models, paste these into `.env`:

### Setup A — "balanced, all free"
```bash
ROUTING_PLANNER=gemini-2.5-pro                     # 1M context, free tier
ROUTING_CODER=Qwen2.5-Coder-32B-Instruct           # SambaNova, code-specialized
ROUTING_DEBUGGER=llama-3.3-70b                     # Cerebras, fastest
ROUTING_REVIEWER=Cohere-command-r-plus             # GitHub Models, structured output
```

### Setup B — "GitHub Models heavy"
For users with GitHub Copilot Pro/Pro+ (higher daily quotas):
```bash
ROUTING_PLANNER=Meta-Llama-3.1-405B-Instruct       # GitHub Models — premium quality
ROUTING_CODER=gpt-4o-mini                          # GitHub Models — best coder
ROUTING_DEBUGGER=Phi-3.5-mini-instruct             # GitHub Models — small + fast
ROUTING_REVIEWER=Cohere-command-r-plus             # GitHub Models — JSON-mode strong
```

### Setup C — "Ollama-first (fully offline)"
After `ollama pull qwen2.5-coder:32b llama3.1:8b deepseek-r1:14b`:
```bash
ROUTING_PLANNER=llama3.1:8b
ROUTING_CODER=qwen2.5-coder:32b
ROUTING_DEBUGGER=deepseek-r1:14b
ROUTING_REVIEWER=llama3.1:8b
OLLAMA_BASE_URL=http://localhost:11434/v1
```

### Setup D — "max resilience" (no override; let chain handle it)
Don't set `ROUTING_*` at all. `ModelRouter` picks first-available per role; falls through chain on failure.

---

## 3. Model Catalogue (post-update)

### Cerebras
| Model | Best for | Context |
|-------|----------|---------|
| `llama-3.3-70b` | General coding, debug | 128K |
| `llama-4-scout-17b-16e-instruct` | Fast, reasoning | 131K |
| `qwen-3-32b` | Code, reasoning | 131K |
| `qwen-3-235b-a22b-instruct-2507` | Top-quality reasoning | 131K |
| `gpt-oss-120b` | OpenAI's open release | 131K |

### SambaNova
| Model | Best for | Context |
|-------|----------|---------|
| `Meta-Llama-3.3-70B-Instruct` | General | 131K |
| `Meta-Llama-3.1-405B-Instruct` | Premium quality | 16K |
| `DeepSeek-R1` | Step-by-step reasoning | 32K |
| `DeepSeek-V3-0324` | General + coding | 32K |
| `Qwen2.5-Coder-32B-Instruct` | **Best coder option** | 16K |
| `Qwen2.5-72B-Instruct` | General | 16K |

### GitHub Models
| Model | Best for | Context |
|-------|----------|---------|
| `gpt-4o` | Premium coder/reviewer | 128K |
| `gpt-4o-mini` | Cheap general | 128K |
| `o1-mini` | Reasoning | 128K |
| `Meta-Llama-3.1-405B-Instruct` | Premium planner | 128K |
| `Llama-3.3-70B-Instruct` | General | 128K |
| `Mistral-large` | Code | 128K |
| `Mistral-Nemo` | General, fast | 128K |
| `Phi-3.5-MoE-instruct` | Cheap reasoning | 128K |
| `Phi-3.5-mini-instruct` | Cheap, fast | 128K |
| `Cohere-command-r-plus` | **Reviewer (structured)** | 128K |
| `Cohere-command-r-08-2024` | Lightweight reviewer | 128K |
| `AI21-Jamba-1.5-Large` | Long context (256K) | 256K |

### Hugging Face
| Model | Best for | Context |
|-------|----------|---------|
| `meta-llama/Llama-3.3-70B-Instruct` | General | 128K |
| `Qwen/Qwen2.5-Coder-32B-Instruct` | **Coder** | 32K |
| `Qwen/Qwen2.5-72B-Instruct` | General | 32K |
| `mistralai/Mistral-Nemo-Instruct-2407` | General | 128K |
| `mistralai/Mixtral-8x7B-Instruct-v0.1` | Cheap general | 32K |
| `deepseek-ai/DeepSeek-R1-Distill-Qwen-32B` | Cheap reasoning | 32K |
| `microsoft/Phi-3.5-mini-instruct` | Very cheap | 128K |

### Ollama (local)
| Model | Disk | RAM | Best for |
|-------|------|-----|----------|
| `qwen2.5-coder:7b` | ~4 GB | 8 GB | Coder (entry tier) |
| `qwen2.5-coder:32b` | ~20 GB | 32 GB | Coder (best quality) |
| `llama3.1:8b` | ~5 GB | 8 GB | General |
| `llama3.1:70b` | ~40 GB | 64 GB | Planner / general (heavy) |
| `deepseek-r1:7b` | ~4 GB | 8 GB | Reasoning |
| `deepseek-r1:14b` | ~9 GB | 16 GB | Reasoning (better) |
| `phi3.5` | ~2 GB | 4 GB | Light tasks |

See `OLLAMA_LOCAL.md` for the full pull/setup guide.

---

## 4. Cost & Quota Strategy

### Per-task budget guidance
With the recommended Setup A:
- Planner step:  ~3K tokens × Gemini  → uses ~1% of daily Gemini quota
- Coder × 5:     ~12K tokens × SambaNova → uses ~10% of daily SambaNova quota
- Debugger × 3:  ~6K tokens × Cerebras → uses ~1% of daily Cerebras quota
- Reviewer × 2:  ~3K tokens × GitHub Models → uses 4 of ~50 daily GitHub calls

Typical session: ~24K tokens, plenty of headroom on every provider.

### Avoiding cooldowns
- **Don't set `max_tokens=6000`** unless you need it. Most calls succeed with 2000. Lower `max_tokens` → fewer TPM-cap trips → fewer rate limits.
- **Avoid Gemini for all 4 roles**. Free-tier Gemini RPM is ~10 and trips fast. Use it for Planner only.
- **Mix providers across roles** so no single provider takes all the load.

### Stretch-the-month tactics
- For exploratory tasks, set `DEFAULT_MODEL=qwen-3-32b` (Cerebras free) or `Mistral-Nemo` (GitHub Models) — both are smaller/cheaper than Llama-70B but good enough for most steps.
- Reserve premium models (`gpt-4o`, `Llama-405B`) for review-only.
- Use Ollama for any task that doesn't need strong reasoning.

---

## 5. Verifying the Chain at Runtime

After setting keys, run:
```bash
cd /Users/user1/agentic_system
PYTHONPATH=. python3 -c "from relaycoder.main import cli; cli(['providers'])"
```

Output shows: each provider's `Status`, `Enabled`, `Requests`, `Errors`. New providers will appear if their key is set.

To see which model actually answered each agent in a real run, grep the session log:
```bash
grep -E "fallback_model_success|coder_execute|planner_execute|debugger_execute|reviewer_execute" \
  logs/relaycoder_<sid>.log
```

If you see every role using the *same* model, your routing degraded (see `/project_summary/07_KNOWN_ISSUES.md` KI-005). Solution: rotate the underperforming primary's key.

---

## 6. When to Add a New Provider vs. Top-Up

| Scenario | Action |
|----------|--------|
| Hit a single provider's cap mid-task | Add a redundant provider (e.g. add Cerebras if Groq is locked) |
| Quality is bad even with healthy providers | Force-route to a stronger model (`ROUTING_*` overrides) |
| Free quota burns out monthly | Add Ollama as bottomless fallback |
| Need premium quality for one task | Set `ANTHROPIC_API_KEY` + use `--model anthropic/claude-sonnet-4` for that run |

---

## 7. Edge Cases

- **GitHub Models with no Copilot subscription**: quota is very small (~50 calls/day). Use sparingly; reserve for Reviewer.
- **Hugging Face cold starts**: first request to an unused model takes ~30s. Once warm, fast.
- **Ollama on Apple Silicon vs Intel**: M-series GPUs accelerate; Intel falls back to CPU and is much slower.
- **DeepSeek-R1 emits `<think>...</think>` blocks**: these waste tokens in your context budget. If using DeepSeek-R1 routinely, consider post-processing to strip those blocks (not currently implemented).
