"""WebSocket connection registry and event broadcaster."""

import asyncio
from datetime import datetime, timezone
from typing import Any

from fastapi import WebSocket

from traffic_contracts import WsEventType, WsMessage


EVENT_TOPIC_MAP: dict[WsEventType, str] = {
    WsEventType.STATE_SNAPSHOT: "snapshot",
    WsEventType.DENSITY_UPDATE: "density",
    WsEventType.SIGNAL_UPDATE: "signal",
    WsEventType.EMERGENCY_ALERT: "emergency",
    WsEventType.ROUTE_UPDATE: "emergency",
    WsEventType.V2V_NOTIFICATION: "v2v",
    WsEventType.SIMULATION_TICK: "tick",
    WsEventType.SYSTEM_STATUS: "status",
}


class ConnectionManager:
    """Manages active WebSocket clients, sequence numbering, and topic filtering."""

    def __init__(self) -> None:
        self._connections: dict[WebSocket, set[str] | None] = {}
        self._lock = asyncio.Lock()
        self._seq = 0

    @property
    def client_count(self) -> int:
        return len(self._connections)

    async def connect(self, websocket: WebSocket, topics: set[str] | None = None) -> None:
        await websocket.accept()
        async with self._lock:
            self._connections[websocket] = topics

    async def disconnect(self, websocket: WebSocket) -> None:
        async with self._lock:
            self._connections.pop(websocket, None)

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    async def send_personal(self, websocket: WebSocket, event: WsEventType, payload: dict[str, Any]) -> None:
        envelope = WsMessage(
            event=event,
            timestamp=datetime.now(timezone.utc),
            seq=self._next_seq(),
            payload=payload,
        )
        await websocket.send_json(envelope.model_dump(mode="json"))

    async def broadcast(self, event: WsEventType, payload: dict[str, Any]) -> None:
        async with self._lock:
            if not self._connections:
                return
            envelope = WsMessage(
                event=event,
                timestamp=datetime.now(timezone.utc),
                seq=self._next_seq(),
                payload=payload,
            )
            encoded = envelope.model_dump(mode="json")
            topic = EVENT_TOPIC_MAP.get(event, "all")
            targets = [
                ws
                for ws, subscribed_topics in self._connections.items()
                if subscribed_topics is None or topic in subscribed_topics
            ]

        stale: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_json(encoded)
            except Exception:
                stale.append(ws)

        if stale:
            async with self._lock:
                for ws in stale:
                    self._connections.pop(ws, None)
