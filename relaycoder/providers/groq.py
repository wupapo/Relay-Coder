"""
Groq LLM provider.

Fast inference for triage, debugging, and lightweight tasks.
Uses Groq's OpenAI-compatible API on LPU hardware.

Role suitability: triage, debugging, validation, quick tool-use loops.
"""

from __future__ import annotations

from typing import Optional

from relaycoder.providers.openai_compat import OpenAICompatProvider
from relaycoder.utils.logger import get_logger

logger = get_logger("provider.groq")


class GroqProvider(OpenAICompatProvider):
    """
    Groq inference provider — ultra-low latency on LPU hardware.

    Best for:
    - Fast triage and classification
    - Lightweight debugging
    - Quick validation loops
    - Short, responsive agent turns
    """

    GROQ_MODELS = [
        "llama-3.3-70b-versatile",
        "llama-3.1-8b-instant",
        "meta-llama/llama-4-scout-17b-16e-instruct",
        "qwen/qwen3-32b",
        "llama-3.1-70b-versatile",
    ]

    CONTEXT_WINDOWS = {
        "llama-3.3-70b-versatile": 128_000,
        "llama-3.1-8b-instant": 128_000,
        "meta-llama/llama-4-scout-17b-16e-instruct": 131_072,
        "qwen/qwen3-32b": 131_072,
        "llama-3.1-70b-versatile": 128_000,
    }

    # Role suitability scores (0-100)
    ROLE_SCORES = {
        "triage": 95,
        "debugger": 85,
        "reviewer": 70,
        "coder": 60,
        "planner": 50,
        "summary": 40,
    }

    def __init__(
        self,
        api_key: str,
        max_retries: int = 3,
        retry_delay: float = 1.0,
    ):
        super().__init__(
            api_key=api_key,
            base_url="https://api.groq.com/openai/v1",
            provider_name="groq",
            provider_display_name="Groq",
            supported_models=self.GROQ_MODELS,
            model_prefix="",  # Groq uses bare model names
            max_retries=max_retries,
            retry_delay=retry_delay,
        )
        logger.info("groq_init", models=len(self.GROQ_MODELS))

    def supports_model(self, model: str) -> bool:
        """Check if this is a Groq-served model."""
        return model in self.GROQ_MODELS

    def get_available_models(self) -> list[str]:
        return list(self.GROQ_MODELS)

    def get_role_score(self, role: str) -> int:
        """Return suitability score for a given agent role."""
        return self.ROLE_SCORES.get(role, 30)

    def get_context_window(self, model: str) -> int:
        return self.CONTEXT_WINDOWS.get(model, 128_000)
