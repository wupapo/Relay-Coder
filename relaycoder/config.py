"""
RelayCoder configuration management.

Loads settings from environment variables / .env file with validation.
Supports multi-provider configuration via .env and providers.yaml.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings


class ModelConfig:
    """Known model context window sizes for token tracking."""

    CONTEXT_WINDOWS: dict[str, int] = {
        # Anthropic
        "anthropic/claude-sonnet-4": 200_000,
        "anthropic/claude-sonnet-4-20250514": 200_000,
        "anthropic/claude-3.5-sonnet": 200_000,
        "anthropic/claude-3-haiku": 200_000,
        "anthropic/claude-3-opus": 200_000,
        # Google Gemini (direct)
        "gemini-2.5-pro": 1_000_000,
        "gemini-2.5-flash-lite": 1_000_000,
        "gemini-2.5-flash": 1_000_000,
        "gemini-2.0-flash": 1_000_000,
        # Google via OpenRouter
        "google/gemini-2.5-flash": 1_000_000,
        "google/gemini-2.0-flash-001": 1_000_000,
        "google/gemini-pro-1.5": 2_000_000,
        # Groq models
        "llama-3.3-70b-versatile": 128_000,
        "llama-3.1-8b-instant": 128_000,
        "llama-3.1-70b-versatile": 128_000,
        "meta-llama/llama-4-scout-17b-16e-instruct": 131_072,
        "qwen/qwen3-32b": 131_072,
        # Mistral Codestral
        "codestral-latest": 256_000,
        "codestral-2508": 256_000,
        "mistral-large-latest": 128_000,
        # Cohere Command
        "command-a-03-2025": 256_000,
        "command-r-plus-08-2024": 128_000,
        "command-r-08-2024": 128_000,
        "command-r7b-12-2024": 128_000,
        # Meta via OpenRouter
        "meta-llama/llama-3.1-70b-instruct": 128_000,
        "meta-llama/llama-3.1-8b-instruct": 128_000,
        # OpenAI
        "openai/gpt-4o": 128_000,
        "openai/gpt-4o-mini": 128_000,
        "openai/gpt-4-turbo": 128_000,
        # DeepSeek
        "deepseek/deepseek-chat": 64_000,
        "deepseek/deepseek-coder": 64_000,
        # MiniMax (direct + OpenRouter)
        "minimax/minimax-m2.5:free": 128_000,
        "minimax/minimax-m2.5-free": 128_000,
        "minimax/minimax-m2.5": 128_000,
        # Cerebras
        "zai-glm-4.7": 128_000,
        "llama-3.3-70b": 128_000,
        "llama-4-scout-17b-16e-instruct": 131_072,
        "llama-4-maverick-17b-128e-instruct": 131_072,
        "qwen-3-32b": 131_072,
        "qwen-3-235b-a22b-instruct-2507": 131_072,
        "gpt-oss-120b": 131_072,
        # SambaNova
        "Meta-Llama-3.3-70B-Instruct": 131_072,
        "Meta-Llama-3.1-8B-Instruct": 16_384,
        "Meta-Llama-3.1-405B-Instruct": 16_384,
        "DeepSeek-R1": 32_768,
        "DeepSeek-V3-0324": 32_768,
        "DeepSeek-V3.1": 32_768,
        "DeepSeek-V3.2": 32_768,
        "MiniMax-M2.7": 131_072,
        "gemma-4-31B-it": 131_072,
        "gemma-3-12b-it": 131_072,
        "Qwen2.5-72B-Instruct": 16_384,
        "Qwen2.5-Coder-32B-Instruct": 16_384,
        "Llama-4-Maverick-17B-128E-Instruct": 131_072,
        # GitHub Models (shared names with other providers — already covered or distinct)
        "o1-mini": 128_000,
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
        "Llama-3.3-70B-Instruct": 128_000,
        # Hugging Face (canonical HF repo IDs)
        "meta-llama/Llama-3.3-70B-Instruct": 128_000,
        "meta-llama/Meta-Llama-3.1-70B-Instruct": 128_000,
        "meta-llama/Meta-Llama-3.1-8B-Instruct": 128_000,
        "Qwen/Qwen2.5-Coder-32B-Instruct": 32_768,
        "Qwen/Qwen2.5-72B-Instruct": 32_768,
        "mistralai/Mistral-Nemo-Instruct-2407": 128_000,
        "mistralai/Mixtral-8x7B-Instruct-v0.1": 32_768,
        "deepseek-ai/DeepSeek-R1-Distill-Qwen-32B": 32_768,
        "microsoft/Phi-3.5-mini-instruct": 128_000,
        # Ollama (local) — common pulls; user may run others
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

    @classmethod
    def get_context_window(cls, model: str) -> int:
        """Get context window size for a model. Defaults to 128k if unknown."""
        # Strip :free / :extended / :beta suffixes used by OpenRouter
        base = model.split(":")[0] if ":" in model else model
        return cls.CONTEXT_WINDOWS.get(model) or cls.CONTEXT_WINDOWS.get(base, 128_000)


class Settings(BaseSettings):
    """Application settings loaded from environment."""

    # ── Provider API Keys ──
    # OpenRouter (comma-separated for rotation)
    openrouter_api_keys_raw: str = Field(default="", alias="OPENROUTER_API_KEYS")

    # Direct provider keys (optional)
    anthropic_api_key: str = Field(default="", alias="ANTHROPIC_API_KEY")
    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")
    opencode_api_key: str = Field(default="", alias="OPENCODE_API_KEY")

    # Multi-provider keys
    groq_api_key: str = Field(default="", alias="GROQ_API_KEY")
    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    mistral_api_key: str = Field(default="", alias="MISTRAL_API_KEY")
    cohere_api_key: str = Field(default="", alias="COHERE_API_KEY")

    # Free-tier expansion providers (added 2026-05)
    cerebras_api_key: str = Field(default="", alias="CEREBRAS_API_KEY")
    sambanova_api_key: str = Field(default="", alias="SAMBANOVA_API_KEY")
    github_token: str = Field(default="", alias="GITHUB_TOKEN")
    hf_token: str = Field(default="", alias="HF_TOKEN")
    # Ollama: register only if base URL is set (no key required)
    ollama_base_url: str = Field(default="", alias="OLLAMA_BASE_URL")

    @property
    def openrouter_api_keys(self) -> list[str]:
        """Return API keys as a list, split from the comma-separated env var."""
        return [
            k.strip()
            for k in self.openrouter_api_keys_raw.split(",")
            if k.strip()
        ]

    # ── Provider Configuration ──
    providers_config_path: Path = Field(default=Path("./providers.yaml"), alias="PROVIDERS_CONFIG")
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    anthropic_base_url: str = "https://api.anthropic.com"
    openai_base_url: str = "https://api.openai.com/v1"
    opencode_base_url: str = Field(default="https://api.minimax.io/v1", alias="OPENCODE_BASE_URL")
    openrouter_app_name: str = "RelayCoder"

    # ── Model Configuration ──
    default_model: str = "anthropic/claude-sonnet-4"
    fallback_model: str = "google/gemini-2.5-flash"
    budget_model: str = "meta-llama/llama-3.1-70b-instruct"

    # Model routing overrides (agent_role -> model)
    # Set via ROUTING_PLANNER, ROUTING_CODER, etc. in .env
    routing_planner: str = ""
    routing_coder: str = ""
    routing_debugger: str = ""
    routing_reviewer: str = ""

    # ── Token Management ──
    token_threshold_pct: int = Field(default=80, ge=10, le=99)
    max_retries: int = Field(default=3, ge=1, le=10)
    retry_delay: float = Field(default=2.0, ge=0.1, le=30.0)

    # ── Workspace ──
    workspace_mode: str = "isolated"  # 'isolated' or 'flat'
    workspace_dir: Path = Path("./workspace")
    db_path: Path = Path("./data/relaycoder.db")
    data_dir: Path = Path("./data")

    # ── Logging ──
    log_level: str = "INFO"
    log_dir: Path = Path("./logs")

    # ── Execution ──
    execution_timeout: int = Field(default=30, ge=5, le=300)
    allow_code_execution: bool = True
    
    # ── Generation Style ──
    generation_style: str = "balanced"  # 'minimal', 'balanced', or 'verbose'

    # ── Redis (optional) ──
    redis_url: Optional[str] = None

    # ── Validators ──

    @field_validator("openrouter_api_keys_raw", mode="before")
    @classmethod
    def coerce_api_keys_raw(cls, v):
        """Accept list or str for the raw API keys field."""
        if isinstance(v, list):
            return ",".join(str(k) for k in v)
        return str(v) if v else ""

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, v):
        valid = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        upper = v.upper()
        if upper not in valid:
            raise ValueError(f"log_level must be one of {valid}")
        return upper

    # ── Helpers ──

    def ensure_directories(self):
        """Create necessary directories if they don't exist."""
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)

    @property
    def has_api_keys(self) -> bool:
        """Check if any provider API keys are configured."""
        return (
            len(self.openrouter_api_keys) > 0
            or bool(self.anthropic_api_key.strip())
            or bool(self.openai_api_key.strip())
            or bool(self.opencode_api_key.strip())
            or bool(self.groq_api_key.strip())
            or bool(self.gemini_api_key.strip())
            or bool(self.mistral_api_key.strip())
            or bool(self.cohere_api_key.strip())
            or bool(self.cerebras_api_key.strip())
            or bool(self.sambanova_api_key.strip())
            or bool(self.github_token.strip())
            or bool(self.hf_token.strip())
            or bool(self.ollama_base_url.strip())
        )

    @property
    def use_redis(self) -> bool:
        return self.redis_url is not None and self.redis_url.strip() != ""

    def get_model_routing(self) -> dict[str, str]:
        """Get model routing overrides as a dict."""
        overrides = {}
        if self.routing_planner:
            overrides["planner"] = self.routing_planner
        if self.routing_coder:
            overrides["coder"] = self.routing_coder
        if self.routing_debugger:
            overrides["debugger"] = self.routing_debugger
        if self.routing_reviewer:
            overrides["reviewer"] = self.routing_reviewer
        return overrides

    def load_providers_yaml(self) -> dict[str, Any]:
        """Load providers.yaml configuration if it exists."""
        if self.providers_config_path.exists():
            try:
                import yaml
                content = self.providers_config_path.read_text(encoding="utf-8")
                return yaml.safe_load(content) or {}
            except ImportError:
                import logging
                logging.getLogger("config").warning("PyYAML is not installed. Ignoring providers.yaml.")
            except Exception as e:
                import logging
                logging.getLogger("config").error(f"Error loading providers.yaml: {e}")
        return {}

    model_config = {
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "extra": "ignore",
        "populate_by_name": True,
    }


def get_settings() -> Settings:
    """Get application settings (cached singleton)."""
    if not hasattr(get_settings, "_instance"):
        get_settings._instance = Settings()
    return get_settings._instance


def reset_settings():
    """Reset settings cache (for testing)."""
    if hasattr(get_settings, "_instance"):
        del get_settings._instance
