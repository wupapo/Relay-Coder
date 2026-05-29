"""
Dynamic Skill Loader — selects and injects relevant skills.

The loader analyzes the current task and agent role to determine
which skills should be injected. Only relevant procedural context
is loaded — never the entire skills catalog.

Goal: reduce token waste, improve consistency, reduce hallucinations.
"""

from __future__ import annotations

from typing import Optional

from relaycoder.skills.base_skill import Skill
from relaycoder.skills.registry import SkillRegistry
from relaycoder.utils.logger import get_logger

logger = get_logger("skill_loader")

# Maximum skills to inject per agent step
MAX_SKILLS_PER_STEP = 2

# Minimum match score to consider a skill relevant
MIN_MATCH_SCORE = 0.1


class SkillLoader:
    """
    Dynamically selects and loads relevant skills for agent steps.

    The loader does NOT load all skills into context. Instead, it:
    1. Analyzes the current task description
    2. Determines relevant skills using trigger matching
    3. Injects only the required procedural context
    4. Limits to MAX_SKILLS_PER_STEP to preserve tokens
    """

    def __init__(self, registry: SkillRegistry):
        self.registry = registry
        self._active_skills: list[str] = []  # Currently active skill IDs

    def select_skills(
        self,
        task_description: str,
        agent_role: str = "",
        max_skills: int = MAX_SKILLS_PER_STEP,
    ) -> list[Skill]:
        """
        Select relevant skills for the current task and agent.

        Args:
            task_description: Description of the current task/step
            agent_role: Role of the agent (planner, coder, debugger, reviewer)
            max_skills: Maximum number of skills to return

        Returns:
            List of relevant Skill objects, sorted by relevance
        """
        all_skills = self.registry.get_all_skills()
        if not all_skills:
            return []

        # Score each skill against the task
        scored: list[tuple[float, Skill]] = []
        for skill in all_skills:
            score = skill.matches_task(task_description)

            # Boost score if skill has a prompt for this agent role
            if agent_role and skill.get_prompt_for_role(agent_role):
                score *= 1.5

            # Boost score based on priority
            score += skill.priority * 0.1

            if score >= MIN_MATCH_SCORE:
                scored.append((score, skill))

        # Sort by score descending
        scored.sort(key=lambda x: x[0], reverse=True)

        # Take top N
        selected = [skill for _, skill in scored[:max_skills]]

        # Track active skills
        self._active_skills = [s.id for s in selected]

        if selected:
            logger.info(
                "skills_selected",
                count=len(selected),
                skills=[s.name for s in selected],
                agent_role=agent_role,
            )

        return selected

    def build_skill_context(
        self,
        task_description: str,
        agent_role: str = "",
    ) -> str:
        """
        Build the full skill context string to inject into agent prompt.

        This is the primary interface for the agent system. Call this
        to get a compact procedural context string that can be appended
        to agent prompts.

        Args:
            task_description: Current task description
            agent_role: Agent role for role-specific prompts

        Returns:
            Formatted skill context string (empty if no skills match)
        """
        skills = self.select_skills(task_description, agent_role)
        if not skills:
            return ""

        parts = ["\n--- ACTIVE SKILLS ---"]
        for skill in skills:
            parts.append(skill.to_context_string(role=agent_role))
        parts.append("--- END SKILLS ---\n")

        return "\n\n".join(parts)

    @property
    def active_skill_ids(self) -> list[str]:
        """Get IDs of currently active skills."""
        return list(self._active_skills)

    @property
    def active_skill_names(self) -> list[str]:
        """Get names of currently active skills."""
        return [sid.split("/")[-1] for sid in self._active_skills]
