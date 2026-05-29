"""
SQLite-based persistent memory store.

Default storage backend using aiosqlite for async operations.
Stores task state, handoff logs, file snapshots, and agent actions.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from uuid import uuid4

import aiosqlite

from relaycoder.core.state import TaskState
from relaycoder.memory.store import MemoryStore
from relaycoder.utils.logger import get_logger

logger = get_logger("sqlite_store")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    task_goal TEXT,
    status TEXT DEFAULT 'active',
    metadata_json TEXT DEFAULT '{}',
    created_at TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS task_states (
    task_id TEXT PRIMARY KEY,
    session_id TEXT,
    state_json TEXT NOT NULL,
    created_at TEXT,
    updated_at TEXT,
    FOREIGN KEY (session_id) REFERENCES sessions(session_id)
);

CREATE TABLE IF NOT EXISTS handoff_logs (
    id TEXT PRIMARY KEY,
    task_id TEXT,
    from_agent TEXT,
    to_agent TEXT,
    reason TEXT,
    summary TEXT,
    token_usage_json TEXT,
    timestamp TEXT,
    FOREIGN KEY (task_id) REFERENCES task_states(task_id)
);

CREATE TABLE IF NOT EXISTS file_snapshots (
    id TEXT PRIMARY KEY,
    task_id TEXT,
    checkpoint_id TEXT,
    file_path TEXT,
    content TEXT,
    created_at TEXT,
    FOREIGN KEY (task_id) REFERENCES task_states(task_id)
);

CREATE TABLE IF NOT EXISTS agent_logs (
    id TEXT PRIMARY KEY,
    task_id TEXT,
    agent_role TEXT,
    action TEXT,
    details_json TEXT,
    timestamp TEXT,
    FOREIGN KEY (task_id) REFERENCES task_states(task_id)
);

CREATE INDEX IF NOT EXISTS idx_task_states_session ON task_states(session_id);
CREATE INDEX IF NOT EXISTS idx_handoff_logs_task ON handoff_logs(task_id);
CREATE INDEX IF NOT EXISTS idx_file_snapshots_task ON file_snapshots(task_id, checkpoint_id);
CREATE INDEX IF NOT EXISTS idx_agent_logs_task ON agent_logs(task_id);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class SQLiteStore(MemoryStore):
    """SQLite implementation of MemoryStore."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self._db: Optional[aiosqlite.Connection] = None

    async def initialize(self):
        """Create database and tables."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db = await aiosqlite.connect(str(self.db_path))
        self._db.row_factory = aiosqlite.Row
        await self._db.executescript(SCHEMA_SQL)
        await self._db.commit()
        logger.info("sqlite_initialized", path=str(self.db_path))

    async def close(self):
        if self._db:
            await self._db.close()
            self._db = None

    async def _get_db(self) -> aiosqlite.Connection:
        if self._db is None:
            await self.initialize()
        return self._db

    # ── Session Management ──

    async def save_session(self, session_id: str, metadata: dict[str, Any]):
        db = await self._get_db()
        now = _now_iso()
        await db.execute(
            """INSERT INTO sessions (session_id, task_goal, status, metadata_json, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(session_id) DO UPDATE SET
                 status=excluded.status, metadata_json=excluded.metadata_json, updated_at=excluded.updated_at""",
            (
                session_id,
                metadata.get("task_goal", ""),
                metadata.get("status", "active"),
                json.dumps(metadata),
                now,
                now,
            ),
        )
        await db.commit()

    async def get_session(self, session_id: str) -> Optional[dict[str, Any]]:
        db = await self._get_db()
        async with db.execute(
            "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                return {
                    "session_id": row["session_id"],
                    "task_goal": row["task_goal"],
                    "status": row["status"],
                    "metadata": json.loads(row["metadata_json"]),
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                }
        return None

    async def list_sessions(self, limit: int = 20) -> list[dict[str, Any]]:
        db = await self._get_db()
        async with db.execute(
            "SELECT * FROM sessions ORDER BY updated_at DESC LIMIT ?", (limit,)
        ) as cursor:
            rows = await cursor.fetchall()
            return [
                {
                    "session_id": r["session_id"],
                    "task_goal": r["task_goal"],
                    "status": r["status"],
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                }
                for r in rows
            ]

    # ── Task State ──

    async def save_state(self, state: TaskState):
        db = await self._get_db()
        now = _now_iso()
        state_json = json.dumps(state.to_storage_dict())
        await db.execute(
            """INSERT INTO task_states (task_id, session_id, state_json, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(task_id) DO UPDATE SET
                 state_json=excluded.state_json, updated_at=excluded.updated_at""",
            (state.task_id, state.session_id, state_json, now, now),
        )
        await db.commit()

    async def load_state(self, task_id: str) -> Optional[TaskState]:
        db = await self._get_db()
        async with db.execute(
            "SELECT state_json FROM task_states WHERE task_id = ?", (task_id,)
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                data = json.loads(row["state_json"])
                return TaskState.from_storage_dict(data)
        return None

    async def load_latest_state(self, session_id: str) -> Optional[TaskState]:
        db = await self._get_db()
        async with db.execute(
            "SELECT state_json FROM task_states WHERE session_id = ? ORDER BY updated_at DESC LIMIT 1",
            (session_id,),
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                data = json.loads(row["state_json"])
                return TaskState.from_storage_dict(data)
        return None

    # ── Handoff Logs ──

    async def log_handoff(self, task_id: str, handoff_data: dict[str, Any]):
        db = await self._get_db()
        await db.execute(
            """INSERT INTO handoff_logs (id, task_id, from_agent, to_agent, reason, summary, token_usage_json, timestamp)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                uuid4().hex[:12],
                task_id,
                handoff_data.get("from_agent", ""),
                handoff_data.get("to_agent", ""),
                handoff_data.get("reason", ""),
                handoff_data.get("summary", ""),
                json.dumps(handoff_data.get("token_usage", {})),
                _now_iso(),
            ),
        )
        await db.commit()

    async def get_handoffs(self, task_id: str) -> list[dict[str, Any]]:
        db = await self._get_db()
        async with db.execute(
            "SELECT * FROM handoff_logs WHERE task_id = ? ORDER BY timestamp", (task_id,)
        ) as cursor:
            rows = await cursor.fetchall()
            return [
                {
                    "from_agent": r["from_agent"],
                    "to_agent": r["to_agent"],
                    "reason": r["reason"],
                    "summary": r["summary"],
                    "token_usage": json.loads(r["token_usage_json"]),
                    "timestamp": r["timestamp"],
                }
                for r in rows
            ]

    # ── File Snapshots ──

    async def save_file_snapshot(
        self, task_id: str, checkpoint_id: str, file_path: str, content: str
    ):
        db = await self._get_db()
        await db.execute(
            """INSERT INTO file_snapshots (id, task_id, checkpoint_id, file_path, content, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (uuid4().hex[:12], task_id, checkpoint_id, file_path, content, _now_iso()),
        )
        await db.commit()

    async def get_file_snapshots(
        self, task_id: str, checkpoint_id: str
    ) -> dict[str, str]:
        db = await self._get_db()
        async with db.execute(
            "SELECT file_path, content FROM file_snapshots WHERE task_id = ? AND checkpoint_id = ?",
            (task_id, checkpoint_id),
        ) as cursor:
            rows = await cursor.fetchall()
            return {r["file_path"]: r["content"] for r in rows}

    # ── Agent Logs ──

    async def log_agent_action(
        self, task_id: str, agent_role: str, action: str, details: dict[str, Any]
    ):
        db = await self._get_db()
        await db.execute(
            """INSERT INTO agent_logs (id, task_id, agent_role, action, details_json, timestamp)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (uuid4().hex[:12], task_id, agent_role, action, json.dumps(details), _now_iso()),
        )
        await db.commit()
