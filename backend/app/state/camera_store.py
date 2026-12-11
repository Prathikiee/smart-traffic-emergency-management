"""Async-safe in-memory store for latest annotated camera JPEG frames."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone

from pydantic import BaseModel, Field

from traffic_contracts import CityTopology


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class StoredCameraFrame:
    """Immutable snapshot of the latest JPEG frame for a camera source."""

    intersection_id: str
    source_id: str
    frame_id: int
    seq: int
    frame_bytes: bytes
    received_at: datetime


@dataclass
class _CameraSourceState:
    source_id: str
    seq: int = 0
    latest_frame: StoredCameraFrame | None = None
    active_viewers: int = 0


@dataclass
class _IntersectionCameraChannel:
    intersection_id: str
    intersection_name: str
    condition: asyncio.Condition = field(default_factory=asyncio.Condition)
    intersection_seq: int = 0
    latest_source_id: str | None = None
    sources: dict[str, _CameraSourceState] = field(default_factory=dict)
    default_viewers: int = 0


class CameraSourceStatus(BaseModel):
    """Per-source camera status metadata."""

    source_id: str
    has_frame: bool
    latest_frame_id: int | None = None
    last_updated: datetime | None = None
    frame_bytes_len: int = Field(default=0, ge=0)
    active_viewers: int = Field(default=0, ge=0)


class IntersectionCameraStatus(BaseModel):
    """Camera availability and latest frame status for a single intersection."""

    intersection_id: str
    intersection_name: str
    has_frame: bool = False
    latest_source_id: str | None = None
    latest_frame_id: int | None = None
    stream_url: str
    ingest_url: str
    last_updated: datetime | None = None
    frame_bytes_len: int = Field(default=0, ge=0)
    active_viewers: int = Field(default=0, ge=0)
    sources: list[CameraSourceStatus] = Field(default_factory=list)


class CameraStatusResponse(BaseModel):
    """Response model for GET /api/v1/camera/status."""

    total_intersections: int = Field(ge=0)
    active_cameras: int = Field(ge=0)
    cameras: list[IntersectionCameraStatus] = Field(default_factory=list)


class CameraFrameStore:
    """Stores only the latest annotated JPEG frame per intersection/source in memory."""

    def __init__(self, topology: CityTopology) -> None:
        self._channels: dict[str, _IntersectionCameraChannel] = {
            intersection.intersection_id: _IntersectionCameraChannel(
                intersection_id=intersection.intersection_id,
                intersection_name=intersection.name,
            )
            for intersection in topology.intersections
        }

    def has_intersection(self, intersection_id: str) -> bool:
        return intersection_id in self._channels

    def known_intersections(self) -> list[str]:
        return sorted(self._channels.keys())

    async def put_frame(
        self,
        intersection_id: str,
        source_id: str,
        frame_id: int,
        frame_bytes: bytes,
    ) -> StoredCameraFrame:
        """Replace the latest frame for ``(intersection_id, source_id)`` and wake viewers."""
        channel = self._channels.get(intersection_id)
        if channel is None:
            raise KeyError(f"Unknown intersection_id: {intersection_id}")

        async with channel.condition:
            source_state = channel.sources.get(source_id)
            if source_state is None:
                source_state = _CameraSourceState(source_id=source_id)
                channel.sources[source_id] = source_state

            channel.intersection_seq += 1
            source_state.seq += 1
            stored = StoredCameraFrame(
                intersection_id=intersection_id,
                source_id=source_id,
                frame_id=frame_id,
                seq=source_state.seq if source_id else channel.intersection_seq,
                frame_bytes=frame_bytes,
                received_at=_utc_now(),
            )
            source_state.latest_frame = stored
            channel.latest_source_id = source_id
            channel.condition.notify_all()
            return stored

    async def wait_for_next_frame(
        self,
        intersection_id: str,
        last_marker: int,
        source_id: str | None = None,
        timeout_sec: float = 0.5,
    ) -> tuple[StoredCameraFrame | None, int]:
        """Wait efficiently until a newer frame than ``last_marker`` is available.

        Returns ``(frame, new_marker)`` where ``frame`` is ``None`` on timeout.
        """
        channel = self._channels.get(intersection_id)
        if channel is None:
            raise KeyError(f"Unknown intersection_id: {intersection_id}")

        def _check_latest() -> tuple[StoredCameraFrame | None, int]:
            if source_id is not None:
                src = channel.sources.get(source_id)
                if src is not None and src.latest_frame is not None and src.seq > last_marker:
                    return src.latest_frame, src.seq
                return None, last_marker

            if channel.latest_source_id is not None and channel.intersection_seq > last_marker:
                src = channel.sources.get(channel.latest_source_id)
                if src is not None and src.latest_frame is not None:
                    return src.latest_frame, channel.intersection_seq
            return None, last_marker

        async with channel.condition:
            frame, marker = _check_latest()
            if frame is not None:
                return frame, marker

            try:
                await asyncio.wait_for(channel.condition.wait(), timeout=timeout_sec)
            except asyncio.TimeoutError:
                return None, last_marker

            return _check_latest()

    def register_viewer(self, intersection_id: str, source_id: str | None = None) -> None:
        """Increment active stream viewer count (synchronous so finally-blocks are cancel-safe)."""
        channel = self._channels.get(intersection_id)
        if channel is None:
            return
        if source_id is not None:
            src = channel.sources.get(source_id)
            if src is None:
                src = _CameraSourceState(source_id=source_id)
                channel.sources[source_id] = src
            src.active_viewers += 1
        else:
            channel.default_viewers += 1

    def unregister_viewer(self, intersection_id: str, source_id: str | None = None) -> None:
        """Decrement active stream viewer count (synchronous so finally-blocks are cancel-safe)."""
        channel = self._channels.get(intersection_id)
        if channel is None:
            return
        if source_id is not None:
            src = channel.sources.get(source_id)
            if src is not None and src.active_viewers > 0:
                src.active_viewers -= 1
        elif channel.default_viewers > 0:
            channel.default_viewers -= 1

    async def get_status(self) -> CameraStatusResponse:
        """Build snapshot of camera sources, latest frames, and active stream viewer counts."""
        cameras: list[IntersectionCameraStatus] = []
        active_cameras = 0

        for int_id in sorted(self._channels.keys()):
            channel = self._channels[int_id]
            async with channel.condition:
                sources_status: list[CameraSourceStatus] = []
                total_viewers = channel.default_viewers

                for src_id in sorted(channel.sources.keys()):
                    src = channel.sources[src_id]
                    total_viewers += src.active_viewers
                    frame = src.latest_frame
                    sources_status.append(
                        CameraSourceStatus(
                            source_id=src_id,
                            has_frame=frame is not None,
                            latest_frame_id=frame.frame_id if frame is not None else None,
                            last_updated=frame.received_at if frame is not None else None,
                            frame_bytes_len=len(frame.frame_bytes) if frame is not None else 0,
                            active_viewers=src.active_viewers,
                        )
                    )

                latest_frame: StoredCameraFrame | None = None
                if channel.latest_source_id is not None:
                    latest_src = channel.sources.get(channel.latest_source_id)
                    if latest_src is not None:
                        latest_frame = latest_src.latest_frame

                has_frame = latest_frame is not None
                if has_frame:
                    active_cameras += 1

                cameras.append(
                    IntersectionCameraStatus(
                        intersection_id=channel.intersection_id,
                        intersection_name=channel.intersection_name,
                        has_frame=has_frame,
                        latest_source_id=channel.latest_source_id if has_frame else None,
                        latest_frame_id=latest_frame.frame_id if latest_frame is not None else None,
                        stream_url=f"/api/v1/camera/stream/{channel.intersection_id}",
                        ingest_url=f"/api/v1/camera/frames/{channel.intersection_id}",
                        last_updated=latest_frame.received_at if latest_frame is not None else None,
                        frame_bytes_len=len(latest_frame.frame_bytes) if latest_frame is not None else 0,
                        active_viewers=total_viewers,
                        sources=sources_status,
                    )
                )

        return CameraStatusResponse(
            total_intersections=len(cameras),
            active_cameras=active_cameras,
            cameras=cameras,
        )
