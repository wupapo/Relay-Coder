"""
Provider Manager — orchestrates multiple LLM providers.

Manages provider registration, fallback chains, health checking,
cooldown logic, and intelligent provider selection. This is the
single entry point that agents use for LLM requests.
"""

from __future__ import annotations

import asyncio
from typing import Any, Optional

from relaycoder.core.state import CompletionResult
from relaycoder.providers.base import LLMProvider, ProviderHealth, ProviderStatus
from relaycoder.utils.logger import get_logger

logger = get_logger("provider_manager")


class ProviderManager:
    """
    Orchestrates multiple LLM providers with fallback and health checking.

    The ProviderManager is the single point of contact for all LLM
    requests. It handles:
    - Provider registration and priority ordering
    - Automatic fallback when primary provider fails
    - Health checking and cooldown management
    - Model-to-provider routing
    - Token usage aggregation across providers
    """

    def __init__(self):
        self._providers: list[tuple[int, LLMProvider]] = []  # (priority, provider)
        self._fallback_chain: list[str] = []  # Provider names in fallback order
        self._health_check_interval: float = 300.0  # 5 minutes
        self._last_health_check: float = 0.0

    def register_provider(self, provider: LLMProvider, priority: int = 10):
        """
        Register a provider with the given priority.

        Lower priority numbers are preferred. If two providers
        support the same model, the lower-priority one is chosen first.
        """
        self._providers.append((priority, provider))
        self._providers.sort(key=lambda x: x[0])
        logger.info(
            "provider_registered",
            name=provider.name,
            priority=priority,
            enabled=provider.is_enabled,
        )

    def set_fallback_chain(self, provider_names: list[str]):
        """Set explicit fallback order by provider name."""
        self._fallback_chain = provider_names

    def get_provider(self, name: str) -> Optional[LLMProvider]:
        """Get a specific provider by name."""
        for _, provider in self._providers:
            if provider.name == name:
                return provider
        return None

    def get_all_providers(self) -> list[LLMProvider]:
        """Get all registered providers in priority order."""
        return [p for _, p in self._providers]

    def get_available_providers(self) -> list[LLMProvider]:
        """Get providers that are currently available."""
        return [p for _, p in self._providers if p.is_available]

    def get_provider_for_model(self, model: str) -> Optional[LLMProvider]:
        """
        Find the best available provider for a given model.

        Checks providers in priority order, returning the first
        available provider that supports the model.
        """
        # First: check fallback chain order if set
        if self._fallback_chain:
            for name in self._fallback_chain:
                provider = self.get_provider(name)
                if provider and provider.is_available and provider.supports_model(model):
                    return provider

        # Second: check by priority
        for _, provider in self._providers:
            if provider.is_available and provider.supports_model(model):
                return provider

        # Third: check disabled providers as last resort
        for _, provider in self._providers:
            if provider.supports_model(model) and provider.is_enabled:
                return provider

        return None

    async def complete(
        self,
        messages: list[dict[str, str]],
        model: Optional[str] = None,
        max_tokens: int = 4096,
        temperature: float = 0.1,
        response_format: Optional[dict] = None,
    ) -> CompletionResult:
        """
        Send a completion request, routing to the best available provider.

        Implements automatic fallback: if the primary provider fails,
        tries the next provider in the chain.

        Args:
            messages: Chat messages
            model: Model identifier (optional, uses default routing)
            max_tokens: Max response tokens
            temperature: Sampling temperature
            response_format: Optional response format

        Returns:
            CompletionResult from whichever provider succeeded
        """
        model = model or self._get_default_model()

        # Build ordered list of providers to try
        providers_to_try = self._get_providers_for_request(model)

        if not providers_to_try:
            logger.error("no_providers_available", model=model)
            return CompletionResult(
                success=False,
                error="No providers available for this request",
                model=model,
            )

        last_error = None
        for provider in providers_to_try:
            try:
                logger.debug(
                    "trying_provider",
                    provider=provider.name,
                    model=model,
                    status=provider.health.status.value,
                )

                result = await provider.complete(
                    messages=messages,
                    model=model,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    response_format=response_format,
                )

                if result.success:
                    return result

                last_error = result.error
                logger.info(
                    "provider_failed_trying_next",
                    provider=provider.name,
                    error=last_error[:100] if last_error else "unknown",
                )

            except Exception as e:
                last_error = str(e)
                provider.health.record_failure(last_error)
                logger.warning(
                    "provider_exception",
                    provider=provider.name,
                    error=last_error[:100],
                )

        return CompletionResult(
            success=False,
            error=f"All providers failed. Last error: {last_error}",
            model=model,
        )

    def _get_providers_for_request(self, model: str) -> list[LLMProvider]:
        """
        Get ordered list of providers to try for a request.

        Priority:
        1. Available providers that support the model (by priority)
        2. Available providers that support all models (OpenRouter)
        3. Providers in cooldown (if cooldown expired)
        """
        candidates = []
        fallback = []

        for _, provider in self._providers:
            if not provider.is_enabled:
                continue

            if provider.supports_model(model):
                if provider.is_available:
                    candidates.append(provider)
                elif provider.health.status == ProviderStatus.COOLDOWN:
                    # Check if cooldown has expired
                    if provider.health.is_available:
                        candidates.append(provider)

        return candidates + fallback

    def _get_default_model(self) -> str:
        """Get the default model from the first available provider."""
        for _, provider in self._providers:
            if provider.is_available:
                models = provider.get_available_models()
                if models:
                    return models[0]
        return "anthropic/claude-sonnet-4"

    async def health_check_all(self) -> dict[str, bool]:
        """
        Run health checks on all providers.

        Returns dict of provider_name -> is_healthy.
        """
        results = {}
        tasks = []

        for _, provider in self._providers:
            if provider.is_enabled:
                tasks.append((provider.name, provider.health_check()))

        for name, coro in tasks:
            try:
                results[name] = await coro
            except Exception:
                results[name] = False

        logger.info("health_check_complete", results=results)
        return results

    async def close_all(self):
        """Close all provider connections."""
        for _, provider in self._providers:
            try:
                await provider.close()
            except Exception as e:
                logger.warning("provider_close_error", provider=provider.name, error=str(e))

    def get_all_status(self) -> list[dict[str, Any]]:
        """Get status of all registered providers."""
        return [p.get_status() for _, p in self._providers]

    def get_total_token_usage(self) -> int:
        """Get total tokens used across all providers."""
        return sum(p.health.total_tokens_used for _, p in self._providers)

    @property
    def has_available_provider(self) -> bool:
        """Check if at least one provider is available."""
        return any(p.is_available for _, p in self._providers)

    @property
    def is_dry_run(self) -> bool:
        """Check if all providers are in dry-run mode."""
        if not self._providers:
            return True
        for _, provider in self._providers:
            if provider.is_enabled:
                # If provider has is_dry_run attribute, check it
                if hasattr(provider, "is_dry_run") and hasattr(provider, "_dry_run"):
                    if not provider.is_dry_run:
                        return False
                else:
                    # Provider without dry_run concept = assumed live
                    return False
        return True
