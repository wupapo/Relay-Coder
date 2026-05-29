# Ollama — Fully Local, Zero Quota

Ollama runs LLMs on your own hardware. No API keys, no rate limits, no internet required after pulling models. This is the most reliable fallback when every cloud provider is broken or throttled.

---

## 1. Install

### macOS
```bash
brew install ollama
```

### Linux
```bash
curl -fsSL https://ollama.com/install.sh | sh
```

### Windows
Download installer at https://ollama.com/download

Verify install:
```bash
ollama --version
```

---

## 2. Start the Daemon

```bash
ollama serve &
```

This starts a local server on port 11434. To keep it running after you close the terminal:

### macOS (LaunchAgent)
```bash
brew services start ollama
```

### Linux (systemd)
The installer typically creates `/etc/systemd/system/ollama.service`:
```bash
sudo systemctl enable --now ollama
```

Verify the daemon is reachable:
```bash
curl http://localhost:11434/api/tags
# expected: {"models":[]}  (empty until you pull one)
```

---

## 3. Pull Models

Models are downloaded once and persist in `~/.ollama/models/`. Pick based on your RAM:

### 8 GB RAM (entry-level)
```bash
ollama pull qwen2.5-coder:7b      # ~4 GB, solid coder
ollama pull llama3.1:8b           # ~5 GB, general purpose
ollama pull phi3.5                # ~2 GB, very cheap reviewer
```

### 16 GB RAM (recommended)
```bash
ollama pull qwen2.5-coder:7b      # coder
ollama pull llama3.1:8b           # planner
ollama pull deepseek-r1:14b       # reasoning / debugger
ollama pull phi3.5                # cheap reviewer
```

### 32+ GB RAM (best quality)
```bash
ollama pull qwen2.5-coder:32b     # ~20 GB, best free coder
ollama pull llama3.1:70b          # ~40 GB, premium planner
ollama pull deepseek-r1:14b       # reasoning
ollama pull mixtral:8x7b          # general
```

### Apple Silicon notes
- M-series GPUs accelerate via Metal. 7B-class models run at ~30 tok/s on M1; 70B at ~5 tok/s on M2 Max.
- Intel Macs fall back to CPU — much slower; stick to 7B-class models.

### Linux GPU notes
- NVIDIA GPUs auto-accelerate (CUDA).
- Verify GPU usage during inference: `nvidia-smi`.

---

## 4. Configure RelayCoder for Ollama

Add to `.env`:
```bash
OLLAMA_BASE_URL=http://localhost:11434/v1
```

That single env var registers Ollama in RelayCoder at priority 20. No API key needed.

Then force-route the agents to Ollama models you've pulled:
```bash
# Pick from `ollama list` output
ROUTING_PLANNER=llama3.1:8b
ROUTING_CODER=qwen2.5-coder:7b
ROUTING_DEBUGGER=deepseek-r1:14b
ROUTING_REVIEWER=phi3.5

# Optional: set defaults too
DEFAULT_MODEL=qwen2.5-coder:7b
FALLBACK_MODEL=llama3.1:8b
BUDGET_MODEL=phi3.5
```

---

## 5. Verify Integration

```bash
cd /Users/user1/agentic_system

# 1. Smoke test
PYTHONPATH=. python3 free_providers_guide/smoke_test.py
# Should include: "ollama          : ✅ ok"

# 2. CLI providers panel
PYTHONPATH=. python3 -c "from relaycoder.main import cli; cli(['providers'])"
# Should list "Ollama (local)" with HEALTHY status

# 3. Quick test task
PYTHONPATH=. python3 -c "from relaycoder.main import cli; cli([
  'run', 'write a Python function that adds two numbers',
  '--session', 'ollama-test',
  '--model', 'qwen2.5-coder:7b'
])"
```

---

## 6. Hybrid Mode — Ollama as Fallback Only

If you want to use cloud providers when available and fall through to Ollama only on failure:

```bash
# Keep cloud keys
GROQ_API_KEY=...
CEREBRAS_API_KEY=...
GEMINI_API_KEY=...

# Enable Ollama too (priority 20, lower than all cloud)
OLLAMA_BASE_URL=http://localhost:11434/v1

# Don't set ROUTING_* — let ModelRouter pick cloud first, fall through to Ollama
```

When every cloud provider is rate-limited/dead, RelayCoder will reach priority 20 and use whichever Ollama model matches the role. (Note: ModelRouter may not know to route a "best for coder" request to your local `qwen2.5-coder:7b` — for guaranteed Ollama use, set `ROUTING_*`.)

---

## 7. Resource Management

### Check what's loaded
```bash
ollama ps
```
Models stay in RAM for ~5 minutes after last use, then unload automatically.

### Force unload
```bash
ollama stop <model>
```

### List all pulled models + sizes
```bash
ollama list
```

### Remove a model
```bash
ollama rm <model>
```

### Disk space
```bash
du -sh ~/.ollama/models
```

---

## 8. Performance Tuning

### Limit context window (if running out of RAM)
Create a `Modelfile`:
```
FROM qwen2.5-coder:7b
PARAMETER num_ctx 4096
```
Then build:
```bash
ollama create qwen2.5-coder:7b-4k -f Modelfile
```
Use `qwen2.5-coder:7b-4k` in `.env` instead of the full-context version.

### Parallel requests
Ollama serves one request at a time per model. For parallel multi-agent runs:
```bash
# In ~/.ollama/config or as env var:
OLLAMA_NUM_PARALLEL=2
```

### GPU memory pressure
If you see "model requires more memory":
- Use a smaller model (7B instead of 32B).
- Reduce `num_ctx`.
- Quit other GPU-using apps (browsers, video editors).

---

## 9. When NOT to Use Ollama

- **Premium quality required**: GPT-4o / Claude Opus / Gemini Pro outperform any 7-14B local model.
- **Heavy reasoning needed**: DeepSeek-R1 hosted is faster and longer-context than local distills.
- **Low-RAM machine**: <8 GB RAM = stick with `phi3.5` or `tinyllama` only.
- **No GPU + Intel CPU**: too slow to be useful for multi-step tasks.

---

## 10. Troubleshooting

| Symptom | Fix |
|---------|-----|
| `Connection refused` | Run `ollama serve`; check `lsof -i :11434` |
| `model not found` | `ollama pull <model>` first |
| Very slow (~1 tok/s) | Not using GPU; check `nvidia-smi` (Linux) or activity monitor (macOS) |
| Out of memory crash | Use smaller model or smaller `num_ctx` |
| Daemon won't start | Port conflict — `lsof -i :11434`, kill conflicting process |
| Different model output than cloud | Expected — 7-14B models are weaker than 70B+ cloud models |

---

## 11. Switching Back to Cloud

Just remove `OLLAMA_BASE_URL` from `.env` (or set it empty). RelayCoder won't register Ollama on next start. You can leave the daemon running — it's just idle.

---

## 12. Two-Line Summary

```bash
brew install ollama && ollama serve & ollama pull qwen2.5-coder:7b
echo "OLLAMA_BASE_URL=http://localhost:11434/v1" >> .env
```

That's the entire setup. You now have unlimited offline LLM access.
