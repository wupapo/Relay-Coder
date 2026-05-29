"""
Mistral / Codestral provider.

Optimized for code generation, patch writing, and fill-in-the-middle editing.
Uses Mistral's codestral endpoint for focused implementation work.

Role suitability: code generation, patch writing, FIM editing.
"""

from __future__ import annotations

from typing import Optional

from relaycoder.providers.openai_compat import OpenAICompatProvider
from relaycoder.utils.logger import get_logger

logger = get_logger("provider.mistral")


class MistralProvider(OpenAICompatProvider):
    """
    Mistral Codestral provider for code-focused tasks.

    Best for:
    - Code generation
    - Patch writing (SEARCH/REPLACE)
    - Fill-in-the-middle editing
    - Focused implementation work
    """

    MISTRAL_MODELS = [
        "codestral-latest",
        "codestral-2508",
        "mistral-large-latest",
    ]

    CONTEXT_WINDOWS = {
        "codestral-latest": 256_000,
        "codestral-2508": 256_000,
        "mistral-large-latest": 128_000,
    }

    ROLE_SCORES = {
        "coder": 95,
        "debugger": 80,
        "reviewer": 55,
        "planner": 50,
        "triage": 40,
        "summary": 35,
    }

    def __init__(
        self,
        api_key: str,
        max_retries: int = 3,
        retry_delay: float = 2.0,
    ):
        super().__init__(
            api_key=api_key,
            base_url="https://codestral.mistral.ai/v1",
            provider_name="mistral",
            provider_display_name="Mistral Codestral",
            supported_models=self.MISTRAL_MODELS,
            model_prefix="",
            max_retries=max_retries,
            retry_delay=retry_delay,
        )
        logger.info("mistral_init", models=len(self.MISTRAL_MODELS))

    def supports_model(self, model: str) -> bool:
        return model in self.MISTRAL_MODELS

    def get_available_models(self) -> list[str]:
        return list(self.MISTRAL_MODELS)

    def get_role_score(self, role: str) -> int:
        return self.ROLE_SCORES.get(role, 30)

    def get_context_window(self, model: str) -> int:
        return self.CONTEXT_WINDOWS.get(model, 256_000)
