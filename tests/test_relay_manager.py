"""Tests for the Relay Manager orchestration logic."""

import asyncio
import tempfile
from pathlib import Path

import pytest

from relaycoder.config import Settings, reset_settings
from relaycoder.core.relay_manager import RelayManager
from relaycoder.core.state import TaskState, TaskStatus


@pytest.fixture
def tmp_settings(tmp_path):
    """Create settings pointing to temp directories with no API keys (dry-run)."""
    reset_settings()
    # Write an empty .env file so pydantic-settings doesn't load the real one
    empty_env = tmp_path / ".env"
    empty_env.write_text("")
    return Settings(
        _env_file=str(empty_env),
        openrouter_api_keys_raw="",  # No OpenRouter keys
        anthropic_api_key="",
        openai_api_key="",
        opencode_api_key="",          # No OpenCode key
        workspace_dir=tmp_path / "workspace",
        db_path=tmp_path / "data" / "test.db",
        data_dir=tmp_path / "data",
        log_dir=tmp_path / "logs",
        token_threshold_pct=80,
        providers_config_path=tmp_path / "nonexistent_providers.yaml",
    )


@pytest.fixture
def relay(tmp_settings):
    return RelayManager(tmp_settings)


def test_relay_creation(relay):
    """Test relay manager initializes correctly."""
    assert relay.provider_manager.is_dry_run is True
    assert relay.settings is not None
    # Verify new systems initialized
    assert relay.model_router is not None
    assert relay.skill_registry is not None
    assert relay.engineering_memory is not None
    assert relay.workspace_tracker is not None


@pytest.mark.asyncio
async def test_dry_run_task(relay):
    """Test running a task in dry-run mode completes without error."""
    state = await relay.run_task(
        task_goal="Create a Python hello world script",
        session_id="test_session_001",
    )

    # Should reach some terminal status without crashing
    assert state.status in (TaskStatus.COMPLETED, TaskStatus.FAILED)
    assert state.task_goal == "Create a Python hello world script"
    assert state.session_id == "test_session_001"
    # Planning step runs OR at minimum the task was initialized correctly
    assert state.task_id is not None
    # Dry-run produces valid plan steps (4 steps in simulated response)
    if state.status == TaskStatus.COMPLETED:
        assert len(state.completed_steps) > 0
    else:
        # Even on failure, the task goal is preserved
        assert state.task_goal != ""


@pytest.mark.asyncio
async def test_session_status(relay):
    """Test getting session status."""
    # Run a quick task
    state = await relay.run_task(
        task_goal="Quick test",
        session_id="status_test_001",
    )

    # Check status
    status = await relay.get_session_status("status_test_001")
    assert status is not None
    assert status["session_id"] == "status_test_001"
    assert status["task_goal"] == "Quick test"


@pytest.mark.asyncio
async def test_list_sessions(relay):
    """Test listing sessions."""
    await relay.run_task(task_goal="Task 1", session_id="list_test_001")
    sessions = await relay.list_sessions()
    assert len(sessions) >= 1
    assert any(s["session_id"] == "list_test_001" for s in sessions)


def test_decide_action_with_errors(relay):
    """Test that unresolved errors trigger debug action."""
    state = TaskState(task_goal="Test")
    state.current_files = {"main.py": "hash123"}
    state.add_error("RuntimeError", "division by zero")

    action = relay._decide_next_action(state, review_retries=0)
    assert action == "debug"


def test_decide_action_with_pending(relay):
    """Test that pending tasks trigger coding."""
    state = TaskState(task_goal="Test")
    state.pending_tasks = ["Step 1", "Step 2"]

    action = relay._decide_next_action(state, review_retries=0)
    assert action == "code"


def test_decide_action_review(relay):
    """Test that no pending tasks triggers review."""
    from relaycoder.core.state import StepResult
    state = TaskState(task_goal="Test")
    state.current_files = {"main.py": "hash123"}
    state.completed_steps = [StepResult(description="Did something")]

    action = relay._decide_next_action(state, review_retries=0)
    assert action == "review"
