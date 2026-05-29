"""
Differential Workspace Tracker — diff-based change detection.

Reduces token waste by detecting when files have actually changed
before writing them. Provides incremental snapshots and
checkpoint deduplication.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from relaycoder.utils.logger import get_logger

logger = get_logger("workspace_tracker")


def _sha256(content: str) -> str:
    """Compute truncated SHA-256 hash."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]


@dataclass
class FileChange:
    """Record of a single file change."""
    path: str
    change_type: str  # "created", "modified", "deleted", "unchanged"
    old_hash: str = ""
    new_hash: str = ""
    size_delta: int = 0


@dataclass
class WorkspaceDiff:
    """Summary of changes between two workspace snapshots."""
    created: list[str] = field(default_factory=list)
    modified: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    changes: list[FileChange] = field(default_factory=list)

    @property
    def has_changes(self) -> bool:
        return bool(self.created or self.modified or self.deleted)

    @property
    def total_changed(self) -> int:
        return len(self.created) + len(self.modified) + len(self.deleted)

    def get_summary(self) -> str:
        """Human-readable change summary."""
        parts = []
        if self.created:
            parts.append(f"Created: {', '.join(self.created)}")
        if self.modified:
            parts.append(f"Modified: {', '.join(self.modified)}")
        if self.deleted:
            parts.append(f"Deleted: {', '.join(self.deleted)}")
        if self.unchanged:
            parts.append(f"Unchanged: {len(self.unchanged)} files")
        return " | ".join(parts) if parts else "No changes"


class WorkspaceTracker:
    """
    Tracks workspace file changes using content hashing.

    Provides diff-based updates to avoid redundant file writes,
    reduces checkpoint sizes through deduplication, and tracks
    write statistics for transparency.
    """

    def __init__(self):
        self._baseline_hashes: dict[str, str] = {}  # path -> hash at baseline
        self._current_hashes: dict[str, str] = {}   # path -> current hash
        self._write_stats = {
            "total_writes": 0,
            "skipped_writes": 0,
            "actual_writes": 0,
        }

    def set_baseline(self, file_hashes: dict[str, str]):
        """
        Set the baseline snapshot for diff comparison.

        Called at session start or after checkpoint.
        """
        self._baseline_hashes = dict(file_hashes)
        self._current_hashes = dict(file_hashes)
        logger.debug("baseline_set", files=len(file_hashes))

    def snapshot_hashes(self, workspace_dir: Path) -> dict[str, str]:
        """
        Compute fresh hashes for all files in workspace.

        Args:
            workspace_dir: Path to workspace directory

        Returns:
            dict of relative_path -> content_hash
        """
        hashes = {}
        if not workspace_dir.exists():
            return hashes

        ignore_dirs = {
            "__pycache__", ".git", ".snapshots", "node_modules",
            ".venv", "venv", ".env", ".mypy_cache", ".pytest_cache",
            ".tox", "dist", "build",
        }

        for p in workspace_dir.rglob("*"):
            # Check if any parent folder is in the ignore list
            if any(part in ignore_dirs or part.endswith(".egg-info") for part in p.parts):
                continue
            if p.is_file() and not p.name.endswith(".tmp"):
                rel = str(p.relative_to(workspace_dir))
                try:
                    content = p.read_text(encoding="utf-8")
                    hashes[rel] = _sha256(content)
                except (UnicodeDecodeError, PermissionError):
                    pass

        return hashes

    def detect_changes(
        self,
        old_hashes: Optional[dict[str, str]] = None,
        new_hashes: Optional[dict[str, str]] = None,
    ) -> WorkspaceDiff:
        """
        Detect changes between two snapshots.

        Uses baseline and current if old/new not provided.
        """
        old = old_hashes or self._baseline_hashes
        new = new_hashes or self._current_hashes

        diff = WorkspaceDiff()

        # Check for created and modified files
        for path, new_hash in new.items():
            if path not in old:
                diff.created.append(path)
                diff.changes.append(FileChange(
                    path=path, change_type="created", new_hash=new_hash,
                ))
            elif old[path] != new_hash:
                diff.modified.append(path)
                diff.changes.append(FileChange(
                    path=path, change_type="modified",
                    old_hash=old[path], new_hash=new_hash,
                ))
            else:
                diff.unchanged.append(path)

        # Check for deleted files
        for path in old:
            if path not in new:
                diff.deleted.append(path)
                diff.changes.append(FileChange(
                    path=path, change_type="deleted", old_hash=old[path],
                ))

        return diff

    def should_write(self, path: str, new_content: str) -> bool:
        """
        Check if a file write is necessary.

        Returns False if the file content hasn't changed,
        avoiding redundant writes that waste disk I/O and
        inflate checkpoints.
        """
        self._write_stats["total_writes"] += 1
        new_hash = _sha256(new_content)
        current_hash = self._current_hashes.get(path)

        if current_hash == new_hash:
            self._write_stats["skipped_writes"] += 1
            logger.debug("write_skipped", path=path, reason="unchanged")
            return False

        self._write_stats["actual_writes"] += 1
        return True

    def record_write(self, path: str, content: str):
        """Record that a file was written (update current hashes)."""
        self._current_hashes[path] = _sha256(content)

    def record_delete(self, path: str):
        """Record that a file was deleted."""
        self._current_hashes.pop(path, None)

    def get_changed_files_since_baseline(self) -> list[str]:
        """Get list of files that changed since baseline."""
        diff = self.detect_changes()
        return diff.created + diff.modified

    def get_unchanged_files(self) -> list[str]:
        """Get list of files unchanged since baseline."""
        diff = self.detect_changes()
        return diff.unchanged

    @property
    def write_stats(self) -> dict[str, int]:
        """Get write statistics."""
        return dict(self._write_stats)

    @property
    def skip_rate(self) -> float:
        """Percentage of writes that were skipped."""
        total = self._write_stats["total_writes"]
        if total == 0:
            return 0.0
        return self._write_stats["skipped_writes"] / total * 100

    # ── File snapshot storage for diff generation ──

    def store_file_snapshot(self, path: str, content: str):
        """Store a snapshot of a file's content for later diffing."""
        if not hasattr(self, "_file_snapshots"):
            self._file_snapshots: dict[str, str] = {}
        self._file_snapshots[path] = content

    def get_file_snapshot(self, path: str) -> Optional[str]:
        """Retrieve a stored file snapshot."""
        if not hasattr(self, "_file_snapshots"):
            return None
        return self._file_snapshots.get(path)

    def generate_unified_diff(
        self,
        workspace_dir: Path,
        changed_files: Optional[list[str]] = None,
    ) -> str:
        """
        Generate unified diffs for changed files.

        Compares stored snapshots (pre-change) against current disk content.
        Returns a single string with all diffs concatenated, suitable for
        injection into the ReviewerAgent prompt.
        """
        import difflib

        if not hasattr(self, "_file_snapshots"):
            self._file_snapshots = {}

        if changed_files is None:
            changed_files = self.get_changed_files_since_baseline()

        diff_parts: list[str] = []
        total_chars = 0
        max_chars = 6000  # Cap to prevent token waste

        for rel_path in changed_files:
            if total_chars >= max_chars:
                diff_parts.append(f"\n... and {len(changed_files) - len(diff_parts)} more files changed")
                break

            full_path = workspace_dir / rel_path
            old_content = self._file_snapshots.get(rel_path, "")
            try:
                new_content = full_path.read_text(encoding="utf-8")
            except (FileNotFoundError, UnicodeDecodeError):
                continue

            if old_content == new_content:
                continue

            old_lines = old_content.splitlines(keepends=True)
            new_lines = new_content.splitlines(keepends=True)

            diff = difflib.unified_diff(
                old_lines, new_lines,
                fromfile=f"a/{rel_path}",
                tofile=f"b/{rel_path}",
                n=3,
            )
            diff_text = "".join(diff)
            if diff_text:
                diff_parts.append(diff_text)
                total_chars += len(diff_text)

        if not diff_parts:
            return ""

        return "\n".join(diff_parts)

    def take_pre_change_snapshots(self, workspace_dir: Path, files: Optional[list[str]] = None):
        """
        Snapshot all workspace files before a coding step.

        Call this BEFORE the Coder/Debugger runs to capture the
        "before" state for diff generation.
        """
        if not hasattr(self, "_file_snapshots"):
            self._file_snapshots = {}

        if files:
            target_files = files
        else:
            target_files = []
            if workspace_dir.exists():
                for p in workspace_dir.rglob("*"):
                    if p.is_file() and ".snapshots" not in str(p):
                        target_files.append(str(p.relative_to(workspace_dir)))

        for rel_path in target_files:
            full_path = workspace_dir / rel_path
            try:
                content = full_path.read_text(encoding="utf-8")
                self._file_snapshots[rel_path] = content
            except (FileNotFoundError, UnicodeDecodeError):
                pass

