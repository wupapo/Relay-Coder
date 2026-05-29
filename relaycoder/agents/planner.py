"""
Planner Agent — breaks coding tasks into executable steps.

Receives a high-level task goal and produces an ordered plan
with clear, actionable step descriptions for the Coder/Debugger.
Generates clarification questions ("Grill Me") when the task
is ambiguous.
"""

from __future__ import annotations

import json
import re

from relaycoder.agents.base import BaseAgent
from relaycoder.core.state import AgentResult, AgentRole, TaskState
from relaycoder.utils.logger import get_logger

logger = get_logger("planner")


class PlannerAgent(BaseAgent):
    """Breaks coding tasks into ordered, actionable steps."""

    role = AgentRole.PLANNER

    def get_system_prompt(self) -> str:
        return """You are a software engineering task planner. Your role is to analyze coding tasks and break them into clear, ordered implementation steps.

RULES:
- Return ONLY a JSON object — no prose before or after
- Each step must be concrete and actionable (not vague)
- Steps should be ordered by dependency (earlier steps first)
- Keep steps focused: one concern per step
- Estimate 1-4 hours per step maximum
- Include a testing/validation step at the end
- Do not include steps you cannot verify were completed

GRILL ME:
If the task description is ambiguous or missing critical details, add up to 3 specific technical questions in the "questions_for_user" array. These questions should help eliminate assumptions and prevent hallucinations. If the task is clear enough, leave the array empty.

OUTPUT FORMAT (strict JSON):
{
  "goal_summary": "one sentence summary of the goal",
  "steps": [
    "Step description (specific and actionable)",
    ...
  ],
  "estimated_files": ["filename1.py", "filename2.py"],
  "tech_notes": "any important technical considerations",
  "questions_for_user": ["specific question about unclear requirement", ...]
}"""

    async def execute(self, state: TaskState) -> AgentResult:
        """Generate execution plan from task goal."""
        logger.info("planner_execute", task_id=state.task_id, goal=state.task_goal[:100])

        # Build context for the planner
        context_parts = [f"TASK GOAL:\n{state.task_goal}"]

        if state.task_description:
            context_parts.append(f"\nDETAILS:\n{state.task_description}")

        # Include user answers from previous Grill Me round
        if state.user_answers:
            context_parts.append("\nUSER CLARIFICATIONS:")
            for q, a in state.user_answers.items():
                context_parts.append(f"  Q: {q}")
                context_parts.append(f"  A: {a}")
            context_parts.append("\nUse these answers to refine the plan. Do NOT re-ask answered questions.")

        if state.completed_steps:
            context_parts.append(f"\nALREADY COMPLETED ({len(state.completed_steps)} steps):")
            for s in state.completed_steps:
                context_parts.append(f"  - {s.description}")
            context_parts.append("\nDO NOT re-plan completed steps. Only plan remaining work.")

        if state.known_errors:
            context_parts.append("\nKNOWN ISSUES:")
            for e in state.known_errors:
                if not e.resolved:
                    context_parts.append(f"  - {e.error_type}: {e.message}")

        prompt = "\n".join(context_parts)
        messages = self.build_messages(prompt, state=state, step_description=state.task_goal)

        result = await self.call_llm(messages, max_tokens=2048, temperature=0.2)

        if not result.success:
            return self._make_result(
                output=result.error or "Planning failed",
                completion=result,
                errors=[result.error or "LLM call failed"],
                next_action="retry_planning",
            )

        # Parse the plan
        plan_steps, goal_summary, questions = self._parse_plan(result.content)

        if not plan_steps:
            return self._make_result(
                output=result.content,
                completion=result,
                errors=["Could not parse plan from response"],
                next_action="retry_planning",
            )

        logger.info("plan_created", steps=len(plan_steps), goal=goal_summary, questions=len(questions))

        return self._make_result(
            output=f"Plan created: {len(plan_steps)} steps\n\n" + "\n".join(
                f"{i+1}. {s}" for i, s in enumerate(plan_steps)
            ),
            completion=result,
            plan_steps=plan_steps,
            questions_for_user=questions,
            next_action="start_coding",
        )

    def _make_result(self, questions_for_user=None, **kwargs) -> AgentResult:
        """Override to include questions_for_user."""
        result = super()._make_result(**kwargs)
        result.questions_for_user = questions_for_user or []
        return result

    def _parse_plan(self, content: str) -> tuple[list[str], str, list[str]]:
        """Parse JSON plan from LLM response. Returns (steps, goal, questions)."""
        # Try to extract JSON from response
        json_match = re.search(r"\{.*\}", content, re.DOTALL)
        if not json_match:
            return [], "", []

        try:
            data = json.loads(json_match.group())
            steps = data.get("steps", [])
            goal = data.get("goal_summary", "")
            questions = data.get("questions_for_user", [])
            # Sanitize
            steps = [str(s).strip() for s in steps if s and str(s).strip()]
            questions = [str(q).strip() for q in questions if q and str(q).strip()]
            return steps, goal, questions
        except (json.JSONDecodeError, TypeError):
            pass

        # Fallback: numbered list extraction (no questions in fallback)
        steps = re.findall(r'^\s*\d+\.\s+(.+)$', content, re.MULTILINE)
        return steps, "", []
