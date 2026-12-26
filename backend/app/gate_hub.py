"""WebSocket connection hub for gate hardware agents (gate_client)."""

import asyncio
from dataclasses import dataclass, field
import logging
from typing import Any, Dict, Optional

from fastapi import WebSocket

from app.db import utc_now_iso

logger = logging.getLogger("central.gate_hub")


@dataclass
class ConnectedGate:
    """Represents a currently connected gate hardware agent over WebSocket."""

    gate_id: str
    websocket: WebSocket
    connected_at: str = field(default_factory=utc_now_iso)
    last_seen_at: str = field(default_factory=utc_now_iso)
    capabilities: Dict[str, Any] = field(default_factory=dict)


class GateConnectionHub:
    """Maintains active WebSocket channels to gate SBCs and dispatches control commands."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._connections: Dict[str, ConnectedGate] = {}
        self._last_seen_history: Dict[str, str] = {}

    async def register(
        self,
        gate_id: str,
        websocket: WebSocket,
        capabilities: Optional[Dict[str, Any]] = None,
    ) -> ConnectedGate:
        """Registers an active gate WebSocket connection, closing any stale previous session."""
        now = utc_now_iso()
        old_ws: Optional[WebSocket] = None
        async with self._lock:
            existing = self._connections.get(gate_id)
            if existing is not None and existing.websocket is not websocket:
                old_ws = existing.websocket
            entry = ConnectedGate(
                gate_id=gate_id,
                websocket=websocket,
                connected_at=now,
                last_seen_at=now,
                capabilities=capabilities or {},
            )
            self._connections[gate_id] = entry
            self._last_seen_history[gate_id] = now

        if old_ws is not None:
            try:
                await old_ws.close(code=1012, reason="Superseded by newer gate connection")
            except Exception:
                pass
        logger.info("Gate '%s' connected via WebSocket.", gate_id)
        return entry

    async def unregister(self, gate_id: str, websocket: WebSocket) -> None:
        """Removes a gate WebSocket entry on disconnect and records its last-seen timestamp."""
        async with self._lock:
            current = self._connections.get(gate_id)
            if current is not None and current.websocket is websocket:
                self._last_seen_history[gate_id] = utc_now_iso()
                del self._connections[gate_id]
                logger.info("Gate '%s' disconnected from WebSocket.", gate_id)

    async def touch(self, gate_id: str, capabilities: Optional[Dict[str, Any]] = None) -> None:
        """Refreshes the gate's heartbeat timestamp and merges reported hardware capabilities."""
        now = utc_now_iso()
        async with self._lock:
            self._last_seen_history[gate_id] = now
            entry = self._connections.get(gate_id)
            if entry is not None:
                entry.last_seen_at = now
                if capabilities:
                    entry.capabilities.update(capabilities)

    def is_online(self, gate_id: str) -> bool:
        """Returns True if the gate currently maintains an active control WebSocket."""
        return gate_id in self._connections

    def get_last_seen(self, gate_id: str) -> Optional[str]:
        """Returns the last UTC ISO timestamp of activity for the given gate, if ever seen."""
        if gate_id in self._connections:
            return self._connections[gate_id].last_seen_at
        return self._last_seen_history.get(gate_id)

    async def send_command(self, gate_id: str, payload: Dict[str, Any]) -> bool:
        """Sends a JSON command (`unlock`, `join_call`, `leave_call`, `play_audio`, `ring_ended`) to a gate."""
        async with self._lock:
            entry = self._connections.get(gate_id)

        if entry is None:
            logger.warning(
                "Cannot send command '%s' to gate '%s': gate is offline.",
                payload.get("cmd"),
                gate_id,
            )
            return False

        try:
            await entry.websocket.send_json(payload)
            return True
        except Exception as err:
            logger.error(
                "Error sending command '%s' to gate '%s': %s",
                payload.get("cmd"),
                gate_id,
                err,
            )
            await self.unregister(gate_id, entry.websocket)
            return False
