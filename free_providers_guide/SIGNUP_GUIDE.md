# Signup Guide — Step-by-Step

How to get each of the 5 new API keys, in under 2 minutes per provider.

---

## 1. Cerebras (priority 7)

**Why use it**: Fastest inference on the market (~2000 tokens/sec for Llama-3.3-70B). Same niche as Groq but with separate quotas — perfect failover.

**Signup steps**:
1. Go to **https://cloud.cerebras.ai/**
2. Click **Sign up** (Google / GitHub / email).
3. After login → **API Keys** in the left sidebar.
4. Click **Create API Key** → give it a name (e.g. `relaycoder`).
5. Copy the key starting with `csk-...`.

**Free tier (verify on dashboard for current numbers)**:
- Model `llama-3.3-70b`: ~30 RPM, ~14k TPM, ~1M tokens/day
- Model `llama-4-scout-17b-16e-instruct`: similar
- Smaller models have higher quotas

**Add to `.env`**:
```bash
CEREBRAS_API_KEY=csk-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
```

---

## 2. SambaNova (priority 8)

**Why use it**: Llama-70B + Llama-405B + DeepSeek-R1 + Qwen2.5-Coder-32B on one account. Fast, generous free tier.

**Signup steps**:
1. Go to **https://cloud.sambanova.ai/**
2. Click **Get Started** → sign up with email or Google.
3. After verification → **API** section in the dashboard.
4. Click **Create New Key**.
5. Copy the key (long opaque string).

**Free tier (typical, verify on dashboard)**:
- 10 RPM for most models
- Monthly token cap per model tier
- DeepSeek-R1 may be in a separate tier — check pricing page

**Add to `.env`**:
```bash
SAMBANOVA_API_KEY=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
```

---

## 3. GitHub Models (priority 9)

**Why use it**: One PAT unlocks GPT-4o, Llama-405B, Mistral-Large, Phi, Cohere Command-R+. Daily quota scales with your GitHub Copilot tier.

**Signup steps**:
1. You need a **GitHub account** (you almost certainly already have one).
2. Go to **https://github.com/settings/tokens**
3. Click **Generate new token (classic)**.
4. Name: `relaycoder-models`. Expiry: 90 days (or longer).
5. **Scopes**: leave ALL UNCHECKED — GitHub Models needs **no scopes**.
6. Click **Generate token**.
7. Copy the token starting with `ghp_...`.
8. Visit **https://github.com/marketplace/models** to confirm access works.

**Free tier**:
- Free GitHub account: low daily quota (typically 50 requests/day per model)
- Copilot Pro: higher quota
- Copilot Pro+: highest quota
- All tiers count against a single daily bucket shared across models

**Add to `.env`**:
```bash
GITHUB_TOKEN=ghp_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
```

---

## 4. Hugging Face (priority 10)

**Why use it**: Access to many community fine-tunes and reasoning distills (DeepSeek-R1-Distill-Qwen-32B). Useful as deep fallback.

**Signup steps**:
1. Go to **https://huggingface.co/join** and create an account (free).
2. After login → **Settings** → **Access Tokens** (https://huggingface.co/settings/tokens).
3. Click **Create new token**.
4. Type: **Read** (no other scopes needed for inference).
5. Name: `relaycoder`.
6. Click **Create token**.
7. Copy the token starting with `hf_...`.

**Free tier**:
- Rate-limited per token; varies by model demand
- Monthly cap — get warnings before hitting it
- Some models go to "warm" backends (faster), others to "cold" (slow first request)

**Add to `.env`**:
```bash
HF_TOKEN=hf_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
```

---

## 5. Ollama — Local (priority 20, no key needed)

**Why use it**: ZERO quota, ZERO rate limits, fully offline. Best fallback when every cloud provider is down or rate-limited.

**Setup steps** (one-time):
1. Install Ollama:
   ```bash
   brew install ollama
   # or, on Linux:
   curl -fsSL https://ollama.com/install.sh | sh
   ```
2. Start the daemon:
   ```bash
   ollama serve &
   ```
3. Pull at least one model (sizes are downloaded once):
   ```bash
   ollama pull qwen2.5-coder:7b      # ~4 GB — solid coder
   ollama pull llama3.1:8b           # ~5 GB — general purpose
   ```
   See `OLLAMA_LOCAL.md` for model recommendations by hardware.
4. Verify:
   ```bash
   curl http://localhost:11434/v1/chat/completions \
     -H "Content-Type: application/json" \
     -d '{"model":"qwen2.5-coder:7b","messages":[{"role":"user","content":"hi"}]}'
   ```

**Add to `.env`** (this is what tells RelayCoder to register Ollama at all):
```bash
OLLAMA_BASE_URL=http://localhost:11434/v1
```

---

## After Adding Keys

Run the smoke test:
```bash
cd /Users/user1/agentic_system
PYTHONPATH=. python3 free_providers_guide/smoke_test.py
```

Each configured provider will show `✅` or `❌ <reason>`. Fix any reds before relying on them.

Then confirm RelayCoder sees them:
```bash
PYTHONPATH=. python3 -c "from relaycoder.main import cli; cli(['providers'])"
```

You should see a table with all the providers that have keys, their status, and request/error counters.
