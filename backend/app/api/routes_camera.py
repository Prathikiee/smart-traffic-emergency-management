"""Annotated camera JPEG frame ingestion, MJPEG streaming, and camera status routes."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from fastapi import APIRouter, Header, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse

from ..state.camera_store import CameraFrameStore, CameraStatusResponse

router = APIRouter(prefix="/api/v1/camera", tags=["Camera Streaming"])

HTTP_422_STATUS = getattr(status, "HTTP_422_UNPROCESSABLE_CONTENT", 422)
HTTP_413_STATUS = getattr(status, "HTTP_413_CONTENT_TOO_LARGE", 413)
MAX_FRAME_BYTES = 10 * 1024 * 1024  # 10 MiB safety cap per single JPEG frame
MJPEG_BOUNDARY = "frame"
ALLOWED_CONTENT_TYPES = {"image/jpeg", "image/jpg", "application/octet-stream"}


def _resolve_camera_metadata(
    source_id_query: str | None,
    frame_id_query: int | None,
    source_id_header: str | None,
    frame_id_header: str | None,
) -> tuple[str, int]:
    """Extract and validate ``source_id`` and ``frame_id`` from query params or headers."""
    raw_source = source_id_query if source_id_query is not None else source_id_header
    if raw_source is None or not raw_source.strip():
        raise HTTPException(
            status_code=HTTP_422_STATUS,
            detail="Missing required metadata: provide 'source_id' query param or 'X-Source-Id' header.",
        )

    if frame_id_query is not None:
        resolved_frame_id = frame_id_query
    elif frame_id_header is not None and frame_id_header.strip():
        try:
            resolved_frame_id = int(frame_id_header.strip())
        except ValueError as exc:
            raise HTTPException(
                status_code=HTTP_422_STATUS,
                detail=f"Invalid X-Frame-Id header '{frame_id_header}': must be a non-negative integer.",
            ) from exc
    else:
        raise HTTPException(
            status_code=HTTP_422_STATUS,
            detail="Missing required metadata: provide 'frame_id' query param or 'X-Frame-Id' header.",
        )

    if resolved_frame_id < 0:
        raise HTTPException(
            status_code=HTTP_422_STATUS,
            detail=f"frame_id must be >= 0, got {resolved_frame_id}.",
        )

    return raw_source.strip(), resolved_frame_id


def _validate_jpeg_bytes(body: bytes, content_type: str | None) -> None:
    """Verify request media type and JPEG SOI/EOI markers without heavy dependencies."""
    if content_type:
        media_type = content_type.split(";", 1)[0].strip().lower()
        if media_type and media_type not in ALLOWED_CONTENT_TYPES:
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail=(
                    f"Unsupported Content-Type '{media_type}'. "
                    "Send raw JPEG bytes with Content-Type: image/jpeg."
                ),
            )

    if not body:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Empty image payload; expected JPEG image bytes.",
        )

    if len(body) > MAX_FRAME_BYTES:
        raise HTTPException(
            status_code=HTTP_413_STATUS,
            detail=f"JPEG payload exceeds maximum size of {MAX_FRAME_BYTES} bytes.",
        )

    # Every valid JPEG stream begins with SOI (FF D8 FF...) and ends with EOI (FF D9).
    if len(body) < 4 or body[:3] != b"\xff\xd8\xff" or body[-2:] != b"\xff\xd9":
        raise HTTPException(
            status_code=HTTP_422_STATUS,
            detail="Invalid JPEG content: missing JPEG SOI/EOI markers.",
        )


def _format_mjpeg_part(frame_bytes: bytes) -> bytes:
    header = (
        f"--{MJPEG_BOUNDARY}\r\n"
        f"Content-Type: image/jpeg\r\n"
        f"Content-Length: {len(frame_bytes)}\r\n\r\n"
    ).encode("ascii")
    return header + frame_bytes + b"\r\n"


@router.post("/frames/{intersection_id}")
async def ingest_camera_frame(
    intersection_id: str,
    request: Request,
    source_id: str | None = Query(default=None, description="Camera source identifier (or X-Source-Id header)"),
    frame_id: int | None = Query(default=None, description="Non-negative frame counter (or X-Frame-Id header)"),
    x_source_id: str | None = Header(default=None, alias="X-Source-Id"),
    x_frame_id: str | None = Header(default=None, alias="X-Frame-Id"),
) -> dict:
    """Accept an annotated JPEG frame for an intersection and retain only the latest frame in memory."""
    camera_store: CameraFrameStore = request.app.state.camera_store
    if not camera_store.has_intersection(intersection_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"Unknown intersection_id '{intersection_id}'. "
                f"Valid intersections: {camera_store.known_intersections()}"
            ),
        )

    resolved_source_id, resolved_frame_id = _resolve_camera_metadata(
        source_id_query=source_id,
        frame_id_query=frame_id,
        source_id_header=x_source_id,
        frame_id_header=x_frame_id,
    )

    body = await request.body()
    _validate_jpeg_bytes(body, request.headers.get("content-type"))

    stored = await camera_store.put_frame(
        intersection_id=intersection_id,
        source_id=resolved_source_id,
        frame_id=resolved_frame_id,
        frame_bytes=body,
    )

    return {
        "accepted": True,
        "intersection_id": stored.intersection_id,
        "source_id": stored.source_id,
        "frame_id": stored.frame_id,
        "seq": stored.seq,
        "bytes_received": len(stored.frame_bytes),
        "stream_url": f"/api/v1/camera/stream/{stored.intersection_id}",
        "received_at": stored.received_at.isoformat(),
    }


@router.get("/stream/{intersection_id}")
async def stream_camera_mjpeg(
    intersection_id: str,
    request: Request,
    source_id: str | None = Query(default=None, description="Optional camera source filter"),
    max_frames: int | None = Query(default=None, ge=1, description="Optional frame cap for bounded clients/tests"),
) -> StreamingResponse:
    """Stream the latest annotated JPEG frames as multipart/x-mixed-replace MJPEG."""
    camera_store: CameraFrameStore = request.app.state.camera_store
    if not camera_store.has_intersection(intersection_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"Unknown intersection_id '{intersection_id}'. "
                f"Valid intersections: {camera_store.known_intersections()}"
            ),
        )

    if source_id is not None and not source_id.strip():
        raise HTTPException(
            status_code=HTTP_422_STATUS,
            detail="source_id query parameter must not be empty when provided.",
        )
    normalized_source = source_id.strip() if source_id is not None else None

    async def mjpeg_frame_generator() -> AsyncIterator[bytes]:
        last_marker = 0
        sent_count = 0
        camera_store.register_viewer(intersection_id, source_id=normalized_source)
        try:
            while True:
                if await request.is_disconnected():
                    break

                frame, last_marker = await camera_store.wait_for_next_frame(
                    intersection_id=intersection_id,
                    last_marker=last_marker,
                    source_id=normalized_source,
                    timeout_sec=0.5,
                )
                if frame is None:
                    continue

                yield _format_mjpeg_part(frame.frame_bytes)
                sent_count += 1
                if max_frames is not None and sent_count >= max_frames:
                    break
        except (asyncio.CancelledError, GeneratorExit):
            pass
        finally:
            camera_store.unregister_viewer(intersection_id, source_id=normalized_source)

    return StreamingResponse(
        mjpeg_frame_generator(),
        media_type=f"multipart/x-mixed-replace; boundary={MJPEG_BOUNDARY}",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
        },
    )


@router.get("/status", response_model=CameraStatusResponse)
async def get_camera_status(request: Request) -> CameraStatusResponse:
    """Return available intersection cameras, source IDs, latest frame IDs, and viewer counts."""
    camera_store: CameraFrameStore = request.app.state.camera_store
    return await camera_store.get_status()
