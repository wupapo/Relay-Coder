# Troubleshooting — Common Issues

Symptoms ➜ diagnoses ➜ fixes for the new providers (and key issues with the existing ones).

---

## 1. Provider Doesn't Appear in `relaycoder providers` Output

**Symptom**: You added `CEREBRAS_API_KEY=...` to `.env` but the providers table doesn't list Cerebras.

**Causes & fixes**:

| Cause | Fix |
|-------|-----|
| Not running from `/Users/user1/agentic_system/` | `cd` into the repo before running; `.env` is CWD-relative |
| Key has leading/trailing spaces | Re-paste; ensure no quotes around the value |
| Variable name typo | Must be exactly `CEREBRAS_API_KEY`, not `CEREBRAS_KEY` |
| `Settings` cached an old value | Restart the Python process (it's a module-level cache) |

Verify the key is loaded:
```bash
PYTHONPATH=. python3 -c "from relaycoder.config import get_settings; print(repr(get_settings().cerebras_api_key[:10]))"
```
Should print the first 10 chars of your key, NOT empty string.

---

## 2. HTTP 401 — "API key invalid"

| Provider | Common cause | Fix |
|----------|--------------|-----|
| Cerebras | Key revoked or wrong account | Generate new at https://cloud.cerebras.ai/ → API Keys |
| SambaNova | Key copied with a trailing space | Re-paste carefully |
| GitHub Models | PAT expired (90-day default) or revoked | Generate new at https://github.com/settings/tokens |
| Hugging Face | Token is `Write` scope but you need `Read` (some endpoints reject Write) | Create a Read-scoped token |
| Mistral | Key expired (very common — Mistral free keys roll) | Generate new at https://console.mistral.ai/ |

`OpenAICompatProvider` already auto-disables the provider on 401, so subsequent calls in the same run skip it (no spam). Restart needed after fixing the key.

---

## 3. HTTP 429 — Rate limited / "Too Many Requests"

This is expected on free tiers. RelayCoder handles it by:
1. Reading the `retry-after` header (default 10s).
2. Sleeping up to 30s.
3. Retrying up to `MAX_RETRIES` (default 3).
4. If exhausted → marking provider RATE_LIMITED → trying next in chain.

**If you're seeing it constantly**:
- Reduce `max_tokens` in agent calls (search `max_tokens=6000` in `relaycoder/agents/coder.py` and lower to 3000).
- Spread load: add more providers so each gets fewer requests.
- Provider-specific notes:

| Provider | Typical free-tier RPM | Notes |
|----------|----------------------:|-------|
| Groq | ~30 | Hit a 30-min cooldown if TPM exceeded — very strict |
| Cerebras | ~30 | Daily token cap separate from RPM |
| Gemini | ~10-15 | Trips fastest |
| Mistral | ~1 RPS | Slow but steady |
| Cohere | ~1000/mo | Per-month, not per-minute |
| SambaNova | ~10 | DeepSeek-R1 is in a lower tier |
| GitHub Models | depends on Copilot tier | Daily quota |
| HuggingFace | varies | Cold starts hurt |

---

## 4. HTTP 402 — Out of credits (OpenRouter)

Only affects OpenRouter. Two options:

**Option A — top up**:
- Go to https://openrouter.ai/credits, add $5 (lasts a long time at OpenRouter's rates).

**Option B — use only free models**:
Edit `.env`:
```bash
DEFAULT_MODEL=meta-llama/llama-3.3-70b-instruct:free
FALLBACK_MODEL=google/gemini-2.0-flash-exp:free
BUDGET_MODEL=qwen/qwen-2.5-coder-32b-instruct:free
```
Free models on OpenRouter have stricter rate limits but no credit cost. List of currently-free models: https://openrouter.ai/models?max_price=0

---

## 5. HTTP 404 — "Model not found"

**Cause**: The model name in the request doesn't match the provider's catalogue.

| Provider | Common mistake | Correct |
|----------|----------------|---------|
| GitHub Models | `Llama-3.3-70b` (lowercase) | `Llama-3.3-70B-Instruct` (case-sensitive) |
| SambaNova | `llama-3.3-70b` | `Meta-Llama-3.3-70B-Instruct` |
| HuggingFace | `Qwen2.5-Coder-32B-Instruct` (no namespace) | `Qwen/Qwen2.5-Coder-32B-Instruct` (with org) |
| Ollama | `qwen2.5-coder` (no tag) | `qwen2.5-coder:7b` (with size tag) |
| Ollama | `qwen2.5-coder:32b` (not pulled) | `ollama pull qwen2.5-coder:32b` first |

The `supported_models` list in each provider file is authoritative. Check before routing:
```bash
grep -A 30 "MODELS = \[" relaycoder/providers/<provider>.py
```

---

## 6. Ollama: "Connection refused"

**Symptom**: `httpx.ConnectError: All connection attempts failed`.

**Causes**:
1. **Daemon not running**: `ollama serve &` (foreground: `ollama serve`).
2. **Wrong port**: default is 11434; verify with `lsof -i :11434`.
3. **Wrong URL**: must end in `/v1`, e.g. `http://localhost:11434/v1`.
4. **Firewall**: macOS may prompt to allow inbound — accept.

Verify Ollama is up:
```bash
curl http://localhost:11434/api/tags
```
Should return JSON listing pulled models.

---

## 7. Ollama: "Model not found" Even Though I Pulled It

**Symptom**: Ollama 404s on `qwen2.5-coder:7b` after `ollama pull qwen2.5-coder:7b`.

**Causes**:
1. **Stale daemon**: restart `ollama serve` after pulling.
2. **Tag mismatch**: `qwen2.5-coder` vs `qwen2.5-coder:latest` vs `qwen2.5-coder:7b` — verify exact name:
   ```bash
   ollama list
   ```
3. **Model name typo**: must match `ollama list` output exactly.

---

## 8. GitHub Models: Quota Exhausted Mid-Day

**Symptom**: 429 with response body mentioning "quota" — recovers next day.

**Fix**:
- GitHub Models has a hard daily reset (UTC midnight).
- Upgrade to GitHub Copilot Pro/Pro+ for higher tier.
- Reserve GitHub Models for Reviewer only (low call count) instead of Coder (high call count).
- Add SambaNova/Cerebras as Coder primary.

---

## 9. SambaNova: DeepSeek-R1 Returns `<think>...</think>` Blocks Eating Tokens

**Symptom**: DeepSeek-R1's chain-of-thought output is verbose and includes `<think>` tags that waste context budget.

**Fix** (manual, not yet automated in RelayCoder):
- Avoid DeepSeek-R1 for short tasks where reasoning isn't needed.
- Use it only for Planner where the reasoning is helpful.
- Future fix: strip `<think>...</think>` in the provider's `_parse_response`.

---

## 10. Hugging Face: First Request Takes 30+ Seconds

**Symptom**: HF inference call hangs for 20-60 seconds, then succeeds.

**Cause**: Model wasn't warm on the backend; HF spins up a worker on first request.

**Fix**:
- Subsequent requests within ~5 min are fast.
- For latency-sensitive use cases, prefer Cerebras/Groq/SambaNova.

---

## 11. "All Providers Failed" on Every Request

**Symptom**: `relaycoder run` immediately errors with "No providers available" or every request fails fast.

**Diagnostic**:
```bash
PYTHONPATH=. python3 free_providers_guide/smoke_test.py
```
- All red? → All keys broken; rotate them.
- Some red? → Disable broken ones (blank the env var) so the chain doesn't waste time on them.
- All green but tasks fail? → Likely a routing issue. Check `relaycoder/providers/model_router.py:ROLE_PROVIDER_MAP` — the routed model may not match any registered provider's `supported_models`. See `/project_summary/07_KNOWN_ISSUES.md` KI-008.

---

## 12. Single-Model Convergence (Outputs Sound Identical Across Agents)

**Symptom**: Planner, Coder, Debugger, Reviewer all sound like the same model.

**Cause**: Their preferred models (Mistral, Cohere, etc.) are unavailable; everything falls back to Groq Llama-3.3-70b.

**Detection**:
```bash
grep "fallback_model_success" logs/relaycoder_<sid>.log
```
If every agent role shows `new_model=llama-3.3-70b-versatile`, you've converged.

**Fix**:
1. Add the new providers (this folder's whole point) so roles have alternatives.
2. Force-route specific roles via `ROUTING_*` env vars to keep them on different providers.

---

## 13. `.env` Changes Not Taking Effect

**Symptom**: Edited `.env`, ran RelayCoder, old config still in use.

**Cause**: `get_settings()` is a module-level cached singleton.

**Fix**: Restart the Python process. If you're in a long-running REPL or test:
```python
from relaycoder.config import reset_settings
reset_settings()
```

---

## 14. Quick Diagnostic Commands

```bash
# Show which keys are loaded
PYTHONPATH=. python3 -c "from relaycoder.config import get_settings as g; s=g(); \
  [print(f'{k:18}:', '✅' if getattr(s,k) else '❌') \
   for k in 'groq_api_key gemini_api_key mistral_api_key cohere_api_key \
   cerebras_api_key sambanova_api_key github_token hf_token ollama_base_url'.split()]"

# Show what RelayCoder thinks is registered
PYTHONPATH=. python3 -c "from relaycoder.main import cli; cli(['providers'])"

# Ping every configured provider
PYTHONPATH=. python3 free_providers_guide/smoke_test.py

# Tail a live run's log
tail -f logs/relaycoder_<sid>.log

# Find the actual model used per agent role in a session
grep -E "fallback_model_success|provider_failed" logs/relaycoder_<sid>.log
```

---

## 15. When in Doubt

1. Check the per-session log: `logs/relaycoder_<sid>.log`.
2. Search for the failure signature in `/project_summary/07_KNOWN_ISSUES.md` (the audit catalogue).
3. Run the smoke test: `python3 free_providers_guide/smoke_test.py`.
4. Try Ollama as a sanity check — if Ollama works and cloud providers don't, the network or all your keys are at fault.
