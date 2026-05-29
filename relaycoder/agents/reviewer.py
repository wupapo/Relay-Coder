"""
Reviewer Agent — validates code quality, security, and correctness.

Reviews generated code against the task goal, checks for
common security issues, and detects potential hallucinations.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Optional

from relaycoder.agents.base import BaseAgent
from relaycoder.core.state import AgentResult, AgentRole, TaskState
from relaycoder.utils.logger import get_logger

if TYPE_CHECKING:
    from relaycoder.workspace.file_manager import FileManager

logger = get_logger("reviewer")


@dataclass
class ReviewResult:
    passed: bool = True
    score: int = 0          # 0-100
    issues: list[str] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)
    security_flags: list[str] = field(default_factory=list)
    hallucination_flags: list[str] = field(default_factory=list)
    summary: str = ""


class ReviewerAgent(BaseAgent):
    """Reviews code quality, security, and alignment with task goal."""

    role = AgentRole.REVIEWER

    def __init__(self, *args, file_manager=None, workspace_tracker=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.file_manager: Optional["FileManager"] = file_manager
        self.workspace_tracker = workspace_tracker

    def get_system_prompt(self) -> str:
        return """You are a senior code reviewer. Your role is to validate that generated code is correct, secure, and properly implements the requested task.

REVIEW CHECKLIST:
1. Goal Alignment — does the code implement what was requested?
2. Correctness — does the logic work? Are edge cases handled?
3. Security — SQL injection, path traversal, command injection, secret exposure, arbitrary code execution
4. Hallucinations — non-existent APIs, wrong method signatures, incorrect library usage
5. Code Quality — error handling, naming, duplication, dead code
6. Completeness — are all required pieces present?

OUTPUT FORMAT (strict JSON):
{
  "passed": true/false,
  "score": 0-100,
  "summary": "one sentence verdict",
  "issues": ["critical issue 1", ...],
  "security_flags": ["security concern 1", ...],
  "hallucination_flags": ["possible hallucination 1", ...],
  "suggestions": ["improvement suggestion 1", ...]
}

Be strict but fair. score >= 75 means passed."""

    async def execute(self, state: TaskState) -> AgentResult:
        """Review all code in the workspace against the task goal."""
        if not self.file_manager or not state.current_files:
            return AgentResult(
                success=True,
                output="No files to review.",
                next_action="continue",
            )

        logger.info("reviewer_execute", files=len(state.current_files), task_id=state.task_id)

        # Build review prompt with file contents
        prompt = self._build_prompt(state)
        messages = self.build_messages(prompt, state=state, step_description="Review code")

        result = await self.call_llm(messages, max_tokens=3000, temperature=0.1)

        if not result.success:
            return self._make_result(
                output=result.error or "Review failed",
                completion=result,
                errors=[result.error or "LLM call failed"],
                next_action="skip_review",
            )

        review = self._parse_review(result.content)
        self._log_review(review, state.task_id)

        output = self._format_review_output(review)

        # Determine next action
        if review.passed:
            next_action = "task_complete"
        elif review.security_flags:
            next_action = "fix_security_issues"
        elif review.issues:
            next_action = "fix_review_issues"
        else:
            next_action = "improve_code"

        return self._make_result(
            output=output,
            completion=result,
            errors=review.security_flags + [i for i in review.issues if "critical" in i.lower()],
            next_action=next_action,
        )

    def _build_prompt(self, state: TaskState) -> str:
        parts = [
            f"ORIGINAL TASK GOAL:\n{state.task_goal}",
            f"\nCOMPLETED STEPS ({len(state.completed_steps)}):",
        ]
        for s in state.completed_steps:
            parts.append(f"  - {s.description}")

        parts.append("\nCHANGES TO REVIEW:")
        
        # Try to use unified diff if available
        diff_text = ""
        if self.workspace_tracker and self.file_manager:
            diff_text = self.workspace_tracker.generate_unified_diff(self.file_manager.workspace_dir)
            
        if diff_text:
            parts.append("Below are the unified diffs of changes made in the last step:\n")
            parts.append(diff_text)
        else:
            parts.append("Below are the current file contents:\n")
            file_count = 0
            for rel_path in state.current_files.keys():
                if file_count >= 8:
                    parts.append(f"  ... and {len(state.current_files) - 8} more files")
                    break
                if ".snapshots" in rel_path:
                    continue
                try:
                    content = self.file_manager.read_file(rel_path)
                    if len(content) < 5000:
                        parts.append(f"\n--- {rel_path} ---\n{content}")
                        file_count += 1
                except Exception:
                    pass

        parts.append("\nReview the code changes above against the task goal and return JSON.")
        return "\n".join(parts)

    def _parse_review(self, content: str) -> ReviewResult:
        """Parse JSON review from LLM response."""
        json_match = re.search(r"\{.*\}", content, re.DOTALL)
        if json_match:
            try:
                data = json.loads(json_match.group())
                return ReviewResult(
                    passed=bool(data.get("passed", True)),
                    score=int(data.get("score", 70)),
                    summary=str(data.get("summary", "")),
                    issues=[str(i) for i in data.get("issues", [])],
                    security_flags=[str(s) for s in data.get("security_flags", [])],
                    hallucination_flags=[str(h) for h in data.get("hallucination_flags", [])],
                    suggestions=[str(s) for s in data.get("suggestions", [])],
                )
            except (json.JSONDecodeError, TypeError, ValueError):
                pass

        # Fallback: text-based review
        passed = "pass" in content.lower() and "fail" not in content.lower()
        return ReviewResult(
            passed=passed,
            score=75 if passed else 50,
            summary=content[:200],
            issues=[],
        )

    def _log_review(self, review: ReviewResult, task_id: str):
        logger.info(
            "review_completed",
            task_id=task_id,
            passed=review.passed,
            score=review.score,
            issues=len(review.issues),
            security_flags=len(review.security_flags),
        )

    def _format_review_output(self, review: ReviewResult) -> str:
        status = "✅ PASSED" if review.passed else "❌ FAILED"
        lines = [
            f"Code Review: {status} (Score: {review.score}/100)",
            f"Summary: {review.summary}",
        ]
        if review.security_flags:
            lines.append("\n🔒 Security Issues:")
            for f in review.security_flags:
                lines.append(f"  - {f}")
        if review.issues:
            lines.append("\n⚠️  Issues:")
            for i in review.issues:
                lines.append(f"  - {i}")
        if review.hallucination_flags:
            lines.append("\n🤔 Possible Hallucinations:")
            for h in review.hallucination_flags:
                lines.append(f"  - {h}")
        if review.suggestions:
            lines.append("\n💡 Suggestions:")
            for s in review.suggestions[:3]:
                lines.append(f"  - {s}")
        return "\n".join(lines)
