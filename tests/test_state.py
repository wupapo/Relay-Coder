"""Tests for core state models."""

import json
from datetime import datetime, timezone

from relaycoder.core.state import (
    AgentHandoff,
    AgentRole,
    ErrorRecord,
    HandoffReason,
    StepResult,
    StepStatus,
    TaskState,
    TaskStatus,
    TokenUsageSnapshot,
)


def test_task_state_creation():
    """Test creating a default TaskState."""
    state = TaskState(task_goal="Build a calculator")
    assert state.task_goal == "Build a calculator"
    assert state.status == TaskStatus.PENDING
    assert len(state.task_id) == 12
    assert len(state.session_id) == 12
    assert state.completed_steps == []
    assert state.pending_tasks == []


def test_task_state_add_step():
    """Test adding completed steps."""
    state = TaskState(task_goal="Test")
    step = StepResult(description="Create main.py", status=StepStatus.IN_PROGRESS)
    state.add_completed_step(step)
    assert len(state.completed_steps) == 1
    assert state.completed_steps[0].status == StepStatus.COMPLETED
    assert state.completed_steps[0].completed_at is not None
    assert state.current_step is None


def test_task_state_add_error():
    """Test error recording."""
    state = TaskState(task_goal="Test")
    state.add_error("SyntaxError", "unexpected token at line 5", file_path="main.py")
    assert len(state.known_errors) == 1
    assert state.known_errors[0].error_type == "SyntaxError"
    assert state.known_errors[0].file_path == "main.py"
    assert state.known_errors[0].resolved is False


def test_task_state_handoff():
    """Test recording a handoff."""
    state = TaskState(task_goal="Test")
    handoff = AgentHandoff(
        from_agent=AgentRole.CODER,
        to_agent=AgentRole.DEBUGGER,
        reason=HandoffReason.TOKEN_LIMIT,
        summary="Completed 3 steps, hit 80% token threshold",
    )
    state.record_handoff(handoff)
    assert len(state.agent_history) == 1
    assert state.status == TaskStatus.HANDED_OFF
    assert state.agent_history[0].reason == HandoffReason.TOKEN_LIMIT


def test_compressed_summary():
    """Test compressed summary generation for handoff."""
    state = TaskState(task_goal="Build a REST API")
    state.pending_tasks = ["Add authentication", "Write tests"]
    state.current_files = {"main.py": "abc123", "models.py": "def456"}
    state.add_error("ImportError", "No module named 'flask'")

    step = StepResult(description="Create project scaffold")
    state.add_completed_step(step)

    summary = state.get_compressed_summary()
    assert "Build a REST API" in summary
    assert "Create project scaffold" in summary
    assert "main.py" in summary
    assert "Add authentication" in summary
    assert "ImportError" in summary
    assert "DO NOT REDO" in summary


def test_task_state_serialization():
    """Test round-trip serialization to dict and back."""
    state = TaskState(task_goal="Serialize test")
    state.pending_tasks = ["Step 1", "Step 2"]
    state.add_error("TestError", "something broke")
    step = StepResult(description="Init project", files_created=["main.py"])
    state.add_completed_step(step)

    # Serialize
    data = state.to_storage_dict()
    json_str = json.dumps(data)

    # Deserialize
    restored = TaskState.from_storage_dict(json.loads(json_str))
    assert restored.task_goal == "Serialize test"
    assert len(restored.completed_steps) == 1
    assert len(restored.known_errors) == 1
    assert restored.pending_tasks == ["Step 1", "Step 2"]


def test_token_usage_snapshot():
    """Test TokenUsageSnapshot model."""
    usage = TokenUsageSnapshot(
        prompt_tokens=100,
        completion_tokens=50,
        total_tokens=150,
        estimated_cost=0.001,
        model="anthropic/claude-sonnet-4",
    )
    assert usage.total_tokens == 150
    assert usage.model == "anthropic/claude-sonnet-4"


def test_step_result_fields():
    """Test StepResult with all fields."""
    step = StepResult(
        description="Write database module",
        step_number=3,
        status=StepStatus.COMPLETED,
        output="Created db.py with SQLite integration",
        files_created=["db.py"],
        files_modified=["config.py"],
        agent_role=AgentRole.CODER,
    )
    assert step.step_number == 3
    assert step.files_created == ["db.py"]
    assert step.agent_role == AgentRole.CODER
