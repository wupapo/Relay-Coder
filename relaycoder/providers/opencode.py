"""
OpenCode / MiniMax provider.

Provides direct access to MiniMax M2.5 models via the MiniMax
OpenAI-compatible API. Also supports routing MiniMax models
through OpenRouter using the correct :free suffix format.
"""

from __future__ import annotations

from typing import Optional

from relaycoder.providers.openai_compat import OpenAICompatProvider
from relaycoder.utils.logger import get_logger

logger = get_logger("provider.opencode")


class OpenCodeProvider(OpenAICompatProvider):
    """
    MiniMax API provider (OpenCode).

    Uses MiniMax's OpenAI-compatible endpoint directly.
    International base URL: https://api.minimax.io/v1
    China base URL: https://api.minimaxi.com/v1

    Model name mapping:
      minimax/minimax-m2.5:free  → MiniMax-M2.5  (via OpenRouter)
      minimax/minimax-m2.5-free  → MiniMax-M2.5  (direct API)
      minimax/minimax-m2.5       → MiniMax-M2.5  (direct API)
    """

    # Models recognised by this provider
    OPENCODE_MODELS = [
        "minimax/minimax-m2.5:free",
        "minimax/minimax-m2.5-free",
        "minimax/minimax-m2.5",
    ]

    # Map RelayCoder model IDs → MiniMax native API model name
    _MODEL_MAP: dict[str, str] = {
        "minimax/minimax-m2.5:free":  "MiniMax-M2.5",
        "minimax/minimax-m2.5-free":  "MiniMax-M2.5",
        "minimax/minimax-m2.5":       "MiniMax-M2.5",
    }

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.minimax.io/v1",
        max_retries: int = 3,
        retry_delay: float = 2.0,
    ):
        super().__init__(
            api_key=api_key,
            base_url=base_url,
            provider_name="opencode",
            provider_display_name="OpenCode (MiniMax)",
            supported_models=self.OPENCODE_MODELS,
            model_prefix="minimax/",
            max_retries=max_retries,
            retry_delay=retry_delay,
        )
        logger.info("opencode_init", base_url=base_url)

    def _strip_model_prefix(self, model: str) -> str:
        """Map RelayCoder model ID → MiniMax native model name."""
        return self._MODEL_MAP.get(model, super()._strip_model_prefix(model))

    def supports_model(self, model: str) -> bool:
        """Accept any MiniMax/minimax prefixed model."""
        return model in self.OPENCODE_MODELS or model.startswith("minimax/")

    def get_available_models(self) -> list[str]:
        return list(self.OPENCODE_MODELS)
