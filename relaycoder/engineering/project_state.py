"""
Project State Engine — centralized engineering state.

Maintains persistent knowledge about the project: architecture
decisions, dependencies, known bugs, coding patterns, and
execution history. All agents read from and write to this
shared state.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from pydantic import BaseModel, Field


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class BugRecord(BaseModel):
    """A recorded bug with resolution status."""
    bug_id: str = ""
    description: str = ""
    file_path: str = ""
    line_number: Optional[int] = None
    error_type: str = ""
    root_cause: str = ""
    fix_description: str = ""
    resolved: bool = False
    discovered_at: datetime = Field(default_factory=_utcnow)
    resolved_at: Optional[datetime] = None


class ExecutionRecord(BaseModel):
    """Record of a code execution attempt."""
    command: str = ""
    file_path: str = ""
    success: bool = False
    stdout_summary: str = ""
    stderr_summary: str = ""
    timestamp: datetime = Field(default_factory=_utcnow)


class ArchitectureDecision(BaseModel):
    """A recorded architecture decision."""
    decision_id: str = ""
    title: str = ""
    description: str = ""
    rationale: str = ""
    alternatives_considered: list[str] = Field(default_factory=list)
    timestamp: datetime = Field(default_factory=_utcnow)


class ProjectState(BaseModel):
    """
    Complete engineering state for a project.

    This is the centralized Project State Engine. All agents
    must use this shared state to maintain engineering memory
    across sessions and handoffs.
    """

    # Project identity
    project_goal: str = ""
    architecture_summary: str = ""

    # Dependencies and relationships
    dependencies: list[str] = Field(default_factory=list)
    file_relationships: dict[str, list[str]] = Field(default_factory=dict)  # file -> imports/depends

    # File tracking
    modified_files: list[str] = Field(default_factory=list)
    created_files: list[str] = Field(default_factory=list)

    # Bug tracking
    known_bugs: list[BugRecord] = Field(default_factory=list)
    resolved_bugs: list[BugRecord] = Field(default_factory=list)

    # Patterns and practices
    coding_patterns: list[str] = Field(default_factory=list)
    architecture_decisions: list[ArchitectureDecision] = Field(default_factory=list)

    # Failure history
    recent_failures: list[str] = Field(default_factory=list)
    failed_attempts: list[str] = Field(default_factory=list)

    # Skills tracking
    active_skills: list[str] = Field(default_factory=list)

    # Current focus
    current_focus: str = ""
    next_recommended_step: str = ""

    # Execution history
    execution_history: list[ExecutionRecord] = Field(default_factory=list)

    # Metadata
    session_id: str = ""
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)
    version: int = 1

    def mark_updated(self):
        """Update the timestamp and version."""
        self.updated_at = _utcnow()
        self.version += 1

    def add_bug(
        self,
        description: str,
        file_path: str = "",
        error_type: str = "",
        root_cause: str = "",
    ) -> BugRecord:
        """Record a discovered bug."""
        bug = BugRecord(
            bug_id=f"bug_{len(self.known_bugs) + len(self.resolved_bugs) + 1}",
            description=description,
            file_path=file_path,
            error_type=error_type,
            root_cause=root_cause,
        )
        self.known_bugs.append(bug)
        self.mark_updated()
        return bug

    def resolve_bug(self, bug_id: str, fix_description: str = ""):
        """Mark a bug as resolved."""
        for i, bug in enumerate(self.known_bugs):
            if bug.bug_id == bug_id:
                bug.resolved = True
                bug.fix_description = fix_description
                bug.resolved_at = _utcnow()
                self.resolved_bugs.append(bug)
                self.known_bugs.pop(i)
                self.mark_updated()
                return

    def add_pattern(self, pattern: str):
        """Record a coding pattern observed in the project."""
        if pattern not in self.coding_patterns:
            self.coding_patterns.append(pattern)
            # Keep last 20 patterns
            if len(self.coding_patterns) > 20:
                self.coding_patterns = self.coding_patterns[-20:]
            self.mark_updated()

    def add_failure(self, description: str):
        """Record a failed attempt."""
        self.recent_failures.append(description)
        self.failed_attempts.append(description)
        # Keep last 10 recent failures
        if len(self.recent_failures) > 10:
            self.recent_failures = self.recent_failures[-10:]
        self.mark_updated()

    def record_execution(
        self, command: str, file_path: str = "",
        success: bool = False, stdout: str = "", stderr: str = "",
    ):
        """Record a code execution attempt."""
        self.execution_history.append(ExecutionRecord(
            command=command,
            file_path=file_path,
            success=success,
            stdout_summary=stdout[:500],
            stderr_summary=stderr[:500],
        ))
        # Keep last 20 executions
        if len(self.execution_history) > 20:
            self.execution_history = self.execution_history[-20:]
        self.mark_updated()

    def record_file_modified(self, file_path: str):
        """Track a file modification."""
        if file_path not in self.modified_files:
            self.modified_files.append(file_path)
        self.mark_updated()

    def record_file_created(self, file_path: str):
        """Track a new file creation."""
        if file_path not in self.created_files:
            self.created_files.append(file_path)
        self.mark_updated()

    def add_decision(
        self, title: str, description: str,
        rationale: str = "", alternatives: Optional[list[str]] = None,
    ):
        """Record an architecture decision."""
        self.architecture_decisions.append(ArchitectureDecision(
            decision_id=f"adr_{len(self.architecture_decisions) + 1}",
            title=title,
            description=description,
            rationale=rationale,
            alternatives_considered=alternatives or [],
        ))
        self.mark_updated()

    def get_context_summary(self, max_length: int = 2000) -> str:
        """
        Generate a compact engineering context summary for agents.

        This is injected into agent prompts so they have awareness
        of the project's engineering state without full history.
        """
        parts = []

        if self.project_goal:
            parts.append(f"PROJECT: {self.project_goal}")

        if self.architecture_summary:
            parts.append(f"ARCHITECTURE: {self.architecture_summary[:300]}")

        if self.current_focus:
            parts.append(f"CURRENT FOCUS: {self.current_focus}")

        if self.known_bugs:
            bug_lines = [f"  - {b.description[:80]}" for b in self.known_bugs[:3]]
            parts.append(f"KNOWN BUGS ({len(self.known_bugs)}):\n" + "\n".join(bug_lines))

        if self.recent_failures:
            fail_lines = [f"  - {f[:80]}" for f in self.recent_failures[:3]]
            parts.append(f"RECENT FAILURES:\n" + "\n".join(fail_lines))

        if self.coding_patterns:
            parts.append(f"PATTERNS: {', '.join(self.coding_patterns[:5])}")

        if self.modified_files:
            parts.append(f"MODIFIED FILES: {', '.join(self.modified_files[-10:])}")

        if self.next_recommended_step:
            parts.append(f"NEXT STEP: {self.next_recommended_step}")

        summary = "\n\n".join(parts)
        return summary[:max_length]

    def to_storage_dict(self) -> dict[str, Any]:
        """Serialize for persistent storage."""
        return self.model_dump(mode="json")

    @classmethod
    def from_storage_dict(cls, data: dict[str, Any]) -> ProjectState:
        """Deserialize from storage."""
        return cls.model_validate(data)
