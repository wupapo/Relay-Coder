"""
Base skill definition.

Skills are modular, declarative workflow descriptions that
provide procedural guidance to agents without being the
orchestration engine itself.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional


class SkillCategory(str, Enum):
    """Categories of engineering skills."""
    DEBUGGING = "debugging"
    TESTING = "testing"
    ARCHITECTURE = "architecture"
    DOCUMENTATION = "documentation"
    REFACTORING = "refactoring"
    BACKEND = "backend"
    FRONTEND = "frontend"
    DEPLOYMENT = "deployment"
    GENERAL = "general"


@dataclass
class Skill:
    """
    A modular engineering skill.

    Skills provide structured procedural guidance that gets
    injected into agent context when relevant. Each skill
    contains prompts, workflow steps, and validation criteria
    specific to a category of engineering work.
    """

    name: str
    category: SkillCategory
    description: str

    # Keywords that trigger this skill when found in task description
    triggers: list[str] = field(default_factory=list)

    # Role-specific prompt augmentations
    # Maps agent_role -> additional prompt text
    agent_prompts: dict[str, str] = field(default_factory=dict)

    # Ordered workflow steps
    workflow: list[str] = field(default_factory=list)

    # Validation criteria to check skill completion
    validation: list[str] = field(default_factory=list)

    # Tool sequences (names of tools/actions in order)
    tools: list[str] = field(default_factory=list)

    # Tags for flexible matching beyond triggers
    tags: list[str] = field(default_factory=list)

    # Priority when multiple skills match (higher = more important)
    priority: int = 0

    @property
    def id(self) -> str:
        """Unique identifier for this skill."""
        return f"{self.category.value}/{self.name}"

    def matches_task(self, task_description: str) -> float:
        """
        Score how well this skill matches a task description.

        Returns a relevance score from 0.0 to 1.0.
        """
        desc_lower = task_description.lower()
        matched_triggers = sum(
            1 for trigger in self.triggers
            if trigger.lower() in desc_lower
        )
        matched_tags = sum(
            1 for tag in self.tags
            if tag.lower() in desc_lower
        )

        if not self.triggers and not self.tags:
            return 0.0

        total_possible = len(self.triggers) + len(self.tags)
        if total_possible == 0:
            return 0.0

        # Weight triggers more heavily than tags
        score = (matched_triggers * 2 + matched_tags) / (len(self.triggers) * 2 + len(self.tags))
        return min(1.0, score)

    def get_prompt_for_role(self, role: str) -> str:
        """Get the prompt augmentation for a specific agent role."""
        return self.agent_prompts.get(role, "")

    def get_workflow_text(self) -> str:
        """Get formatted workflow steps as text."""
        if not self.workflow:
            return ""
        lines = [f"SKILL WORKFLOW ({self.name}):"]
        for i, step in enumerate(self.workflow, 1):
            lines.append(f"  {i}. {step}")
        return "\n".join(lines)

    def get_validation_text(self) -> str:
        """Get formatted validation criteria as text."""
        if not self.validation:
            return ""
        lines = ["VALIDATION CRITERIA:"]
        for criterion in self.validation:
            lines.append(f"  ✓ {criterion}")
        return "\n".join(lines)

    def to_context_string(self, role: str = "") -> str:
        """
        Generate the full context string to inject into an agent prompt.

        This is the primary output — a compact procedural guide
        that gets added to the agent's context.
        """
        parts = [f"[SKILL: {self.name}]"]
        parts.append(self.description)

        role_prompt = self.get_prompt_for_role(role)
        if role_prompt:
            parts.append(role_prompt)

        workflow = self.get_workflow_text()
        if workflow:
            parts.append(workflow)

        validation = self.get_validation_text()
        if validation:
            parts.append(validation)

        return "\n\n".join(parts)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Skill:
        """Create a Skill from a dictionary (parsed YAML)."""
        category_str = data.get("category", "general")
        try:
            category = SkillCategory(category_str)
        except ValueError:
            category = SkillCategory.GENERAL

        return cls(
            name=data.get("name", "unnamed"),
            category=category,
            description=data.get("description", ""),
            triggers=data.get("triggers", []),
            agent_prompts=data.get("agent_prompts", {}),
            workflow=data.get("workflow", []),
            validation=data.get("validation", []),
            tools=data.get("tools", []),
            tags=data.get("tags", []),
            priority=data.get("priority", 0),
        )
