"""
Cerebras Cloud LLM provider.

Cerebras runs Llama and Qwen models on their CS-3 wafer-scale chips —
typically the fastest inference on the market (>2000 tokens/sec for Llama).
OpenAI-compatible chat completions endpoint.

Free tier (as of 2026): 30 RPM, ~1M tokens/day on the `llama-3.3-70b` tier.
Signup: https://cloud.cerebras.ai/
"""

from __future__ import annotations

from relaycoder.providers.openai_compat import OpenAICompatProvider
from relaycoder.utils.logger import get_logger

logger = get_logger("provider.cerebras")


class CerebrasProvider(OpenAICompatProvider):
    """
    Cerebras Cloud — ultra-fast Llama/Qwen inference on CS-3 chips.

    Best for:
    - Debugger and Reviewer roles (latency-sensitive)
    - Quick triage / classification
    - Fallback when Groq is in cooldown
    """

    # Free-tier models confirmed on this account (probe /v1/models for yours).
    # Other models (llama-3.3-70b, llama-4-*, qwen-*) require higher tiers.
    CEREBRAS_MODELS = [
        "gpt-oss-120b",            # OpenAI's open 120B
        "zai-glm-4.7",             # Zhipu GLM 4.7
        # Higher-tier models (may 404 on free tier):
        "llama-3.3-70b",
        "llama-4-scout-17b-16e-instruct",
        "llama-4-maverick-17b-128e-instruct",
        "qwen-3-32b",
        "qwen-3-235b-a22b-instruct-2507",
    ]

    CONTEXT_WINDOWS = {
        "gpt-oss-120b": 131_072,
        "zai-glm-4.7": 128_000,
        "llama-3.3-70b": 128_000,
        "llama-4-scout-17b-16e-instruct": 131_072,
        "llama-4-maverick-17b-128e-instruct": 131_072,
        "qwen-3-32b": 131_072,
        "qwen-3-235b-a22b-instruct-2507": 131_072,
    }

    ROLE_SCORES = {
        "debugger": 95,
        "reviewer": 85,
        "triage": 90,
        "coder": 75,
        "planner": 70,
        "summary": 60,
    }

    def __init__(
        self,
        api_key: str,
        max_retries: int = 3,
        retry_delay: float = 1.0,
    ):
        super().__init__(
            api_key=api_key,
            base_url="https://api.cerebras.ai/v1",
            provider_name="cerebras",
            provider_display_name="Cerebras",
            supported_models=self.CEREBRAS_MODELS,
            model_prefix="",  # bare model names
            max_retries=max_retries,
            retry_delay=retry_delay,
        )
        logger.info("cerebras_init", models=len(self.CEREBRAS_MODELS))

    def supports_model(self, model: str) -> bool:
        return model in self.CEREBRAS_MODELS

    def get_available_models(self) -> list[str]:
        return list(self.CEREBRAS_MODELS)

    def get_role_score(self, role: str) -> int:
        return self.ROLE_SCORES.get(role, 30)

    def get_context_window(self, model: str) -> int:
        return self.CONTEXT_WINDOWS.get(model, 128_000)
