"""
Abstract memory store interface.

All persistence backends implement this ABC.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Optional

from relaycoder.core.state import TaskState


class MemoryStore(ABC):
    """Abstract interface for persistent storage."""

    @abstractmethod
    async def initialize(self):
        """Initialize the store (create tables, connect, etc.)."""
        ...

    @abstractmethod
    async def close(self):
        """Close the store connection."""
        ...

    # ── Session Management ──

    @abstractmethod
    async def save_session(self, session_id: str, metadata: dict[str, Any]):
        """Create or update a session record."""
        ...

    @abstractmethod
    async def get_session(self, session_id: str) -> Optional[dict[str, Any]]:
        """Get session metadata."""
        ...

    @abstractmethod
    async def list_sessions(self, limit: int = 20) -> list[dict[str, Any]]:
        """List recent sessions."""
        ...

    # ── Task State ──

    @abstractmethod
    async def save_state(self, state: TaskState):
        """Save or update task state."""
        ...

    @abstractmethod
    async def load_state(self, task_id: str) -> Optional[TaskState]:
        """Load task state by ID."""
        ...

    @abstractmethod
    async def load_latest_state(self, session_id: str) -> Optional[TaskState]:
        """Load the most recent task state for a session."""
        ...

    # ── Handoff Logs ──

    @abstractmethod
    async def log_handoff(self, task_id: str, handoff_data: dict[str, Any]):
        """Log a handoff event."""
        ...

    @abstractmethod
    async def get_handoffs(self, task_id: str) -> list[dict[str, Any]]:
        """Get all handoffs for a task."""
        ...

    # ── File Snapshots ──

    @abstractmethod
    async def save_file_snapshot(
        self, task_id: str, checkpoint_id: str, file_path: str, content: str
    ):
        """Save a file snapshot for a checkpoint."""
        ...

    @abstractmethod
    async def get_file_snapshots(
        self, task_id: str, checkpoint_id: str
    ) -> dict[str, str]:
        """Get all file snapshots for a checkpoint."""
        ...

    # ── Agent Logs ──

    @abstractmethod
    async def log_agent_action(
        self, task_id: str, agent_role: str, action: str, details: dict[str, Any]
    ):
        """Log an agent action for audit trail."""
        ...
