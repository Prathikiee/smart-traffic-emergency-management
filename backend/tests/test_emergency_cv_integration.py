"""Tests for CV emergency sighting ingestion, deduplication, lifecycle, and WS alerts."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.main import create_app
from traffic_contracts import (
    ApproachDensity,
    BoundingBox,
    CongestionLevel,
    Direction,
    TrafficDensity,
    VehicleClass,
    VehicleDetection,
)


def _cv_payload_with_sighting(
    *,
    intersection_id: str = "INT-01",
    source_id: str = "cam-int01",
    frame_id: int = 10,
    timestamp: datetime | None = None,
    sightings: list[VehicleDetection],
) -> dict:
    payload = TrafficDensity(
        source_id=source_id,
        intersection_id=intersection_id,
        timestamp=timestamp or datetime.now(timezone.utc),
        frame_id=frame_id,
        fps=2.0,
        approaches=[
            ApproachDensity(
                approach_id=f"{intersection_id}_E",
                direction=Direction.E,
                vehicle_counts={VehicleClass.AMBULANCE: 1, VehicleClass.CAR: 3},
                total_vehicles=4,
                pcu_load=5.0,
                density_score=0.27,
                congestion_level=CongestionLevel.LOW,
                emergency_detected=True,
            )
        ],
        detections=sightings,
        emergency_sightings=sightings,
    )
    return payload.model_dump(mode="json")


def test_valid_cv_emergency_sighting_creates_active_emergency_and_broadcasts_ws() -> None:
    app = create_app()
    ts = datetime.now(timezone.utc)
    sighting = VehicleDetection(
        track_id=7,
        vehicle_class=VehicleClass.AMBULANCE,
        confidence=0.88,
        approach_id="INT-01_E",
        bbox=BoundingBox(x1=0.80, y1=0.45, x2=0.95, y2=0.65),
        is_emergency=True,
    )

    with TestClient(app) as client:
        with client.websocket_connect("/ws/dashboard") as ws:
            snap = ws.receive_json()
            assert snap["event"] == "STATE_SNAPSHOT"

            resp = client.post(
                "/api/v1/telemetry/cv",
                json=_cv_payload_with_sighting(frame_id=15, timestamp=ts, sightings=[sighting]),
            )
            assert resp.status_code == 200
            body = resp.json()
            assert body["emergency_triggered"] is True
            assert body["emergency_alerts_created"] == 1
            assert body["emergency_duplicates_suppressed"] == 0
            assert len(body["active_emergency_ids"]) == 1

            # Drain SYSTEM_STATUS, DENSITY_UPDATE, SIGNAL_UPDATE, EMERGENCY_ALERT
            events = [ws.receive_json() for _ in range(4)]
            assert [e["event"] for e in events] == [
                "SYSTEM_STATUS",
                "DENSITY_UPDATE",
                "SIGNAL_UPDATE",
                "EMERGENCY_ALERT",
            ]
            alert_payload = events[3]["payload"]
            assert alert_payload["track_id"] == 7
            assert alert_payload["intersection_id"] == "INT-01"
            assert alert_payload["approach_id"] == "INT-01_E"
            assert alert_payload["source_id"] == "cam-int01"
            assert alert_payload["confidence"] == 0.88
            assert alert_payload["status"] == "detected"
            assert alert_payload["lifecycle_state"] == "detected"
            assert "EDGE_02_01" in alert_payload["target_edge_ids"]

        # Verify persisted in /api/v1/emergency/active and /api/v1/state
        active = client.get("/api/v1/emergency/active").json()
        assert len(active["vehicles"]) == 1
        stored = active["vehicles"][0]
        assert stored["alert_id"] == alert_payload["alert_id"]
        assert stored["track_id"] == 7
        assert stored["intersection_id"] == "INT-01"
        assert stored["approach_id"] == "INT-01_E"
        assert stored["source_id"] == "cam-int01"
        assert stored["confidence"] == 0.88

        detail = client.get(f"/api/v1/emergency/{stored['alert_id']}").json()
        assert detail["v2v_target_context"]["intersection_id"] == "INT-01"
        assert "INT-02" in detail["v2v_target_context"]["target_intersection_ids"]


def test_duplicate_sightings_for_same_track_are_suppressed() -> None:
    app = create_app()
    sighting_frame1 = VehicleDetection(
        track_id=12,
        vehicle_class=VehicleClass.AMBULANCE,
        confidence=0.79,
        approach_id="INT-01_E",
        is_emergency=True,
    )
    sighting_frame2 = VehicleDetection(
        track_id=12,
        vehicle_class=VehicleClass.AMBULANCE,
        confidence=0.92,
        approach_id="INT-01_E",
        is_emergency=True,
    )

    with TestClient(app) as client:
        with client.websocket_connect("/ws/dashboard") as ws:
            ws.receive_json()  # STATE_SNAPSHOT

            r1 = client.post(
                "/api/v1/telemetry/cv",
                json=_cv_payload_with_sighting(frame_id=1, sightings=[sighting_frame1]),
            )
            assert r1.status_code == 200
            assert r1.json()["emergency_alerts_created"] == 1
            assert r1.json()["emergency_duplicates_suppressed"] == 0

            # SYSTEM_STATUS, DENSITY_UPDATE, SIGNAL_UPDATE, EMERGENCY_ALERT
            first_batch = [ws.receive_json() for _ in range(4)]
            assert first_batch[3]["event"] == "EMERGENCY_ALERT"

            # Repeat sighting of track_id=12 must NOT create another alert or re-spam EMERGENCY_ALERT
            r2 = client.post(
                "/api/v1/telemetry/cv",
                json=_cv_payload_with_sighting(frame_id=2, sightings=[sighting_frame2]),
            )
            assert r2.status_code == 200
            assert r2.json()["emergency_alerts_created"] == 0
            assert r2.json()["emergency_duplicates_suppressed"] == 1
            assert len(r2.json()["active_emergency_ids"]) == 1

            second_batch = [ws.receive_json() for _ in range(2)]
            assert [e["event"] for e in second_batch] == ["DENSITY_UPDATE", "SIGNAL_UPDATE"]

        active = client.get("/api/v1/emergency/active").json()
        assert len(active["vehicles"]) == 1
        assert active["vehicles"][0]["confidence"] == 0.92
        assert active["vehicles"][0]["frame_id"] == 2


def test_invalid_and_stale_sightings_cannot_activate_emergency() -> None:
    app = create_app()
    stale_ts = datetime.now(timezone.utc) - timedelta(seconds=120)
    future_ts = datetime.now(timezone.utc) + timedelta(seconds=180)

    low_conf = VehicleDetection(
        track_id=3,
        vehicle_class=VehicleClass.AMBULANCE,
        confidence=0.35,
        approach_id="INT-01_E",
        is_emergency=True,
    )
    not_marked = VehicleDetection(
        track_id=4,
        vehicle_class=VehicleClass.CAR,
        confidence=0.95,
        approach_id="INT-01_E",
        is_emergency=False,
    )
    valid_det = VehicleDetection(
        track_id=5,
        vehicle_class=VehicleClass.AMBULANCE,
        confidence=0.90,
        approach_id="INT-01_E",
        is_emergency=True,
    )

    with TestClient(app) as client:
        # 1. Low confidence & non-emergency via /telemetry/cv -> density accepted, emergency NOT triggered
        r_low = client.post(
            "/api/v1/telemetry/cv",
            json=_cv_payload_with_sighting(sightings=[low_conf, not_marked]),
        )
        assert r_low.status_code == 200
        assert r_low.json()["accepted"] is True
        assert r_low.json()["emergency_triggered"] is False
        assert r_low.json()["emergency_alerts_created"] == 0
        assert len(r_low.json()["emergency_sightings_ignored"]) == 2
        assert client.get("/api/v1/emergency/active").json()["vehicles"] == []

        # 2. Stale timestamp via /telemetry/cv -> density accepted, emergency NOT triggered
        r_stale = client.post(
            "/api/v1/telemetry/cv",
            json=_cv_payload_with_sighting(timestamp=stale_ts, sightings=[valid_det]),
        )
        assert r_stale.status_code == 200
        assert r_stale.json()["emergency_triggered"] is False
        assert r_stale.json()["emergency_sightings_ignored"][0]["reason"] == "stale_sighting"
        assert client.get("/api/v1/emergency/active").json()["vehicles"] == []

        # 3. Direct /api/v1/emergency/sightings rejects stale/future/invalid payloads with 422/404
        r_direct_stale = client.post(
            "/api/v1/emergency/sightings",
            json={
                "source_id": "cam-int01",
                "intersection_id": "INT-01",
                "frame_id": 20,
                "timestamp": stale_ts.isoformat(),
                "sightings": [valid_det.model_dump(mode="json")],
            },
        )
        assert r_direct_stale.status_code == 422

        r_direct_future = client.post(
            "/api/v1/emergency/sightings",
            json={
                "source_id": "cam-int01",
                "intersection_id": "INT-01",
                "frame_id": 21,
                "timestamp": future_ts.isoformat(),
                "sightings": [valid_det.model_dump(mode="json")],
            },
        )
        assert r_direct_future.status_code == 422

        r_direct_404 = client.post(
            "/api/v1/emergency/sightings",
            json={
                "source_id": "cam-int99",
                "intersection_id": "INT-99",
                "frame_id": 22,
                "sightings": [valid_det.model_dump(mode="json")],
            },
        )
        assert r_direct_404.status_code == 404


def test_emergency_lifecycle_detected_active_resolved_and_ws_broadcast() -> None:
    app = create_app()
    det = VehicleDetection(
        track_id=88,
        vehicle_class=VehicleClass.FIRE_TRUCK,
        confidence=0.91,
        approach_id="INT-02_S",
        is_emergency=True,
    )

    with TestClient(app) as client:
        with client.websocket_connect("/ws/dashboard") as ws:
            ws.receive_json()  # STATE_SNAPSHOT

            # 1. Detected via /api/v1/emergency/sightings
            r_detect = client.post(
                "/api/v1/emergency/sightings",
                json={
                    "source_id": "cam-int02",
                    "intersection_id": "INT-02",
                    "frame_id": 50,
                    "sightings": [det.model_dump(mode="json")],
                },
            )
            assert r_detect.status_code == 200
            alert = r_detect.json()["created_alerts"][0]
            alert_id = alert["alert_id"]
            assert alert["status"] == "detected"
            assert alert["lifecycle_state"] == "detected"

            ws_detect = ws.receive_json()
            assert ws_detect["event"] == "EMERGENCY_ALERT"
            assert ws_detect["payload"]["lifecycle_state"] == "detected"

            # 2. Transition detected -> active
            r_active = client.post(
                f"/api/v1/emergency/{alert_id}/activate",
                json={"reason": "corridor_confirmed"},
            )
            assert r_active.status_code == 200
            assert r_active.json()["status"] == "en_route"
            assert r_active.json()["lifecycle_state"] == "active"

            ws_active = ws.receive_json()
            assert ws_active["event"] == "EMERGENCY_ALERT"
            assert ws_active["payload"]["lifecycle_state"] == "active"

            ws_active_sig = ws.receive_json()
            assert ws_active_sig["event"] == "SIGNAL_UPDATE"
            assert ws_active_sig["payload"]["signal"]["intersection_id"] == "INT-02"
            assert ws_active_sig["payload"]["signal"]["control_mode"] == "preempted"
            assert ws_active_sig["payload"]["signal"]["target_approach_id"] == "INT-02_S"

            ws_active_route = ws.receive_json()
            assert ws_active_route["event"] == "ROUTE_UPDATE"
            assert ws_active_route["payload"]["node_sequence"][0] == "INT-02"

            ws_active_v2v = ws.receive_json()
            assert ws_active_v2v["event"] == "V2V_NOTIFICATION"
            active_alerts = ws_active_v2v["payload"]["alerts"]
            assert len(active_alerts) >= 1
            assert all(m["simulated"] is True and m["status"] == "active" for m in active_alerts)
            assert any("INT-02" in m["target_intersection_ids"] for m in active_alerts)

            # 3. Transition active -> resolved
            r_resolve = client.post(
                f"/api/v1/emergency/{alert_id}/resolve",
                json={"reason": "passed_intersection"},
            )
            assert r_resolve.status_code == 200
            assert r_resolve.json()["status"] == "resolved"
            assert r_resolve.json()["alert"]["status"] == "cleared"
            assert r_resolve.json()["alert"]["lifecycle_state"] == "resolved"
            assert r_resolve.json()["released_intersections"] == ["INT-02"]
            assert len(r_resolve.json()["cancelled_v2v_messages"]) == 1

            ws_resolve = ws.receive_json()
            assert ws_resolve["event"] == "EMERGENCY_ALERT"
            assert ws_resolve["payload"]["status"] == "cleared"
            assert ws_resolve["payload"]["lifecycle_state"] == "resolved"

            ws_resolve_sig = ws.receive_json()
            assert ws_resolve_sig["event"] == "SIGNAL_UPDATE"
            assert ws_resolve_sig["payload"]["signal"]["intersection_id"] == "INT-02"
            assert ws_resolve_sig["payload"]["signal"]["control_mode"] == "adaptive"

            ws_resolve_v2v = ws.receive_json()
            assert ws_resolve_v2v["event"] == "V2V_NOTIFICATION"
            cancel_msg = ws_resolve_v2v["payload"]["alerts"][0]
            assert cancel_msg["message_type"] == "cancellation"
            assert cancel_msg["action"] == "corridor_cleared"
            assert cancel_msg["status"] == "cancelled"
            assert cancel_msg["simulated"] is True

        assert client.get("/api/v1/emergency/active").json()["vehicles"] == []
        history = client.get("/api/v1/emergency/history").json()
        assert len(history) == 1
        assert history[0]["alert_id"] == alert_id
        assert history[0]["lifecycle_state"] == "resolved"

        # Same track_id seen again after resolution should create a fresh emergency event
        r_after = client.post(
            "/api/v1/emergency/sightings",
            json={
                "source_id": "cam-int02",
                "intersection_id": "INT-02",
                "frame_id": 99,
                "sightings": [det.model_dump(mode="json")],
            },
        )
        assert r_after.status_code == 200
        assert r_after.json()["created_alerts"][0]["alert_id"] != alert_id
