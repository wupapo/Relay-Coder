"""
Ollama (local) LLM provider.

Talks to a locally-running Ollama daemon (https://ollama.com/) via its
OpenAI-compatible endpoint. No API key, no quota, no rate limit —
constrained only by your hardware.

Setup:
    1. Install: `brew install ollama` (macOS) or `curl -fsSL https://ollama.com/install.sh | sh`
    2. Start:   `ollama serve &`
    3. Pull a model: `ollama pull qwen2.5-coder:7b`
    4. In .env:  OLLAMA_BASE_URL=http://localhost:11434/v1

Models the user must `ollama pull` before they can be used here.
"""

from __future__ import annotations

from relaycoder.providers.openai_compat import OpenAICompatProvider
from relaycoder.utils.logger import get_logger

logger = get_logger("provider.ollama")


class OllamaProvider(OpenAICompatProvider):
    """
    Local Ollama provider — runs models on your machine.

    Best for:
    - Fully offline operation
    - Avoiding all free-tier rate limits
    - Privacy-sensitive code (nothing leaves the host)

    Note: the listed models below are *suggestions*; the actual set
    available depends on what you have `ollama pull`'d. The provider
    will accept any model name and forward it to the daemon — Ollama
    will 404 if you haven't pulled it.
    """

    # Common suggestions; the user must pull whichever they want to use.
    OLLAMA_MODELS = [
        "llama3.1",
        "llama3.1:70b",
        "llama3.3",
        "qwen2.5-coder:7b",
        "qwen2.5-coder:32b",
        "qwen2.5:7b",
        "qwen2.5:14b",
        "deepseek-r1:7b",
        "deepseek-r1:14b",
        "deepseek-coder:6.7b",
        "phi3.5",
        "mistral",
        "codellama:13b",
    ]

    # Context windows are Ollama defaults — user can override with `num_ctx`
    # via Modelfile. These are approximations.
    CONTEXT_WINDOWS = {
        "llama3.1": 128_000,
        "llama3.1:70b": 128_000,
        "llama3.3": 128_000,
        "qwen2.5-coder:7b": 32_768,
        "qwen2.5-coder:32b": 32_768,
        "qwen2.5:7b": 32_768,
        "qwen2.5:14b": 32_768,
        "deepseek-r1:7b": 32_768,
        "deepseek-r1:14b": 32_768,
        "deepseek-coder:6.7b": 16_384,
        "phi3.5": 128_000,
        "mistral": 32_768,
        "codellama:13b": 16_384,
    }

    ROLE_SCORES = {
        # Scores assume you've pulled a reasonable coder model (qwen2.5-coder)
        "coder": 70,
        "debugger": 65,
        "reviewer": 60,
        "planner": 55,
        "summary": 50,
        "triage": 60,
    }

    def __init__(
        self,
        base_url: str = "http://localhost:11434/v1",
        max_retries: int = 2,
        retry_delay: float = 1.0,
    ):
        # Ollama doesn't require an API key; pass a placeholder so the parent
        # class doesn't disable us.
        super().__init__(
            api_key="ollama-local",
            base_url=base_url,
            provider_name="ollama",
            provider_display_name="Ollama (local)",
            supported_models=self.OLLAMA_MODELS,
            model_prefix="",
            max_retries=max_retries,
            retry_delay=retry_delay,
        )
        logger.info("ollama_init", base_url=base_url)

    def _build_headers(self) -> dict[str, str]:
        # Ollama accepts but doesn't require Authorization; keep it clean.
        return {"Content-Type": "application/json"}

    def supports_model(self, model: str) -> bool:
        # Be permissive — accept any model. Ollama will 404 if not pulled.
        # Match known suggestions OR anything that doesn't look like a
        # cloud-namespaced model (no "/" prefix, no ":free" suffix).
        if model in self.OLLAMA_MODELS:
            return True
        if "/" in model or ":free" in model:
            return False
        return True

    def get_available_models(self) -> list[str]:
        return list(self.OLLAMA_MODELS)

    def get_role_score(self, role: str) -> int:
        return self.ROLE_SCORES.get(role, 30)

    def get_context_window(self, model: str) -> int:
        return self.CONTEXT_WINDOWS.get(model, 32_768)
