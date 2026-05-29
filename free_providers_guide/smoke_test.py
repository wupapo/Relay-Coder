#!/usr/bin/env python3
"""
Smoke test for all configured RelayCoder providers.

Pings each provider with a tiny "reply with OK" prompt (~8 tokens). Reports
✅ ok / ❌ <reason> per provider. Does NOT use meaningful free-tier quota.

Usage:
    cd /Users/user1/agentic_system
    PYTHONPATH=. python3 free_providers_guide/smoke_test.py

Add API keys to .env first. Providers with empty keys are skipped silently.
"""

from __future__ import annotations

import asyncio
import sys
from typing import Optional

# Ensure the project root is on the Python path even if run directly.
import pathlib
ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from relaycoder.config import get_settings


# ── Ping definitions ────────────────────────────────────────────────────────
# (name, lazy provider factory, model to test)
# The factory returns (provider_instance, model_name) or None to skip.

def _f_groq(s):
    if not s.groq_api_key.strip():
        return None
    from relaycoder.providers.groq import GroqProvider
    return GroqProvider(api_key=s.groq_api_key), "llama-3.1-8b-instant"

def _f_gemini(s):
    if not s.gemini_api_key.strip():
        return None
    from relaycoder.providers.gemini import GeminiProvider
    return GeminiProvider(api_key=s.gemini_api_key), "gemini-2.5-flash-lite"

def _f_mistral(s):
    if not s.mistral_api_key.strip():
        return None
    from relaycoder.providers.mistral import MistralProvider
    return MistralProvider(api_key=s.mistral_api_key), "codestral-latest"

def _f_cohere(s):
    if not s.cohere_api_key.strip():
        return None
    from relaycoder.providers.cohere import CohereProvider
    return CohereProvider(api_key=s.cohere_api_key), "command-r-08-2024"

def _f_cerebras(s):
    if not s.cerebras_api_key.strip():
        return None
    from relaycoder.providers.cerebras import CerebrasProvider
    # gpt-oss-120b is on the Cerebras free tier; llama-3.3-70b requires upgrade
    return CerebrasProvider(api_key=s.cerebras_api_key), "gpt-oss-120b"

def _f_sambanova(s):
    if not s.sambanova_api_key.strip():
        return None
    from relaycoder.providers.sambanova import SambaNovaProvider
    return SambaNovaProvider(api_key=s.sambanova_api_key), "Meta-Llama-3.3-70B-Instruct"

def _f_github_models(s):
    if not s.github_token.strip():
        return None
    from relaycoder.providers.github_models import GitHubModelsProvider
    return GitHubModelsProvider(api_key=s.github_token), "gpt-4o-mini"

def _f_huggingface(s):
    if not s.hf_token.strip():
        return None
    from relaycoder.providers.huggingface import HuggingFaceProvider
    return HuggingFaceProvider(api_key=s.hf_token), "meta-llama/Meta-Llama-3.1-8B-Instruct"

def _f_ollama(s):
    if not s.ollama_base_url.strip():
        return None
    from relaycoder.providers.ollama import OllamaProvider
    # Use a small model by default; user must have pulled it
    return OllamaProvider(base_url=s.ollama_base_url), "llama3.1"

def _f_openrouter(s):
    if not s.openrouter_api_keys:
        return None
    from relaycoder.providers.openrouter import OpenRouterProvider
    return (
        OpenRouterProvider(
            api_keys=s.openrouter_api_keys,
            base_url=s.openrouter_base_url,
            app_name=s.openrouter_app_name,
            fallback_models=[],
        ),
        "meta-llama/llama-3.3-70b-instruct:free",
    )

def _f_opencode(s):
    if not s.opencode_api_key.strip():
        return None
    from relaycoder.providers.opencode import OpenCodeProvider
    return OpenCodeProvider(api_key=s.opencode_api_key, base_url=s.opencode_base_url), \
        "minimax/minimax-m2.5:free"

def _f_anthropic(s):
    if not s.anthropic_api_key.strip():
        return None
    from relaycoder.providers.anthropic import AnthropicProvider
    return AnthropicProvider(
        api_key=s.anthropic_api_key,
        base_url=s.anthropic_base_url,
    ), "claude-3-5-haiku-20241022"


PROVIDER_FACTORIES = [
    ("groq",          _f_groq),
    ("gemini",        _f_gemini),
    ("mistral",       _f_mistral),
    ("cohere",        _f_cohere),
    ("cerebras",      _f_cerebras),
    ("sambanova",     _f_sambanova),
    ("github_models", _f_github_models),
    ("huggingface",   _f_huggingface),
    ("ollama",        _f_ollama),
    ("anthropic",     _f_anthropic),
    ("openrouter",    _f_openrouter),
    ("opencode",      _f_opencode),
]


# ── Test runner ─────────────────────────────────────────────────────────────

async def ping(name: str, provider, model: str) -> str:
    try:
        result = await provider.complete(
            messages=[{"role": "user", "content": "Reply with just the word OK."}],
            model=model,
            max_tokens=8,
            temperature=0.0,
        )
        try:
            await provider.close()
        except Exception:
            pass

        if result.success:
            preview = (result.content or "").strip()[:30] or "(empty)"
            tokens = result.token_usage.total_tokens if result.token_usage else 0
            return f"✅ ok    | model={model:48} tokens={tokens:3}  reply={preview!r}"
        else:
            return f"❌ FAIL  | model={model:48}  error={result.error}"
    except Exception as e:
        return f"❌ CRASH | model={model:48}  exception={type(e).__name__}: {str(e)[:80]}"


async def main():
    print("=" * 100)
    print("RelayCoder Provider Smoke Test")
    print("=" * 100)
    settings = get_settings()

    configured = []
    for name, factory in PROVIDER_FACTORIES:
        bundle = factory(settings)
        if bundle is None:
            continue
        provider, model = bundle
        configured.append((name, provider, model))

    if not configured:
        print("\n⚠  No providers configured. Add at least one API key to .env.")
        print("   See free_providers_guide/SIGNUP_GUIDE.md")
        return

    print(f"\nTesting {len(configured)} configured provider(s)...\n")

    for name, provider, model in configured:
        line = await ping(name, provider, model)
        print(f"  {name:14} : {line}")

    print()
    print("=" * 100)
    print("Done. Any ❌ means the key/model needs attention.")
    print("See free_providers_guide/TROUBLESHOOTING.md for fixes.")
    print("=" * 100)


if __name__ == "__main__":
    asyncio.run(main())
