"""
Context Assembler — compresses and assembles agent prompts.

Gathers relevant engineering memory, skills, workspace state,
and task context into minimal effective prompts. This is the
central pipeline that prevents token waste by filtering and
compressing all context before it reaches agents.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from relaycoder.core.state import AgentRole, TaskState
from relaycoder.utils.logger import get_logger

if TYPE_CHECKING:
    from relaycoder.engineering.memory_manager import EngineeringMemory
    from relaycoder.skills.loader import SkillLoader

logger = get_logger("context_assembler")

# Token budget caps per context section
MAX_MEMORY_TOKENS = 400
MAX_SKILLS_TOKENS = 300
MAX_FILES_TOKENS = 600


class ContextAssembler:
    """
    Assembles compressed, relevant context for agent prompts.

    Pipeline:
      1. Retrieve engineering memory for the agent role
      2. Select and compress relevant skills
      3. Extract relevant workspace files (not all)
      4. Build a single compressed context block
    """

    def __init__(
        self,
        engineering_memory: Optional["EngineeringMemory"] = None,
        skill_loader: Optional["SkillLoader"] = None,
    ):
        self._memory = engineering_memory
        self._skill_loader = skill_loader

    def assemble(
        self,
        agent_role: AgentRole,
        state: TaskState,
        step_description: str = "",
    ) -> str:
        """
        Build the full compressed context string for an agent.

        Returns a single string to append to the system prompt,
        containing only relevant memory, skills, and file context.
        """
        parts: list[str] = []

        # 1. Engineering memory
        memory_ctx = self._get_memory_context(agent_role)
        if memory_ctx:
            parts.append(memory_ctx)

        # 2. Skills context
        task_text = step_description or state.task_goal
        skills_ctx = self._get_skills_context(task_text, agent_role.value)
        if skills_ctx:
            parts.append(skills_ctx)

        # 3. User clarifications from Grill Me
        if state.user_answers:
            answers_lines = ["--- USER PREFERENCES ---"]
            for q, a in state.user_answers.items():
                answers_lines.append(f"Q: {q}")
                answers_lines.append(f"A: {a}")
            answers_lines.append("--- END PREFERENCES ---")
            parts.append("\n".join(answers_lines))

        if not parts:
            return ""

        return "\n\n".join(parts)

    def _get_memory_context(self, agent_role: AgentRole) -> str:
        """Retrieve compressed engineering memory for this role."""
        if not self._memory:
            return ""
        try:
            ctx = self._memory.get_context_for_agent(agent_role, max_length=MAX_MEMORY_TOKENS * 4)
            if ctx and ctx.strip():
                logger.debug("memory_context_injected", role=agent_role.value, length=len(ctx))
                return ctx
        except Exception as e:
            logger.warning("memory_context_failed", error=str(e))
        return ""

    def _get_skills_context(self, task_description: str, agent_role: str) -> str:
        """Select and compress relevant skills for this task."""
        if not self._skill_loader:
            return ""
        try:
            ctx = self._skill_loader.build_skill_context(task_description, agent_role)
            if ctx and ctx.strip():
                logger.debug("skills_context_injected", role=agent_role, length=len(ctx))
                return ctx
        except Exception as e:
            logger.warning("skills_context_failed", error=str(e))
        return ""
