"""Tests for annotated JPEG frame ingestion, MJPEG streaming, and camera status."""

from __future__ import annotations

import asyncio
from io import BytesIO

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from app.api import routes_camera
from app.main import create_app


def _make_jpeg(color: tuple[int, int, int] = (20, 120, 220), size: tuple[int, int] = (64, 48)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", size, color=color).save(buf, format="JPEG")
    return buf.getvalue()


def test_camera_status_initial_state() -> None:
    app = create_app()
    with TestClient(app) as client:
        resp = client.get("/api/v1/camera/status")
        assert resp.status_code == 200
        body = resp.json()
        assert body["total_intersections"] == 6
        assert body["active_cameras"] == 0
        assert len(body["cameras"]) == 6
        assert all(not cam["has_frame"] for cam in body["cameras"])


def test_valid_jpeg_ingestion_via_query_and_headers() -> None:
    app = create_app()
    jpeg1 = _make_jpeg((10, 200, 50))
    jpeg2 = _make_jpeg((220, 40, 40))

    with TestClient(app) as client:
        resp1 = client.post(
            "/api/v1/camera/frames/INT-01",
            params={"source_id": "cam-int01", "frame_id": 1},
            headers={"Content-Type": "image/jpeg"},
            content=jpeg1,
        )
        assert resp1.status_code == 200
        b1 = resp1.json()
        assert b1["accepted"] is True
        assert b1["intersection_id"] == "INT-01"
        assert b1["source_id"] == "cam-int01"
        assert b1["frame_id"] == 1
        assert b1["bytes_received"] == len(jpeg1)
        assert b1["stream_url"] == "/api/v1/camera/stream/INT-01"

        # Header-based metadata also works seamlessly
        resp2 = client.post(
            "/api/v1/camera/frames/INT-02",
            headers={
                "Content-Type": "image/jpeg",
                "X-Source-Id": "cam-int02",
                "X-Frame-Id": "7",
            },
            content=jpeg2,
        )
        assert resp2.status_code == 200
        b2 = resp2.json()
        assert b2["source_id"] == "cam-int02"
        assert b2["frame_id"] == 7

        status_resp = client.get("/api/v1/camera/status").json()
        assert status_resp["active_cameras"] == 2
        by_id = {c["intersection_id"]: c for c in status_resp["cameras"]}
        assert by_id["INT-01"]["has_frame"] is True
        assert by_id["INT-01"]["latest_source_id"] == "cam-int01"
        assert by_id["INT-01"]["latest_frame_id"] == 1
        assert by_id["INT-02"]["has_frame"] is True
        assert by_id["INT-02"]["latest_frame_id"] == 7
        assert by_id["INT-03"]["has_frame"] is False


def test_camera_frame_rejection_for_invalid_inputs_and_unknown_intersection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = create_app()
    valid_jpeg = _make_jpeg()

    with TestClient(app) as client:
        # Unknown intersection -> 404
        r404 = client.post(
            "/api/v1/camera/frames/INT-99",
            params={"source_id": "cam-99", "frame_id": 1},
            headers={"Content-Type": "image/jpeg"},
            content=valid_jpeg,
        )
        assert r404.status_code == 404

        r_stream_404 = client.get("/api/v1/camera/stream/INT-99")
        assert r_stream_404.status_code == 404

        # Missing metadata -> 422
        r_no_src = client.post(
            "/api/v1/camera/frames/INT-01",
            params={"frame_id": 1},
            headers={"Content-Type": "image/jpeg"},
            content=valid_jpeg,
        )
        assert r_no_src.status_code == 422

        r_no_fid = client.post(
            "/api/v1/camera/frames/INT-01",
            params={"source_id": "cam-int01"},
            headers={"Content-Type": "image/jpeg"},
            content=valid_jpeg,
        )
        assert r_no_fid.status_code == 422

        r_bad_fid = client.post(
            "/api/v1/camera/frames/INT-01",
            headers={
                "Content-Type": "image/jpeg",
                "X-Source-Id": "cam-int01",
                "X-Frame-Id": "not-an-int",
            },
            content=valid_jpeg,
        )
        assert r_bad_fid.status_code == 422

        r_neg_fid = client.post(
            "/api/v1/camera/frames/INT-01",
            params={"source_id": "cam-int01", "frame_id": -3},
            headers={"Content-Type": "image/jpeg"},
            content=valid_jpeg,
        )
        assert r_neg_fid.status_code == 422

        # Empty body -> 400
        r_empty = client.post(
            "/api/v1/camera/frames/INT-01",
            params={"source_id": "cam-int01", "frame_id": 1},
            headers={"Content-Type": "image/jpeg"},
            content=b"",
        )
        assert r_empty.status_code == 400

        # Unsupported Content-Type -> 415
        r_type = client.post(
            "/api/v1/camera/frames/INT-01",
            params={"source_id": "cam-int01", "frame_id": 1},
            headers={"Content-Type": "application/json"},
            content=b"{}",
        )
        assert r_type.status_code == 415

        # Invalid JPEG bytes (PNG header & truncated JPEG) -> 422
        r_png = client.post(
            "/api/v1/camera/frames/INT-01",
            params={"source_id": "cam-int01", "frame_id": 1},
            headers={"Content-Type": "image/jpeg"},
            content=b"\x89PNG\r\n\x1a\nfake-png-payload",
        )
        assert r_png.status_code == 422

        r_trunc = client.post(
            "/api/v1/camera/frames/INT-01",
            params={"source_id": "cam-int01", "frame_id": 1},
            headers={"Content-Type": "image/jpeg"},
            content=b"\xff\xd8\xff\xe0truncated-no-eoi",
        )
        assert r_trunc.status_code == 422

        # Oversized frame -> 413
        monkeypatch.setattr(routes_camera, "MAX_FRAME_BYTES", 64)
        r_big = client.post(
            "/api/v1/camera/frames/INT-01",
            params={"source_id": "cam-int01", "frame_id": 1},
            headers={"Content-Type": "image/jpeg"},
            content=valid_jpeg,
        )
        assert r_big.status_code == 413


def test_latest_frame_replacement_and_mjpeg_content_type() -> None:
    app = create_app()
    jpeg_old = _make_jpeg((0, 0, 255), size=(32, 32))
    jpeg_latest = _make_jpeg((0, 255, 0), size=(48, 36))

    with TestClient(app) as client:
        client.post(
            "/api/v1/camera/frames/INT-01",
            params={"source_id": "cam-int01", "frame_id": 1},
            headers={"Content-Type": "image/jpeg"},
            content=jpeg_old,
        )
        client.post(
            "/api/v1/camera/frames/INT-01",
            params={"source_id": "cam-int01", "frame_id": 2},
            headers={"Content-Type": "image/jpeg"},
            content=jpeg_latest,
        )

        # Status reflects only the latest frame in memory
        status_data = client.get("/api/v1/camera/status").json()
        int01 = next(c for c in status_data["cameras"] if c["intersection_id"] == "INT-01")
        assert int01["latest_frame_id"] == 2
        assert int01["frame_bytes_len"] == len(jpeg_latest)
        assert len(int01["sources"]) == 1

        # MJPEG stream returns multipart/x-mixed-replace and serves latest frame
        stream_resp = client.get("/api/v1/camera/stream/INT-01?max_frames=1")
        assert stream_resp.status_code == 200
        assert stream_resp.headers["content-type"].startswith(
            "multipart/x-mixed-replace; boundary=frame"
        )
        raw = stream_resp.content
        assert b"--frame\r\nContent-Type: image/jpeg\r\n" in raw
        assert f"Content-Length: {len(jpeg_latest)}\r\n\r\n".encode("ascii") + jpeg_latest in raw
        assert jpeg_old not in raw


def test_multiple_concurrent_stream_viewers_and_clean_disconnect() -> None:
    app = create_app()
    jpeg_a = _make_jpeg((255, 0, 0))
    jpeg_b = _make_jpeg((255, 255, 0))

    async def scenario() -> None:
        store = app.state.camera_store
        await store.put_frame("INT-01", "cam-int01", 10, jpeg_a)

        # Two independent viewers register and wait on separate markers without interfering
        store.register_viewer("INT-01", source_id="cam-int01")
        store.register_viewer("INT-01", source_id="cam-int01")

        status_mid = await store.get_status()
        cam01 = next(c for c in status_mid.cameras if c.intersection_id == "INT-01")
        assert cam01.active_viewers == 2

        f1, m1 = await store.wait_for_next_frame("INT-01", last_marker=0, source_id="cam-int01")
        f2, m2 = await store.wait_for_next_frame("INT-01", last_marker=0, source_id="cam-int01")
        assert f1 is not None and f2 is not None
        assert f1.frame_bytes == jpeg_a
        assert f2.frame_bytes == jpeg_a
        assert m1 == m2 == 1

        # Disconnect viewer 1 cleanly; viewer 2 continues receiving new frames
        store.unregister_viewer("INT-01", source_id="cam-int01")
        status_after_drop = await store.get_status()
        cam01_after = next(c for c in status_after_drop.cameras if c.intersection_id == "INT-01")
        assert cam01_after.active_viewers == 1

        # Start viewer 2 waiting in background, then push jpeg_b to wake it immediately
        waiter = asyncio.create_task(
            store.wait_for_next_frame("INT-01", last_marker=m2, source_id="cam-int01", timeout_sec=2.0)
        )
        await asyncio.sleep(0.05)
        await store.put_frame("INT-01", "cam-int01", 11, jpeg_b)
        next_frame, m3 = await waiter
        assert next_frame is not None
        assert next_frame.frame_id == 11
        assert next_frame.frame_bytes == jpeg_b
        assert m3 == 2

        store.unregister_viewer("INT-01", source_id="cam-int01")
        final_status = await store.get_status()
        cam01_final = next(c for c in final_status.cameras if c.intersection_id == "INT-01")
        assert cam01_final.active_viewers == 0

    asyncio.run(scenario())


def test_http_stream_multi_viewer_live_sequence() -> None:
    """Verify two concurrent HTTP MJPEG stream clients over ASGI receive live updated frames."""
    import httpx

    app = create_app()
    jpeg1 = _make_jpeg((30, 144, 255))
    jpeg2 = _make_jpeg((50, 205, 50))

    async def run_http_streams() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # Seed initial frame
            r1 = await client.post(
                "/api/v1/camera/frames/INT-01",
                params={"source_id": "cam-int01", "frame_id": 1},
                headers={"Content-Type": "image/jpeg"},
                content=jpeg1,
            )
            assert r1.status_code == 200

            async def consume_two_frames() -> bytes:
                collected = bytearray()
                async with client.stream(
                    "GET", "/api/v1/camera/stream/INT-01?max_frames=2"
                ) as resp:
                    assert resp.status_code == 200
                    assert resp.headers["content-type"].startswith(
                        "multipart/x-mixed-replace; boundary=frame"
                    )
                    async for chunk in resp.aiter_bytes():
                        collected.extend(chunk)
                return bytes(collected)

            task1 = asyncio.create_task(consume_two_frames())
            task2 = asyncio.create_task(consume_two_frames())
            await asyncio.sleep(0.05)

            r2 = await client.post(
                "/api/v1/camera/frames/INT-01",
                params={"source_id": "cam-int01", "frame_id": 2},
                headers={"Content-Type": "image/jpeg"},
                content=jpeg2,
            )
            assert r2.status_code == 200

            body1, body2 = await asyncio.gather(task1, task2)
            assert jpeg1 in body1 and jpeg2 in body1
            assert jpeg1 in body2 and jpeg2 in body2

            # After both bounded streams close, active_viewers returns to 0
            status_resp = await client.get("/api/v1/camera/status")
            cam01 = next(
                c for c in status_resp.json()["cameras"] if c["intersection_id"] == "INT-01"
            )
            assert cam01["active_viewers"] == 0

    asyncio.run(run_http_streams())
