"""
Google AI Studio / Gemini provider.

Large-context planning, architecture review, and complex reasoning.
Uses Google's OpenAI-compatible endpoint for Gemini models.

Role suitability: planning, repo-wide analysis, architecture review.
"""

from __future__ import annotations

from typing import Optional

from relaycoder.providers.openai_compat import OpenAICompatProvider
from relaycoder.utils.logger import get_logger

logger = get_logger("provider.gemini")


class GeminiProvider(OpenAICompatProvider):
    """
    Google Gemini provider via AI Studio's OpenAI-compatible API.

    Best for:
    - Large-context planning
    - Repo-wide analysis
    - Architecture review
    - Complex reasoning with broad workspace awareness
    """

    GEMINI_MODELS = [
        "gemini-2.5-pro",
        "gemini-2.5-flash-lite",
        "gemini-2.5-flash",
        "gemini-2.0-flash",
    ]

    CONTEXT_WINDOWS = {
        "gemini-2.5-pro": 1_000_000,
        "gemini-2.5-flash-lite": 1_000_000,
        "gemini-2.5-flash": 1_000_000,
        "gemini-2.0-flash": 1_000_000,
    }

    ROLE_SCORES = {
        "planner": 95,
        "reviewer": 85,
        "coder": 60,
        "debugger": 65,
        "triage": 50,
        "summary": 70,
    }

    def __init__(
        self,
        api_key: str,
        max_retries: int = 3,
        retry_delay: float = 2.0,
    ):
        super().__init__(
            api_key=api_key,
            base_url="https://generativelanguage.googleapis.com/v1beta/openai",
            provider_name="gemini",
            provider_display_name="Google Gemini",
            supported_models=self.GEMINI_MODELS,
            model_prefix="",  # Gemini uses bare model names
            max_retries=max_retries,
            retry_delay=retry_delay,
        )
        logger.info("gemini_init", models=len(self.GEMINI_MODELS))

    def supports_model(self, model: str) -> bool:
        return model in self.GEMINI_MODELS

    def get_available_models(self) -> list[str]:
        return list(self.GEMINI_MODELS)

    def get_role_score(self, role: str) -> int:
        return self.ROLE_SCORES.get(role, 40)

    def get_context_window(self, model: str) -> int:
        return self.CONTEXT_WINDOWS.get(model, 1_000_000)
