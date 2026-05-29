"""
Cohere Command provider.

Optimized for context compression, state summaries, engineering memory
extraction, structured output, and multi-step tool workflows.

Role suitability: memory compression, summaries, structured output.
"""

from __future__ import annotations

from typing import Any, Optional

import httpx

from relaycoder.config import ModelConfig
from relaycoder.core.state import CompletionResult, TokenUsageSnapshot
from relaycoder.providers.openai_compat import OpenAICompatProvider
from relaycoder.utils.logger import get_logger

logger = get_logger("provider.cohere")


class CohereProvider(OpenAICompatProvider):
    """
    Cohere Command provider for context compression and structured output.

    Best for:
    - Context compression
    - State summaries
    - Engineering memory extraction
    - Structured output
    - Multi-step tool workflows
    """

    COHERE_MODELS = [
        "command-a-03-2025",
        "command-r-plus-08-2024",
        "command-r-08-2024",
        "command-r7b-12-2024",
    ]

    CONTEXT_WINDOWS = {
        "command-a-03-2025": 256_000,
        "command-r-plus-08-2024": 128_000,
        "command-r-08-2024": 128_000,
        "command-r7b-12-2024": 128_000,
    }

    ROLE_SCORES = {
        "summary": 95,
        "reviewer": 70,
        "planner": 60,
        "coder": 45,
        "debugger": 50,
        "triage": 55,
    }

    def __init__(
        self,
        api_key: str,
        max_retries: int = 3,
        retry_delay: float = 2.0,
    ):
        super().__init__(
            api_key=api_key,
            base_url="https://api.cohere.com/v2",
            provider_name="cohere",
            provider_display_name="Cohere",
            supported_models=self.COHERE_MODELS,
            model_prefix="",
            max_retries=max_retries,
            retry_delay=retry_delay,
        )
        self.completions_path = "/chat"
        logger.info("cohere_init", models=len(self.COHERE_MODELS))

    def _build_headers(self) -> dict[str, str]:
        """Cohere uses Bearer auth like OpenAI but also accepts a custom header."""
        return {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }

    def _parse_response(self, data: dict[str, Any], model: str) -> CompletionResult:
        """
        Cohere v2 chat endpoint returns a different shape than OpenAI:

            {
              "id": "...",
              "finish_reason": "COMPLETE",
              "message": {
                "role": "assistant",
                "content": [{"type": "text", "text": "..."}]   # list of typed parts
              },
              "usage": {
                "tokens": {"input_tokens": 12, "output_tokens": 34},
                "billed_units": {"input_tokens": 12, "output_tokens": 34}
              }
            }

        The inherited OpenAI parser reads `choices[0].message.content` and
        fails with "No choices" (KI-013). This override handles Cohere's shape.
        """
        message = data.get("message")
        if not message:
            # Defensive fallback — some Cohere endpoints may serve OpenAI shape
            return super()._parse_response(data, model)

        # Concatenate all "text" content parts (Cohere may emit multiple)
        content_parts = message.get("content", [])
        if isinstance(content_parts, str):
            text = content_parts
        elif isinstance(content_parts, list):
            text = "".join(
                p.get("text", "") for p in content_parts
                if isinstance(p, dict) and p.get("type") == "text"
            )
        else:
            text = ""

        # Cohere v2 usage shape: prefer `tokens` over `billed_units`
        usage = data.get("usage", {}) or {}
        tok = usage.get("tokens") or usage.get("billed_units") or {}
        prompt_tokens = int(tok.get("input_tokens", 0) or 0)
        completion_tokens = int(tok.get("output_tokens", 0) or 0)
        total_tokens = prompt_tokens + completion_tokens

        token_usage = TokenUsageSnapshot(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            estimated_cost=0.0,
            model=model,
            context_window=ModelConfig.get_context_window(model),
        )

        return CompletionResult(
            content=text,
            model=model,
            finish_reason=str(data.get("finish_reason", "")).lower(),
            token_usage=token_usage,
            raw_response=data,
            success=bool(text.strip()),
        )

    def supports_model(self, model: str) -> bool:
        return model in self.COHERE_MODELS

    def get_available_models(self) -> list[str]:
        return list(self.COHERE_MODELS)

    def get_role_score(self, role: str) -> int:
        return self.ROLE_SCORES.get(role, 30)

    def get_context_window(self, model: str) -> int:
        return self.CONTEXT_WINDOWS.get(model, 128_000)
