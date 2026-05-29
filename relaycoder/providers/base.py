"""
Abstract LLM Provider interface.

All provider backends (OpenRouter, Anthropic, OpenAI, OpenCode)
implement this ABC. The system treats providers as interchangeable
fuel sources — any provider that implements LLMProvider can be
plugged in without changing agent code.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional

from relaycoder.core.state import CompletionResult


class ProviderStatus(str, Enum):
    """Health status of a provider."""
    HEALTHY = "healthy"
    DEGRADED = "degraded"       # High error rate but still responding
    RATE_LIMITED = "rate_limited"
    COOLDOWN = "cooldown"       # Temporarily disabled after failures
    DISABLED = "disabled"       # User-disabled or permanently failed
    UNKNOWN = "unknown"


@dataclass
class ProviderHealth:
    """Tracks the health state of a single provider."""
    status: ProviderStatus = ProviderStatus.UNKNOWN
    total_requests: int = 0
    total_errors: int = 0
    total_tokens_used: int = 0
    consecutive_failures: int = 0
    last_success_time: float = 0.0
    last_failure_time: float = 0.0
    cooldown_until: float = 0.0
    last_error: str = ""

    # Configurable thresholds
    max_consecutive_failures: int = 5
    cooldown_seconds: float = 60.0

    @property
    def is_available(self) -> bool:
        """Check if provider is currently usable."""
        if self.status in (ProviderStatus.DISABLED, ProviderStatus.COOLDOWN):
            # Check if cooldown has expired
            if self.status == ProviderStatus.COOLDOWN and time.time() >= self.cooldown_until:
                self.status = ProviderStatus.UNKNOWN
                self.consecutive_failures = 0
                return True
            return False
        return True

    @property
    def error_rate(self) -> float:
        """Recent error rate as a fraction."""
        if self.total_requests == 0:
            return 0.0
        return self.total_errors / self.total_requests

    def record_success(self, tokens: int = 0):
        """Record a successful request."""
        self.total_requests += 1
        self.total_tokens_used += tokens
        self.consecutive_failures = 0
        self.last_success_time = time.time()
        if self.status in (ProviderStatus.UNKNOWN, ProviderStatus.DEGRADED):
            self.status = ProviderStatus.HEALTHY

    def record_failure(self, error: str = "", is_rate_limit: bool = False):
        """Record a failed request and trigger cooldown if needed."""
        self.total_requests += 1
        self.total_errors += 1
        self.consecutive_failures += 1
        self.last_failure_time = time.time()
        self.last_error = error

        if is_rate_limit:
            self.status = ProviderStatus.RATE_LIMITED
        elif self.consecutive_failures >= self.max_consecutive_failures:
            self.status = ProviderStatus.COOLDOWN
            self.cooldown_until = time.time() + self.cooldown_seconds
        elif self.error_rate > 0.5:
            self.status = ProviderStatus.DEGRADED

    def to_dict(self) -> dict[str, Any]:
        """Serialize health state for reporting."""
        return {
            "status": self.status.value,
            "total_requests": self.total_requests,
            "total_errors": self.total_errors,
            "total_tokens": self.total_tokens_used,
            "error_rate": round(self.error_rate, 3),
            "consecutive_failures": self.consecutive_failures,
            "last_error": self.last_error[:200] if self.last_error else "",
            "is_available": self.is_available,
        }


class LLMProvider(ABC):
    """
    Abstract base for all LLM API providers.

    Every provider backend must implement this interface.
    Agents interact with providers exclusively through this API,
    making providers fully interchangeable.
    """

    # Subclasses must set these
    name: str = "base"
    display_name: str = "Base Provider"

    def __init__(self):
        self.health = ProviderHealth()
        self._enabled: bool = True

    @property
    def is_enabled(self) -> bool:
        return self._enabled

    @is_enabled.setter
    def is_enabled(self, value: bool):
        self._enabled = value
        if not value:
            self.health.status = ProviderStatus.DISABLED

    @property
    def is_available(self) -> bool:
        """Check if provider is both enabled and healthy."""
        return self._enabled and self.health.is_available

    @abstractmethod
    async def complete(
        self,
        messages: list[dict[str, str]],
        model: Optional[str] = None,
        max_tokens: int = 4096,
        temperature: float = 0.1,
        response_format: Optional[dict] = None,
    ) -> CompletionResult:
        """
        Send a chat completion request.

        Args:
            messages: List of {role, content} message dicts
            model: Model identifier (provider-specific)
            max_tokens: Maximum tokens in response
            temperature: Sampling temperature
            response_format: Optional response format spec

        Returns:
            CompletionResult with content and token usage
        """
        ...

    @abstractmethod
    async def health_check(self) -> bool:
        """
        Ping the provider to verify connectivity.

        Returns True if the provider is reachable and authenticated.
        """
        ...

    @abstractmethod
    async def close(self):
        """Close connections and clean up resources."""
        ...

    @abstractmethod
    def supports_model(self, model: str) -> bool:
        """
        Check if this provider can serve the given model.

        Args:
            model: Model identifier (e.g. 'anthropic/claude-sonnet-4')

        Returns:
            True if this provider supports the model
        """
        ...

    @abstractmethod
    def get_available_models(self) -> list[str]:
        """Return list of model identifiers this provider can serve."""
        ...

    def get_status(self) -> dict[str, Any]:
        """Get provider status for reporting."""
        return {
            "name": self.name,
            "display_name": self.display_name,
            "enabled": self._enabled,
            "available": self.is_available,
            "health": self.health.to_dict(),
        }
