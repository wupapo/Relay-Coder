"""
Token usage monitoring and threshold management.

Tracks cumulative token usage per session and per agent,
signals when handoff thresholds are breached.
"""

from __future__ import annotations

from enum import Enum
from typing import Optional

import tiktoken

from relaycoder.config import ModelConfig
from relaycoder.core.state import TokenUsageSnapshot
from relaycoder.utils.logger import get_logger

logger = get_logger("token_tracker")


class ThresholdLevel(str, Enum):
    OK = "ok"
    WARNING = "warning"       # 70% of threshold
    CRITICAL = "critical"     # At threshold
    EXCEEDED = "exceeded"     # Past threshold


class TokenTracker:
    """
    Tracks token usage and determines when handoff is needed.

    Monitors cumulative usage against model context windows
    and configurable thresholds.
    """

    def __init__(self, threshold_pct: int = 80):
        self.threshold_pct = threshold_pct
        self._session_usage: dict[str, int] = {}  # agent_id -> tokens
        self._total_prompt_tokens: int = 0
        self._total_completion_tokens: int = 0
        self._total_cost: float = 0.0
        self._request_count: int = 0

        # Try to load tiktoken encoder for estimation
        try:
            self._encoder = tiktoken.get_encoding("cl100k_base")
        except Exception:
            self._encoder = None

    def record_usage(self, usage: TokenUsageSnapshot, agent_id: str = "default"):
        """Record token usage from a completion."""
        self._session_usage[agent_id] = (
            self._session_usage.get(agent_id, 0) + usage.total_tokens
        )
        self._total_prompt_tokens += usage.prompt_tokens
        self._total_completion_tokens += usage.completion_tokens
        self._total_cost += usage.estimated_cost
        self._request_count += 1

        logger.debug(
            "token_usage_recorded",
            agent=agent_id,
            tokens=usage.total_tokens,
            cumulative=self._session_usage[agent_id],
        )

    def estimate_tokens(self, text: str) -> int:
        """Estimate token count for a text string."""
        if self._encoder:
            try:
                return len(self._encoder.encode(text))
            except Exception:
                pass
        # Fallback: rough estimate of 1 token per 4 characters
        return len(text) // 4

    def estimate_messages_tokens(self, messages: list[dict[str, str]]) -> int:
        """Estimate total tokens for a list of chat messages."""
        total = 0
        for msg in messages:
            # ~4 tokens overhead per message for role/formatting
            total += 4
            content = msg.get("content", "")
            total += self.estimate_tokens(content)
        total += 2  # priming tokens
        return total

    def check_threshold(
        self,
        current_usage: int,
        model: str,
    ) -> ThresholdLevel:
        """
        Check if token usage has hit handoff thresholds.

        Args:
            current_usage: Current cumulative token count for this agent
            model: Model being used (for context window lookup)

        Returns:
            ThresholdLevel indicating urgency
        """
        context_window = ModelConfig.get_context_window(model)
        threshold = int(context_window * self.threshold_pct / 100)
        warning_threshold = int(threshold * 0.7)

        if current_usage >= threshold:
            logger.warning(
                "token_threshold_exceeded",
                usage=current_usage,
                threshold=threshold,
                model=model,
            )
            return ThresholdLevel.EXCEEDED
        elif current_usage >= int(threshold * 0.95):
            logger.warning(
                "token_threshold_critical",
                usage=current_usage,
                threshold=threshold,
                model=model,
            )
            return ThresholdLevel.CRITICAL
        elif current_usage >= warning_threshold:
            logger.info(
                "token_threshold_warning",
                usage=current_usage,
                threshold=threshold,
                model=model,
            )
            return ThresholdLevel.WARNING
        return ThresholdLevel.OK

    def should_handoff(
        self,
        agent_id: str,
        model: str,
        additional_tokens: int = 0,
    ) -> bool:
        """
        Determine if a handoff should occur.

        Args:
            agent_id: Current agent identifier
            model: Current model being used
            additional_tokens: Estimated tokens for next request

        Returns:
            True if handoff is recommended
        """
        current = self._session_usage.get(agent_id, 0) + additional_tokens
        level = self.check_threshold(current, model)
        return level in (ThresholdLevel.CRITICAL, ThresholdLevel.EXCEEDED)

    def get_remaining_tokens(self, agent_id: str, model: str) -> int:
        """Get estimated remaining tokens before threshold."""
        context_window = ModelConfig.get_context_window(model)
        threshold = int(context_window * self.threshold_pct / 100)
        used = self._session_usage.get(agent_id, 0)
        return max(0, threshold - used)

    def get_agent_usage(self, agent_id: str) -> int:
        """Get total tokens used by an agent."""
        return self._session_usage.get(agent_id, 0)

    def reset_agent(self, agent_id: str):
        """Reset token count for a specific agent (after handoff)."""
        if agent_id in self._session_usage:
            del self._session_usage[agent_id]

    def get_summary(self) -> dict:
        """Get a summary of all token usage."""
        return {
            "total_prompt_tokens": self._total_prompt_tokens,
            "total_completion_tokens": self._total_completion_tokens,
            "total_tokens": self._total_prompt_tokens + self._total_completion_tokens,
            "total_cost": round(self._total_cost, 6),
            "request_count": self._request_count,
            "per_agent": dict(self._session_usage),
        }

    def get_snapshot(self, model: str = "") -> TokenUsageSnapshot:
        """Get current usage as a snapshot."""
        return TokenUsageSnapshot(
            prompt_tokens=self._total_prompt_tokens,
            completion_tokens=self._total_completion_tokens,
            total_tokens=self._total_prompt_tokens + self._total_completion_tokens,
            estimated_cost=self._total_cost,
            model=model,
            context_window=ModelConfig.get_context_window(model) if model else 128_000,
        )
