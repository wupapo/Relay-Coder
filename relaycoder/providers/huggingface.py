"""
Hugging Face Inference LLM provider.

Hugging Face's unified inference router (OpenAI-compatible) — proxies
to many open models on serverless or partner backends.

Free tier (as of 2026): rate-limited per HF account, monthly request cap.
Signup: https://huggingface.co/
Get a token: https://huggingface.co/settings/tokens (Read access is enough)
"""

from __future__ import annotations

from relaycoder.providers.openai_compat import OpenAICompatProvider
from relaycoder.utils.logger import get_logger

logger = get_logger("provider.huggingface")


class HuggingFaceProvider(OpenAICompatProvider):
    """
    Hugging Face Inference — OpenAI-compatible router for open models.

    Uses HF's `router.huggingface.co/v1` unified endpoint which dispatches
    to whichever backend (HF serverless, Together, Fireworks, etc.) serves
    the requested model.

    Best for:
    - Fallback Coder via Qwen2.5-Coder
    - Fallback Planner via Llama 3.3 70B
    - Access to community fine-tunes
    """

    HF_MODELS = [
        "meta-llama/Llama-3.3-70B-Instruct",
        "meta-llama/Meta-Llama-3.1-70B-Instruct",
        "meta-llama/Meta-Llama-3.1-8B-Instruct",
        "Qwen/Qwen2.5-Coder-32B-Instruct",
        "Qwen/Qwen2.5-72B-Instruct",
        "mistralai/Mistral-Nemo-Instruct-2407",
        "mistralai/Mixtral-8x7B-Instruct-v0.1",
        "deepseek-ai/DeepSeek-R1-Distill-Qwen-32B",
        "microsoft/Phi-3.5-mini-instruct",
    ]

    CONTEXT_WINDOWS = {
        "meta-llama/Llama-3.3-70B-Instruct": 128_000,
        "meta-llama/Meta-Llama-3.1-70B-Instruct": 128_000,
        "meta-llama/Meta-Llama-3.1-8B-Instruct": 128_000,
        "Qwen/Qwen2.5-Coder-32B-Instruct": 32_768,
        "Qwen/Qwen2.5-72B-Instruct": 32_768,
        "mistralai/Mistral-Nemo-Instruct-2407": 128_000,
        "mistralai/Mixtral-8x7B-Instruct-v0.1": 32_768,
        "deepseek-ai/DeepSeek-R1-Distill-Qwen-32B": 32_768,
        "microsoft/Phi-3.5-mini-instruct": 128_000,
    }

    ROLE_SCORES = {
        "coder": 80,        # Qwen2.5-Coder
        "planner": 70,
        "debugger": 65,
        "reviewer": 60,
        "summary": 55,
        "triage": 50,
    }

    def __init__(
        self,
        api_key: str,
        max_retries: int = 3,
        retry_delay: float = 2.0,
    ):
        super().__init__(
            api_key=api_key,
            base_url="https://router.huggingface.co/v1",
            provider_name="huggingface",
            provider_display_name="Hugging Face",
            supported_models=self.HF_MODELS,
            model_prefix="",
            max_retries=max_retries,
            retry_delay=retry_delay,
        )
        logger.info("huggingface_init", models=len(self.HF_MODELS))

    def supports_model(self, model: str) -> bool:
        return model in self.HF_MODELS

    def get_available_models(self) -> list[str]:
        return list(self.HF_MODELS)

    def get_role_score(self, role: str) -> int:
        return self.ROLE_SCORES.get(role, 30)

    def get_context_window(self, model: str) -> int:
        return self.CONTEXT_WINDOWS.get(model, 32_768)
