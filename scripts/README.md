# scripts/

Ad-hoc REPL/debugging scripts. Not part of the runtime.

| File | Purpose |
|------|---------|
| `debug_provider.py` | Quick test of a single provider end-to-end |
| `debug_routing.py` | Inspect `ModelRouter` decisions for an example task |

Run from the repo root:
```bash
PYTHONPATH=. /usr/local/bin/python3 scripts/debug_provider.py
PYTHONPATH=. /usr/local/bin/python3 scripts/debug_routing.py
```

For systematic provider health checks, prefer:
```bash
PYTHONPATH=. /usr/local/bin/python3 free_providers_guide/smoke_test.py 2>/dev/null
```
