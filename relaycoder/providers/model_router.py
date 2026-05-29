"""
Intelligent model routing engine v2.

Routes agent tasks to optimal models based on agent role,
task complexity, context size, provider health, and cost.
Now supports role-based provider selection across Groq, Gemini,
Mistral, Cohere, OpenRouter, and OpenCode.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional

from relaycoder.core.state import AgentRole
from relaycoder.utils.logger import get_logger

logger = get_logger("model_router")


class TaskComplexity(str, Enum):
    """Estimated complexity of a task."""
    TRIVIAL = "trivial"       # Simple formatting, summaries
    SIMPLE = "simple"         # Basic code generation, renames
    MODERATE = "moderate"     # Standard coding tasks
    COMPLEX = "complex"       # Multi-file refactors, architecture
    REPO_WIDE = "repo_wide"   # Full repo analysis, major planning


@dataclass
class RoutingDecision:
    """Result of a model routing decision."""
    model: str
    provider_hint: str = ""        # Preferred provider name
    reason: str = ""               # Why this model was chosen
    complexity: TaskComplexity = TaskComplexity.MODERATE
    estimated_tokens: int = 0      # Estimated token budget
    fallback_models: list[str] = field(default_factory=list)


# ── Role-based routing: agent_role → (provider, model) ──
# Primary provider selection per agent role
ROLE_PROVIDER_MAP: dict[str, list[tuple[str, str]]] = {
    # Planner: needs broad context, strong reasoning
    "planner": [
        ("gemini", "gemini-2.5-pro"),
        ("groq", "llama-3.3-70b-versatile"),
        ("cohere", "command-a-03-2025"),
    ],
    # Coder: needs precise code output
    "coder": [
        ("mistral", "codestral-latest"),
        ("groq", "llama-3.3-70b-versatile"),
        ("gemini", "gemini-2.5-pro"),
    ],
    # Debugger: needs fast diagnosis
    "debugger": [
        ("groq", "llama-3.3-70b-versatile"),
        ("mistral", "codestral-latest"),
        ("gemini", "gemini-2.5-flash-lite"),
    ],
    # Reviewer: needs broad awareness, structured output
    "reviewer": [
        ("gemini", "gemini-2.5-flash-lite"),
        ("cohere", "command-a-03-2025"),
        ("groq", "llama-3.3-70b-versatile"),
    ],
    # Summary/compression: Cohere excels
    "summary": [
        ("cohere", "command-r-08-2024"),
        ("gemini", "gemini-2.5-flash-lite"),
        ("groq", "llama-3.1-8b-instant"),
    ],
}

# Complexity-based model tiers — used when role routing fails
MODEL_TIERS: dict[TaskComplexity, list[tuple[str, str]]] = {
    TaskComplexity.REPO_WIDE: [
        ("gemini", "gemini-2.5-pro"),
        ("cohere", "command-a-03-2025"),
    ],
    TaskComplexity.COMPLEX: [
        ("gemini", "gemini-2.5-pro"),
        ("mistral", "codestral-latest"),
    ],
    TaskComplexity.MODERATE: [
        ("mistral", "codestral-latest"),
        ("groq", "llama-3.3-70b-versatile"),
    ],
    TaskComplexity.SIMPLE: [
        ("groq", "llama-3.3-70b-versatile"),
        ("groq", "llama-3.1-8b-instant"),
    ],
    TaskComplexity.TRIVIAL: [
        ("groq", "llama-3.1-8b-instant"),
        ("cohere", "command-r7b-12-2024"),
    ],
}

# Complexity signal keywords
COMPLEXITY_SIGNALS: dict[TaskComplexity, list[str]] = {
    TaskComplexity.REPO_WIDE: [
        "architecture", "full repo", "refactor entire", "migration",
        "breaking change", "rewrite", "all files", "system-wide",
    ],
    TaskComplexity.COMPLEX: [
        "refactor", "optimize", "complex", "multi-file", "integration",
        "concurrency", "async", "distributed", "api design", "security",
        "authentication", "encryption", "production",
    ],
    TaskComplexity.SIMPLE: [
        "simple", "basic", "add comment", "rename", "format",
        "typo", "logging", "print", "fix import",
    ],
    TaskComplexity.TRIVIAL: [
        "summarize", "list", "count", "describe", "explain",
    ],
}


class ModelRouter:
    """
    Routes agent tasks to optimal providers and models.

    Strategy:
    1. Role-based primary selection (planner→Gemini, coder→Mistral, etc.)
    2. Complexity-aware fallback when primary is unavailable
    3. Failure tracking to avoid broken models
    4. OpenRouter/OpenCode as last-resort fallback only
    """

    def __init__(
        self,
        routing_table: Optional[dict[str, str]] = None,
        default_model: str = "llama-3.3-70b-versatile",
        available_providers: Optional[set[str]] = None,
    ):
        self._user_overrides = routing_table or {}
        self._default_model = default_model
        self._available_providers: set[str] = available_providers or set()
        self._failure_history: dict[str, int] = {}  # model → failure count

    def set_available_providers(self, names: set[str]):
        """Update which providers are currently registered and available."""
        self._available_providers = names
        logger.info("available_providers_set", providers=sorted(names))

    def update_routing_table(self, overrides: dict[str, str]):
        """Update routing table with user overrides from .env."""
        self._user_overrides.update(overrides)
        logger.info("routing_table_updated", overrides=overrides)

    def route(
        self,
        agent_role: AgentRole,
        task_description: str = "",
        context_size: int = 0,
        available_models: Optional[list[str]] = None,
    ) -> RoutingDecision:
        """
        Determine the best provider+model for a given agent and task.

        Priority:
        1. User override from .env
        2. Role-based provider map (filtered by available providers)
        3. Complexity-based fallback
        4. Default model
        """
        role_key = agent_role.value
        complexity = self._estimate_complexity(task_description, agent_role)

        # Step 1: Check user override
        if role_key in self._user_overrides:
            model = self._user_overrides[role_key]
            return RoutingDecision(
                model=model,
                reason=f"User override for {role_key}",
                complexity=complexity,
                estimated_tokens=self._estimate_token_budget(complexity),
                fallback_models=self._build_fallbacks(role_key, model, complexity),
            )

        # Step 2: Role-based provider routing
        role_candidates = ROLE_PROVIDER_MAP.get(role_key, [])
        for provider_name, model in role_candidates:
            if provider_name not in self._available_providers:
                continue
            if self._failure_history.get(model, 0) >= 3:
                continue

            return RoutingDecision(
                model=model,
                provider_hint=provider_name,
                reason=f"Role-based: {role_key}→{provider_name}/{model}",
                complexity=complexity,
                estimated_tokens=self._estimate_token_budget(complexity),
                fallback_models=self._build_fallbacks(role_key, model, complexity),
            )

        # Step 3: Complexity-based fallback
        tier_candidates = MODEL_TIERS.get(complexity, [])
        for provider_name, model in tier_candidates:
            if provider_name not in self._available_providers:
                continue
            if self._failure_history.get(model, 0) >= 3:
                continue

            return RoutingDecision(
                model=model,
                provider_hint=provider_name,
                reason=f"Complexity fallback: {complexity.value}→{provider_name}/{model}",
                complexity=complexity,
                estimated_tokens=self._estimate_token_budget(complexity),
                fallback_models=[],
            )

        # Step 4: Last resort — OpenRouter or default
        model = self._default_model
        return RoutingDecision(
            model=model,
            provider_hint="openrouter",
            reason=f"Last resort: no providers available for {role_key}",
            complexity=complexity,
            estimated_tokens=self._estimate_token_budget(complexity),
            fallback_models=[],
        )

    def record_failure(self, model: str):
        """Record a model failure for routing adjustments."""
        self._failure_history[model] = self._failure_history.get(model, 0) + 1
        logger.info("model_failure_recorded", model=model, count=self._failure_history[model])

    def record_success(self, model: str):
        """Record a model success, reducing failure count."""
        if model in self._failure_history:
            self._failure_history[model] = max(0, self._failure_history[model] - 1)

    def _estimate_complexity(
        self, task_description: str, agent_role: AgentRole
    ) -> TaskComplexity:
        """Estimate task complexity from description and agent role."""
        desc_lower = task_description.lower()

        for complexity, signals in COMPLEXITY_SIGNALS.items():
            if any(signal in desc_lower for signal in signals):
                return complexity

        # Default by agent role
        role_defaults = {
            AgentRole.PLANNER: TaskComplexity.COMPLEX,
            AgentRole.CODER: TaskComplexity.MODERATE,
            AgentRole.DEBUGGER: TaskComplexity.MODERATE,
            AgentRole.REVIEWER: TaskComplexity.SIMPLE,
        }
        return role_defaults.get(agent_role, TaskComplexity.MODERATE)

    def _build_fallbacks(
        self, role_key: str, primary_model: str, complexity: TaskComplexity
    ) -> list[str]:
        """Build fallback model list from role + complexity candidates."""
        seen = {primary_model}
        fallbacks = []

        # Add remaining role candidates
        for provider_name, model in ROLE_PROVIDER_MAP.get(role_key, []):
            if model not in seen and provider_name in self._available_providers:
                fallbacks.append(model)
                seen.add(model)

        # Add complexity tier candidates
        for provider_name, model in MODEL_TIERS.get(complexity, []):
            if model not in seen and provider_name in self._available_providers:
                fallbacks.append(model)
                seen.add(model)

        return fallbacks[:3]

    def _estimate_token_budget(self, complexity: TaskComplexity) -> int:
        """Estimate token budget based on complexity."""
        budgets = {
            TaskComplexity.TRIVIAL: 1024,
            TaskComplexity.SIMPLE: 2048,
            TaskComplexity.MODERATE: 4096,
            TaskComplexity.COMPLEX: 6000,
            TaskComplexity.REPO_WIDE: 8000,
        }
        return budgets.get(complexity, 4096)

    def get_routing_table(self) -> dict[str, Any]:
        """Get current routing config for display."""
        return {
            "user_overrides": dict(self._user_overrides),
            "available_providers": sorted(self._available_providers),
            "failure_history": dict(self._failure_history),
        }
