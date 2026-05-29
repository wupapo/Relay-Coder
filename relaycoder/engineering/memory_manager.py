"""
Engineering Memory Manager — persistent engineering memory.

Manages loading, saving, and querying project engineering state.
Provides role-aware context extraction so each agent receives
only the relevant engineering context it needs.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from relaycoder.core.state import AgentRole, StepResult
from relaycoder.engineering.project_state import ProjectState
from relaycoder.utils.logger import get_logger

logger = get_logger("engineering_memory")


class EngineeringMemory:
    """
    Manages persistent engineering memory.

    This is NOT conversational memory. It stores:
    - Architecture decisions
    - Dependency graphs
    - File relationships
    - Known and resolved bugs
    - Coding patterns
    - Failed attempts
    - Project structure
    - Execution history
    """

    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._state: Optional[ProjectState] = None

    def _state_path(self, session_id: str = "default") -> Path:
        """Get the path for a session's engineering state."""
        return self.data_dir / f"project_state_{session_id}.json"

    def load(self, session_id: str = "default") -> ProjectState:
        """
        Load engineering state for a session.

        Creates a new state if none exists.
        """
        path = self._state_path(session_id)
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                self._state = ProjectState.from_storage_dict(data)
                logger.info("engineering_state_loaded", session_id=session_id, version=self._state.version)
                return self._state
            except Exception as e:
                logger.warning("engineering_state_load_failed", error=str(e))

        # Create new state
        self._state = ProjectState(session_id=session_id)
        logger.info("engineering_state_created", session_id=session_id)
        return self._state

    def save(self, state: Optional[ProjectState] = None, session_id: str = "default"):
        """Save engineering state to disk."""
        state = state or self._state
        if state is None:
            return

        path = self._state_path(session_id or state.session_id or "default")
        try:
            path.write_text(
                json.dumps(state.to_storage_dict(), indent=2, default=str),
                encoding="utf-8",
            )
            logger.debug("engineering_state_saved", session_id=session_id, version=state.version)
        except Exception as e:
            logger.error("engineering_state_save_failed", error=str(e))

    @property
    def state(self) -> ProjectState:
        """Get the current state, loading default if needed."""
        if self._state is None:
            self._state = self.load()
        return self._state

    def update_from_step(self, step_result: StepResult, session_id: str = "default"):
        """
        Auto-extract engineering knowledge from a step result.

        Called after each agent step to update engineering memory
        with patterns, files modified, errors encountered, etc.
        """
        state = self.state

        # Track file modifications
        for f in step_result.files_created:
            state.record_file_created(f)
        for f in step_result.files_modified:
            state.record_file_modified(f)

        # Track errors as potential bugs
        for error_msg in step_result.errors:
            state.add_failure(error_msg[:200])

        # Auto-detect patterns from step description
        desc_lower = (step_result.description or "").lower()
        if "test" in desc_lower:
            state.add_pattern("test-driven")
        if "api" in desc_lower or "endpoint" in desc_lower:
            state.add_pattern("api-first")
        if "refactor" in desc_lower:
            state.add_pattern("incremental-refactoring")

        state.mark_updated()
        self.save(state, session_id)

    def get_context_for_agent(self, agent_role: AgentRole, max_length: int = 1500) -> str:
        """
        Get minimal relevant engineering context for a specific agent.

        Each agent role gets different context:
        - Planner: architecture, patterns, file structure
        - Coder: patterns, known bugs to avoid, recent files
        - Debugger: bugs, failures, execution history
        - Reviewer: architecture decisions, patterns, known bugs
        """
        state = self.state
        parts = []

        if agent_role == AgentRole.PLANNER:
            if state.architecture_summary:
                parts.append(f"ARCHITECTURE: {state.architecture_summary[:400]}")
            if state.coding_patterns:
                parts.append(f"PATTERNS: {', '.join(state.coding_patterns[:5])}")
            if state.created_files:
                parts.append(f"PROJECT FILES: {', '.join(state.created_files[-15:])}")
            if state.architecture_decisions:
                recent = state.architecture_decisions[-3:]
                parts.append("DECISIONS:\n" + "\n".join(
                    f"  - {d.title}: {d.description[:80]}" for d in recent
                ))

        elif agent_role == AgentRole.CODER:
            if state.coding_patterns:
                parts.append(f"FOLLOW PATTERNS: {', '.join(state.coding_patterns[:5])}")
            if state.known_bugs:
                parts.append("AVOID KNOWN BUGS:\n" + "\n".join(
                    f"  - {b.description[:80]}" for b in state.known_bugs[:3]
                ))
            if state.recent_failures:
                parts.append("AVOID RECENT FAILURES:\n" + "\n".join(
                    f"  - {f[:80]}" for f in state.recent_failures[:3]
                ))
            if state.modified_files:
                parts.append(f"RECENTLY MODIFIED: {', '.join(state.modified_files[-5:])}")

        elif agent_role == AgentRole.DEBUGGER:
            if state.known_bugs:
                parts.append("KNOWN BUGS:\n" + "\n".join(
                    f"  - [{b.bug_id}] {b.description[:100]} (file: {b.file_path})"
                    for b in state.known_bugs[:5]
                ))
            if state.recent_failures:
                parts.append("RECENT FAILURES:\n" + "\n".join(
                    f"  - {f[:100]}" for f in state.recent_failures[:5]
                ))
            if state.execution_history:
                recent_exec = [e for e in state.execution_history[-5:] if not e.success]
                if recent_exec:
                    parts.append("FAILED EXECUTIONS:\n" + "\n".join(
                        f"  - {e.file_path}: {e.stderr_summary[:80]}" for e in recent_exec
                    ))

        elif agent_role == AgentRole.REVIEWER:
            if state.architecture_summary:
                parts.append(f"ARCHITECTURE: {state.architecture_summary[:300]}")
            if state.coding_patterns:
                parts.append(f"EXPECTED PATTERNS: {', '.join(state.coding_patterns[:5])}")
            if state.known_bugs:
                parts.append(f"OUTSTANDING BUGS: {len(state.known_bugs)}")
            if state.resolved_bugs:
                parts.append(f"RESOLVED BUGS: {len(state.resolved_bugs)}")

        if not parts:
            return ""

        context = "\n--- ENGINEERING CONTEXT ---\n" + "\n\n".join(parts) + "\n--- END CONTEXT ---"
        return context[:max_length]

    def set_project_goal(self, goal: str):
        """Set the project goal."""
        self.state.project_goal = goal
        self.state.mark_updated()

    def set_architecture_summary(self, summary: str):
        """Set the architecture summary."""
        self.state.architecture_summary = summary
        self.state.mark_updated()

    def set_current_focus(self, focus: str):
        """Set what the project is currently focused on."""
        self.state.current_focus = focus
        self.state.mark_updated()

    def set_next_step(self, step: str):
        """Set the recommended next step."""
        self.state.next_recommended_step = step
        self.state.mark_updated()

    def get_state_summary(self) -> dict[str, Any]:
        """Get a summary for CLI display."""
        state = self.state
        return {
            "project_goal": state.project_goal[:100] if state.project_goal else "(not set)",
            "current_focus": state.current_focus or "(none)",
            "known_bugs": len(state.known_bugs),
            "resolved_bugs": len(state.resolved_bugs),
            "patterns": state.coding_patterns[:5],
            "modified_files": len(state.modified_files),
            "created_files": len(state.created_files),
            "failures": len(state.recent_failures),
            "decisions": len(state.architecture_decisions),
            "version": state.version,
            "updated_at": state.updated_at.isoformat() if state.updated_at else "",
        }
