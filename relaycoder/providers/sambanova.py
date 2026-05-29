"""
SambaNova Cloud LLM provider.

SambaNova runs Llama, DeepSeek, and Qwen models on their RDU hardware.
OpenAI-compatible chat completions endpoint.

Free tier (as of 2026): ~10 RPM, capped daily, multiple model tiers.
Signup: https://cloud.sambanova.ai/
"""

from __future__ import annotations

from relaycoder.providers.openai_compat import OpenAICompatProvider
from relaycoder.utils.logger import get_logger

logger = get_logger("provider.sambanova")


class SambaNovaProvider(OpenAICompatProvider):
    """
    SambaNova Cloud — fast inference on RDU hardware.

    Best for:
    - Debugger, Reviewer (cheap, fast)
    - Reasoning tasks via DeepSeek-R1
    - Fallback when Groq + Cerebras are exhausted
    """

    # Models confirmed on this account via /v1/models probe.
    # Probe yours with:  curl -H "Authorization: Bearer $KEY" https://api.sambanova.ai/v1/models
    SAMBANOVA_MODELS = [
        # Code-capable
        "DeepSeek-V3.2",
        "DeepSeek-V3.1",
        "Llama-4-Maverick-17B-128E-Instruct",
        "Meta-Llama-3.3-70B-Instruct",
        # Newer / specialty
        "MiniMax-M2.7",
        "gpt-oss-120b",
        # Smaller / cheaper
        "gemma-4-31B-it",
        "gemma-3-12b-it",
    ]

    # Context windows confirmed via live API responses (free tier).
    # DeepSeek models are 32k on free tier despite spec claims of 65k.
    CONTEXT_WINDOWS = {
        "DeepSeek-V3.2": 32_768,
        "DeepSeek-V3.1": 32_768,
        "Llama-4-Maverick-17B-128E-Instruct": 131_072,
        "Meta-Llama-3.3-70B-Instruct": 131_072,
        "MiniMax-M2.7": 131_072,
        "gpt-oss-120b": 131_072,
        "gemma-4-31B-it": 131_072,
        "gemma-3-12b-it": 131_072,
    }

    ROLE_SCORES = {
        "coder": 90,           # Qwen2.5-Coder is strong
        "debugger": 85,
        "reviewer": 80,
        "planner": 80,         # DeepSeek-R1 reasoning
        "triage": 75,
        "summary": 70,
    }

    def __init__(
        self,
        api_key: str,
        max_retries: int = 3,
        retry_delay: float = 1.5,
    ):
        super().__init__(
            api_key=api_key,
            base_url="https://api.sambanova.ai/v1",
            provider_name="sambanova",
            provider_display_name="SambaNova",
            supported_models=self.SAMBANOVA_MODELS,
            model_prefix="",
            max_retries=max_retries,
            retry_delay=retry_delay,
        )
        logger.info("sambanova_init", models=len(self.SAMBANOVA_MODELS))

    def supports_model(self, model: str) -> bool:
        return model in self.SAMBANOVA_MODELS

    def get_available_models(self) -> list[str]:
        return list(self.SAMBANOVA_MODELS)

    def get_role_score(self, role: str) -> int:
        return self.ROLE_SCORES.get(role, 30)

    def get_context_window(self, model: str) -> int:
        return self.CONTEXT_WINDOWS.get(model, 16_384)
