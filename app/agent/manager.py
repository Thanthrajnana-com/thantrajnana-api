"""In-process registry of live agent WebSocket connections.

Single-process only: a multi-worker deployment needs the same interface backed
by Redis pub/sub, because an agent's socket lives in exactly one worker and a
job created in another worker has to reach it. `dispatch` returning False is
the seam where that swap happens -- callers already treat it as "agent not
reachable from here" rather than "agent offline".
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import WebSocket

logger = logging.getLogger(__name__)


class AgentConnectionManager:
    def __init__(self) -> None:
        self._connections: dict[str, WebSocket] = {}
        self._lock = asyncio.Lock()

    async def register(self, agent_id: str, websocket: WebSocket) -> None:
        async with self._lock:
            existing = self._connections.get(agent_id)
            self._connections[agent_id] = websocket
        if existing is not None and existing is not websocket:
            # A reconnect raced the old socket's cleanup. Drop the stale one so
            # a half-open connection cannot swallow jobs meant for the new one.
            try:
                await existing.close(code=4000, reason="Replaced by a newer connection")
            except Exception:  # noqa: BLE001 - stale socket teardown is best effort
                logger.debug("Failed closing replaced socket for agent %s", agent_id)

    async def unregister(self, agent_id: str, websocket: WebSocket) -> None:
        async with self._lock:
            if self._connections.get(agent_id) is websocket:
                self._connections.pop(agent_id, None)

    def is_online(self, agent_id: str) -> bool:
        return agent_id in self._connections

    def online_agent_ids(self) -> set[str]:
        return set(self._connections)

    async def dispatch(self, agent_id: str, message: dict[str, Any]) -> bool:
        """Send one frame to an agent. False means it is not reachable."""
        websocket = self._connections.get(agent_id)
        if websocket is None:
            return False
        try:
            await websocket.send_json(message)
            return True
        except Exception:  # noqa: BLE001 - a dead socket must not break the caller
            logger.warning("Dispatch to agent %s failed; dropping connection", agent_id)
            await self.unregister(agent_id, websocket)
            return False


agent_manager = AgentConnectionManager()
