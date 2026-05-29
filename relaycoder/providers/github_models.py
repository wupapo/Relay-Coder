"""
GitHub Models LLM provider.

GitHub-hosted inference for many models (GPT-4o, Llama, Mistral, Phi, Cohere
Command, etc.) authenticated with a GitHub Personal Access Token.
OpenAI-compatible chat completions endpoint via Azure.

Free tier (as of 2026): daily quota based on your GitHub Copilot tier
(Free / Pro / Pro+); typically 50-200 requests/day on Free.
Signup: https://github.com/marketplace/models
Get a PAT: https://github.com/settings/tokens (no scopes needed for Models)
"""

from __future__ import annotations

from relaycoder.providers.openai_compat import OpenAICompatProvider
from relaycoder.utils.logger import get_logger

logger = get_logger("provider.github_models")


class GitHubModelsProvider(OpenAICompatProvider):
    """
    GitHub Models — proxy access to many models via Azure-hosted inference.

    Uses a GitHub PAT (Personal Access Token) for auth — same token works
    for all models. Daily quotas apply per token tier.

    Best for:
    - Premium-quality fallback (GPT-4o, Llama-405B accessible for free)
    - Reviewer (Cohere Command R+ structured output)
    - Mixed-vendor experimentation without managing N keys
    """

    # Models confirmed via /models probe on this account.
    # Other GitHub Models entries (Cohere/Phi/Mistral/AI21) require a different
    # endpoint or higher tier and will 404 on this token.
    GITHUB_MODELS_MODELS = [
        "gpt-4o",
        "gpt-4o-mini",
        "Meta-Llama-3.1-405B-Instruct",
        "Meta-Llama-3.1-8B-Instruct",
    ]

    CONTEXT_WINDOWS = {
        "gpt-4o": 128_000,
        "gpt-4o-mini": 128_000,
        "o1-mini": 128_000,
        "Meta-Llama-3.1-70B-Instruct": 128_000,
        "Meta-Llama-3.1-405B-Instruct": 128_000,
        "Meta-Llama-3.1-8B-Instruct": 128_000,
        "Llama-3.3-70B-Instruct": 128_000,
        "Mistral-large": 128_000,
        "Mistral-large-2407": 128_000,
        "Mistral-Nemo": 128_000,
        "Ministral-3B": 128_000,
        "Phi-3.5-MoE-instruct": 128_000,
        "Phi-3.5-mini-instruct": 128_000,
        "Phi-3-medium-128k-instruct": 128_000,
        "Cohere-command-r-plus": 128_000,
        "Cohere-command-r-08-2024": 128_000,
        "AI21-Jamba-1.5-Large": 256_000,
    }

    ROLE_SCORES = {
        "planner": 85,    # Llama-405B + GPT-4o are strong
        "coder": 80,
        "reviewer": 90,   # Cohere Command-R+ for structured output
        "debugger": 70,
        "triage": 65,
        "summary": 75,
    }

    def __init__(
        self,
        api_key: str,            # actually a GitHub PAT
        max_retries: int = 3,
        retry_delay: float = 2.0,
    ):
        super().__init__(
            api_key=api_key,
            base_url="https://models.inference.ai.azure.com",
            provider_name="github_models",
            provider_display_name="GitHub Models",
            supported_models=self.GITHUB_MODELS_MODELS,
            model_prefix="",
            max_retries=max_retries,
            retry_delay=retry_delay,
        )
        logger.info("github_models_init", models=len(self.GITHUB_MODELS_MODELS))

    def supports_model(self, model: str) -> bool:
        return model in self.GITHUB_MODELS_MODELS

    def get_available_models(self) -> list[str]:
        return list(self.GITHUB_MODELS_MODELS)

    def get_role_score(self, role: str) -> int:
        return self.ROLE_SCORES.get(role, 30)

    def get_context_window(self, model: str) -> int:
        return self.CONTEXT_WINDOWS.get(model, 128_000)
