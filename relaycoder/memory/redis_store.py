"""
Redis-based memory store (optional).

Same MemoryStore interface, backed by Redis for horizontal scaling.
Only activated when REDIS_URL is configured.
"""

from __future__ import annotations

import json
from typing import Any, Optional

from relaycoder.core.state import TaskState
from relaycoder.memory.store import MemoryStore
from relaycoder.utils.logger import get_logger

logger = get_logger("redis_store")


class RedisStore(MemoryStore):
    """
    Redis implementation of MemoryStore.

    Requires: pip install redis
    Set REDIS_URL in .env to activate.
    """

    def __init__(self, redis_url: str):
        self.redis_url = redis_url
        self._redis = None

    async def initialize(self):
        try:
            import redis.asyncio as aioredis
            self._redis = aioredis.from_url(self.redis_url, decode_responses=True)
            await self._redis.ping()
            logger.info("redis_initialized", url=self.redis_url.split("@")[-1])
        except ImportError:
            raise RuntimeError("Redis support requires: pip install redis")
        except Exception as e:
            raise RuntimeError(f"Failed to connect to Redis: {e}")

    async def close(self):
        if self._redis:
            await self._redis.close()

    async def save_session(self, session_id: str, metadata: dict[str, Any]):
        await self._redis.hset(f"session:{session_id}", mapping={
            "metadata": json.dumps(metadata),
            "status": metadata.get("status", "active"),
        })

    async def get_session(self, session_id: str) -> Optional[dict[str, Any]]:
        data = await self._redis.hgetall(f"session:{session_id}")
        if data:
            meta = json.loads(data.get("metadata", "{}"))
            return {"session_id": session_id, **meta}
        return None

    async def list_sessions(self, limit: int = 20) -> list[dict[str, Any]]:
        keys = []
        async for key in self._redis.scan_iter(match="session:*", count=limit):
            keys.append(key)
            if len(keys) >= limit:
                break
        sessions = []
        for key in keys:
            sid = key.replace("session:", "")
            session = await self.get_session(sid)
            if session:
                sessions.append(session)
        return sessions

    async def save_state(self, state: TaskState):
        data = json.dumps(state.to_storage_dict())
        await self._redis.set(f"state:{state.task_id}", data)
        await self._redis.set(f"session_state:{state.session_id}", state.task_id)

    async def load_state(self, task_id: str) -> Optional[TaskState]:
        data = await self._redis.get(f"state:{task_id}")
        if data:
            return TaskState.from_storage_dict(json.loads(data))
        return None

    async def load_latest_state(self, session_id: str) -> Optional[TaskState]:
        task_id = await self._redis.get(f"session_state:{session_id}")
        if task_id:
            return await self.load_state(task_id)
        return None

    async def log_handoff(self, task_id: str, handoff_data: dict[str, Any]):
        await self._redis.rpush(f"handoffs:{task_id}", json.dumps(handoff_data))

    async def get_handoffs(self, task_id: str) -> list[dict[str, Any]]:
        items = await self._redis.lrange(f"handoffs:{task_id}", 0, -1)
        return [json.loads(item) for item in items]

    async def save_file_snapshot(
        self, task_id: str, checkpoint_id: str, file_path: str, content: str
    ):
        key = f"snapshot:{task_id}:{checkpoint_id}"
        await self._redis.hset(key, file_path, content)

    async def get_file_snapshots(
        self, task_id: str, checkpoint_id: str
    ) -> dict[str, str]:
        key = f"snapshot:{task_id}:{checkpoint_id}"
        return await self._redis.hgetall(key)

    async def log_agent_action(
        self, task_id: str, agent_role: str, action: str, details: dict[str, Any]
    ):
        entry = json.dumps({"agent_role": agent_role, "action": action, **details})
        await self._redis.rpush(f"agent_log:{task_id}", entry)
