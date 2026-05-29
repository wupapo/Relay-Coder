"""
Pydantic state models for RelayCoder.

Defines all structured state objects used throughout the system:
task state, agent handoffs, step results, error records.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional
from uuid import uuid4

from pydantic import BaseModel, Field


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _new_id() -> str:
    return uuid4().hex[:12]


# ── Enums ──────────────────────────────────────────────────────

class TaskStatus(str, Enum):
    PENDING = "pending"
    PLANNING = "planning"
    IN_PROGRESS = "in_progress"
    REVIEWING = "reviewing"
    COMPLETED = "completed"
    FAILED = "failed"
    HANDED_OFF = "handed_off"
    PAUSED = "paused"


class StepStatus(str, Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


class HandoffReason(str, Enum):
    TOKEN_LIMIT = "token_limit"
    RATE_LIMIT = "rate_limit"
    API_FAILURE = "api_failure"
    INVALID_OUTPUT = "invalid_output"
    PERFORMANCE = "performance"
    STEP_COMPLETED = "step_completed"
    AGENT_STUCK = "agent_stuck"
    USER_REQUESTED = "user_requested"


class AgentRole(str, Enum):
    PLANNER = "planner"
    CODER = "coder"
    DEBUGGER = "debugger"
    REVIEWER = "reviewer"
    RELAY_MANAGER = "relay_manager"


# ── Sub-models ─────────────────────────────────────────────────

class TokenUsageSnapshot(BaseModel):
    """Token usage at a point in time."""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    estimated_cost: float = 0.0
    model: str = ""
    context_window: int = 128_000


class ErrorRecord(BaseModel):
    """A recorded error during task execution."""
    error_id: str = Field(default_factory=_new_id)
    error_type: str = ""
    message: str = ""
    traceback: Optional[str] = None
    file_path: Optional[str] = None
    line_number: Optional[int] = None
    timestamp: datetime = Field(default_factory=_utcnow)
    resolved: bool = False


class StepResult(BaseModel):
    """Result of executing a single step in the plan."""
    step_id: str = Field(default_factory=_new_id)
    step_number: int = 0
    description: str = ""
    status: StepStatus = StepStatus.PENDING
    output: Optional[str] = None
    code_output: Optional[str] = None
    files_modified: list[str] = Field(default_factory=list)
    files_created: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    agent_role: Optional[AgentRole] = None
    token_usage: Optional[TokenUsageSnapshot] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None


class AgentHandoff(BaseModel):
    """Record of a handoff between agents."""
    handoff_id: str = Field(default_factory=_new_id)
    from_agent: AgentRole
    to_agent: AgentRole
    reason: HandoffReason
    summary: str = ""
    context_for_next: str = ""
    token_usage: TokenUsageSnapshot = Field(default_factory=TokenUsageSnapshot)
    step_at_handoff: Optional[str] = None
    timestamp: datetime = Field(default_factory=_utcnow)


class FileSnapshot(BaseModel):
    """Snapshot of a file's state."""
    path: str
    content_hash: str
    size_bytes: int
    last_modified: datetime = Field(default_factory=_utcnow)


# ── Main Task State ───────────────────────────────────────────

class TaskState(BaseModel):
    """
    Complete state of a coding task.

    This is the primary state object passed between agents.
    It contains everything needed to resume work after a handoff.
    """
    task_id: str = Field(default_factory=_new_id)
    session_id: str = Field(default_factory=_new_id)
    task_goal: str = ""
    task_description: str = ""
    status: TaskStatus = TaskStatus.PENDING

    # Execution plan
    plan_steps: list[str] = Field(default_factory=list)

    # Progress
    completed_steps: list[StepResult] = Field(default_factory=list)
    current_step: Optional[StepResult] = None

    # Files
    current_files: dict[str, str] = Field(default_factory=dict)  # path -> hash
    file_contents: dict[str, str] = Field(default_factory=dict)  # path -> content

    # Errors
    known_errors: list[ErrorRecord] = Field(default_factory=list)

    # Planning
    pending_tasks: list[str] = Field(default_factory=list)
    next_recommended_action: str = ""

    # Grill Me: interactive clarification
    clarification_questions: list[str] = Field(default_factory=list)
    user_answers: dict[str, str] = Field(default_factory=dict)

    # Handoff history
    agent_history: list[AgentHandoff] = Field(default_factory=list)

    # Token accounting
    total_token_usage: TokenUsageSnapshot = Field(default_factory=TokenUsageSnapshot)

    # Metadata
    current_agent: Optional[AgentRole] = None
    current_model: str = ""
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)
    checkpoint_count: int = 0

    def mark_updated(self):
        """Update the timestamp."""
        self.updated_at = _utcnow()

    def add_completed_step(self, step: StepResult):
        """Move a step to completed."""
        step.status = StepStatus.COMPLETED
        step.completed_at = _utcnow()
        self.completed_steps.append(step)
        self.current_step = None
        self.mark_updated()

    def add_error(self, error_type: str, message: str, **kwargs):
        """Record an error."""
        self.known_errors.append(
            ErrorRecord(error_type=error_type, message=message, **kwargs)
        )
        self.mark_updated()

    def record_handoff(self, handoff: AgentHandoff):
        """Record a handoff event."""
        self.agent_history.append(handoff)
        self.status = TaskStatus.HANDED_OFF
        self.mark_updated()

    def get_compressed_summary(self) -> str:
        """
        Generate a compressed summary for handoff.

        This is what the next agent receives instead of full history.
        """
        completed = [
            f"  [{i+1}] {s.description} -> {s.status.value}"
            for i, s in enumerate(self.completed_steps)
        ]
        errors = [
            f"  - {e.error_type}: {e.message}"
            for e in self.known_errors
            if not e.resolved
        ]
        files = list(self.current_files.keys())

        summary = f"""TASK RELAY SUMMARY
Goal: {self.task_goal}
Status: {self.status.value}

COMPLETED STEPS ({len(self.completed_steps)}):
{chr(10).join(completed) if completed else '  (none)'}

ACTIVE FILES ({len(files)}):
{chr(10).join(f'  - {f}' for f in files) if files else '  (none)'}

UNRESOLVED ERRORS ({len(errors)}):
{chr(10).join(errors) if errors else '  (none)'}

PENDING TASKS:
{chr(10).join(f'  - {t}' for t in self.pending_tasks) if self.pending_tasks else '  (none)'}

NEXT ACTION: {self.next_recommended_action or 'Continue with next pending task'}

DO NOT REDO completed steps. Continue from where the previous agent left off.
"""
        return summary.strip()

    def to_storage_dict(self) -> dict[str, Any]:
        """Serialize for storage (JSON-safe)."""
        return self.model_dump(mode="json")

    @classmethod
    def from_storage_dict(cls, data: dict[str, Any]) -> TaskState:
        """Deserialize from storage."""
        return cls.model_validate(data)


# ── Agent Result ──────────────────────────────────────────────

class AgentResult(BaseModel):
    """Result returned by an agent after execution."""
    success: bool = True
    output: str = ""
    code_blocks: list[dict[str, str]] = Field(default_factory=list)  # [{"filename": "...", "content": "..."}]
    files_created: list[str] = Field(default_factory=list)
    files_modified: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    token_usage: TokenUsageSnapshot = Field(default_factory=TokenUsageSnapshot)
    handoff_needed: bool = False
    handoff_reason: Optional[HandoffReason] = None
    next_action: str = ""
    plan_steps: list[str] = Field(default_factory=list)  # Only used by planner
    questions_for_user: list[str] = Field(default_factory=list)  # Grill Me questions


class CompletionResult(BaseModel):
    """Result from a single LLM completion call."""
    content: str = ""
    model: str = ""
    finish_reason: str = ""
    token_usage: TokenUsageSnapshot = Field(default_factory=TokenUsageSnapshot)
    raw_response: Optional[dict[str, Any]] = None
    success: bool = True
    error: Optional[str] = None
