"""Comprehensive tests for POST /api/v1/telemetry/cv ingestion, validation, state, and WS."""

import asyncio
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.main import create_app
from traffic_contracts import (
    ApproachDensity,
    BoundingBox,
    CongestionLevel,
    CorridorIntersectionETA,
    Direction,
    EmergencyAlert,
    EmergencyDispatchPayload,
    EmergencyRoute,
    EmergencyStatus,
    GeoPoint,
    SignalControlMode,
    TrafficDensity,
    VehicleClass,
    VehicleDetection,
)


def _sample_cv_payload(
    *,
    source_id: str = "cam-int01",
    intersection_id: str = "INT-01",
    frame_id: int = 10,
    approaches: list[ApproachDensity] | None = None,
    detections: list[VehicleDetection] | None = None,
    emergency_sightings: list[VehicleDetection] | None = None,
) -> dict:
    if approaches is None:
        approaches = [
            ApproachDensity(
                approach_id="INT-01_E",
                direction=Direction.E,
                vehicle_counts={VehicleClass.CAR: 9, VehicleClass.BUS: 1},
                total_vehicles=10,
                pcu_load=11.5,
                density_score=0.67,
                queue_length_m=48.0,
                avg_speed_mps=6.5,
                congestion_level=CongestionLevel.HIGH,
                emergency_detected=False,
            ),
            ApproachDensity(
                approach_id="INT-01_S",
                direction=Direction.S,
                vehicle_counts={VehicleClass.CAR: 2},
                total_vehicles=2,
                pcu_load=2.0,
                density_score=0.13,
                queue_length_m=10.0,
                avg_speed_mps=11.8,
                congestion_level=CongestionLevel.LOW,
                emergency_detected=False,
            ),
        ]
    payload = TrafficDensity(
        source_id=source_id,
        intersection_id=intersection_id,
        timestamp=datetime.now(timezone.utc),
        frame_id=frame_id,
        fps=2.0,
        approaches=approaches,
        detections=detections or [],
        emergency_sightings=emergency_sightings or [],
    )
    return payload.model_dump(mode="json")


def test_cv_ingestion_persists_in_state_and_preserves_unrelated_data() -> None:
    app = create_app()
    detections = [
        VehicleDetection(
            track_id=101,
            vehicle_class=VehicleClass.CAR,
            confidence=0.93,
            approach_id="INT-01_E",
            bbox=BoundingBox(x1=0.80, y1=0.45, x2=0.92, y2=0.62),
        ),
        VehicleDetection(
            track_id=102,
            vehicle_class=VehicleClass.MOTORCYCLE,
            confidence=0.88,
            approach_id="unassigned",
            bbox=BoundingBox(x1=0.10, y1=0.10, x2=0.20, y2=0.22),
        ),
    ]
    with TestClient(app) as client:
        # Advance simulation step to verify unrelated simulation state is preserved
        client.post("/api/v1/simulation/control", json={"action": "start"})
        client.post("/api/v1/simulation/control", json={"action": "step"})

        post_resp = client.post(
            "/api/v1/telemetry/cv",
            json=_sample_cv_payload(detections=detections, frame_id=42),
        )
        assert post_resp.status_code == 200
        body = post_resp.json()
        assert body["accepted"] is True
        assert body["intersection_id"] == "INT-01"
        assert body["telemetry_source"] == "cv_live"
        assert body["mode"] == "hybrid"
        assert body["total_vehicles"] == 12
        assert body["avg_density"] == 0.4

        state = client.get("/api/v1/state").json()
        assert state["sim_running"] is True
        assert state["sim_step"] == 1
        assert state["mode"] == "hybrid"

        int01 = state["intersections"]["INT-01"]
        assert int01["telemetry_source"] == "cv_live"
        assert int01["last_source_id"] == "cam-int01"
        assert int01["last_frame_id"] == 42
        assert int01["total_detected_vehicles"] == 12
        assert int01["avg_density"] == 0.4
        assert int01["approaches"]["E"]["total_vehicles"] == 10
        assert int01["approaches"]["S"]["total_vehicles"] == 2
        assert len(int01["latest_detections"]) == 2

        # Incoming edges for INT-01_E (EDGE_02_01) and INT-01_S (EDGE_04_01) updated
        assert state["edge_weights"]["EDGE_02_01"]["density_score"] == 0.67
        assert state["edge_weights"]["EDGE_04_01"]["density_score"] == 0.13

        # Unrelated intersections remain untouched
        int03 = state["intersections"]["INT-03"]
        assert int03["telemetry_source"] == "none"
        assert int03["approaches"] == {}
        assert int03["total_detected_vehicles"] == 0


def test_partial_approach_updates_merge_for_signal_recommendation() -> None:
    app = create_app()
    with TestClient(app) as client:
        # First camera updates INT-02_S heavily
        resp1 = client.post(
            "/api/v1/telemetry/cv",
            json=_sample_cv_payload(
                source_id="cam-int02-s",
                intersection_id="INT-02",
                approaches=[
                    ApproachDensity(
                        approach_id="INT-02_S",
                        direction=Direction.S,
                        vehicle_counts={VehicleClass.TRUCK: 6},
                        total_vehicles=6,
                        pcu_load=15.0,
                        density_score=0.75,
                        congestion_level=CongestionLevel.HIGH,
                    )
                ],
            ),
        )
        assert resp1.status_code == 200

        # Second camera updates only INT-02_E lightly; INT-02_S must remain persisted
        resp2 = client.post(
            "/api/v1/telemetry/cv",
            json=_sample_cv_payload(
                source_id="cam-int02-e",
                intersection_id="INT-02",
                approaches=[
                    ApproachDensity(
                        approach_id="INT-02_E",
                        direction=Direction.E,
                        vehicle_counts={VehicleClass.CAR: 2},
                        total_vehicles=2,
                        pcu_load=2.0,
                        density_score=0.10,
                        congestion_level=CongestionLevel.LOW,
                    )
                ],
            ),
        )
        assert resp2.status_code == 200
        rec = resp2.json()["recommendation"]
        assert rec["ns_demand_pcu"] == 15.0
        assert rec["ew_demand_pcu"] == 2.0
        assert rec["recommended_ns_green_sec"] > rec["recommended_ew_green_sec"]

        int02 = client.get("/api/v1/intersections/INT-02").json()
        assert "S" in int02["approaches"]
        assert "E" in int02["approaches"]
        assert int02["total_detected_vehicles"] == 8


def test_empty_approaches_payload_is_accepted_gracefully() -> None:
    app = create_app()
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/telemetry/cv",
            json=_sample_cv_payload(approaches=[], detections=[]),
        )
        assert resp.status_code == 200
        assert resp.json()["accepted"] is True
        assert resp.json()["total_vehicles"] == 0


def test_cv_ingestion_validation_errors() -> None:
    app = create_app()
    with TestClient(app) as client:
        # Unknown intersection -> 404
        r404 = client.post(
            "/api/v1/telemetry/cv",
            json=_sample_cv_payload(intersection_id="INT-99", approaches=[]),
        )
        assert r404.status_code == 404

        # Blank source_id -> 422
        r_blank = client.post(
            "/api/v1/telemetry/cv",
            json=_sample_cv_payload(source_id="   ", approaches=[]),
        )
        assert r_blank.status_code == 422

        # Approach belonging to INT-02 sent under INT-01 -> 422
        r_wrong_app = client.post(
            "/api/v1/telemetry/cv",
            json=_sample_cv_payload(
                intersection_id="INT-01",
                approaches=[
                    ApproachDensity(
                        approach_id="INT-02_E",
                        direction=Direction.E,
                        total_vehicles=3,
                        pcu_load=3.0,
                        density_score=0.2,
                        congestion_level=CongestionLevel.LOW,
                    )
                ],
            ),
        )
        assert r_wrong_app.status_code == 422

        # Direction mismatch -> 422
        r_dir = client.post(
            "/api/v1/telemetry/cv",
            json=_sample_cv_payload(
                intersection_id="INT-01",
                approaches=[
                    ApproachDensity(
                        approach_id="INT-01_E",
                        direction=Direction.N,
                        total_vehicles=3,
                        pcu_load=3.0,
                        density_score=0.2,
                        congestion_level=CongestionLevel.LOW,
                    )
                ],
            ),
        )
        assert r_dir.status_code == 422

        # Duplicate approach -> 422
        dup = ApproachDensity(
            approach_id="INT-01_E",
            direction=Direction.E,
            total_vehicles=2,
            pcu_load=2.0,
            density_score=0.1,
            congestion_level=CongestionLevel.LOW,
        )
        r_dup = client.post(
            "/api/v1/telemetry/cv",
            json=_sample_cv_payload(intersection_id="INT-01", approaches=[dup, dup]),
        )
        assert r_dup.status_code == 422

        # Contradictory vehicle_counts sum > total_vehicles -> 422
        r_counts = client.post(
            "/api/v1/telemetry/cv",
            json=_sample_cv_payload(
                intersection_id="INT-01",
                approaches=[
                    ApproachDensity(
                        approach_id="INT-01_E",
                        direction=Direction.E,
                        vehicle_counts={VehicleClass.CAR: 5},
                        total_vehicles=2,
                        pcu_load=5.0,
                        density_score=0.3,
                        congestion_level=CongestionLevel.MODERATE,
                    )
                ],
            ),
        )
        assert r_counts.status_code == 422

        # Inverted bounding box -> 422
        r_bbox = client.post(
            "/api/v1/telemetry/cv",
            json=_sample_cv_payload(
                approaches=[],
                detections=[
                    VehicleDetection(
                        vehicle_class=VehicleClass.CAR,
                        confidence=0.9,
                        approach_id="INT-01_E",
                        bbox=BoundingBox(x1=0.8, y1=0.2, x2=0.3, y2=0.6),
                    )
                ],
            ),
        )
        assert r_bbox.status_code == 422

        # Invalid X-Telemetry-Source header -> 422
        r_hdr = client.post(
            "/api/v1/telemetry/cv",
            headers={"X-Telemetry-Source": "bogus"},
            json=_sample_cv_payload(approaches=[]),
        )
        assert r_hdr.status_code == 422


def test_cv_ingestion_broadcasts_density_and_signal_over_websocket() -> None:
    app = create_app()
    with TestClient(app) as client:
        with client.websocket_connect("/ws/dashboard") as ws:
            snap = ws.receive_json()
            assert snap["event"] == "STATE_SNAPSHOT"
            assert snap["seq"] == 1

            resp = client.post(
                "/api/v1/telemetry/cv",
                json=_sample_cv_payload(
                    emergency_sightings=[
                        VehicleDetection(
                            track_id=55,
                            vehicle_class=VehicleClass.AMBULANCE,
                            confidence=0.95,
                            approach_id="INT-01_E",
                            is_emergency=True,
                        )
                    ]
                ),
            )
            assert resp.status_code == 200
            assert resp.json()["emergency_triggered"] is True

            ev1 = ws.receive_json()
            ev2 = ws.receive_json()
            ev3 = ws.receive_json()
            ev_emergency = ws.receive_json()
            events = [ev1, ev2, ev3, ev_emergency]
            assert [e["event"] for e in events] == [
                "SYSTEM_STATUS",
                "DENSITY_UPDATE",
                "SIGNAL_UPDATE",
                "EMERGENCY_ALERT",
            ]
            assert [e["seq"] for e in events] == [2, 3, 4, 5]
            assert events[1]["payload"]["intersection_id"] == "INT-01"
            assert events[1]["payload"]["telemetry_source"] == "cv_live"
            assert events[1]["payload"]["total_detected_vehicles"] == 12
            assert events[1]["payload"]["mode"] == "hybrid"
            assert events[1]["payload"]["edge_weights"]["EDGE_02_01"]["density_score"] == 0.67
            assert ev_emergency["payload"]["track_id"] == 55
            assert ev_emergency["payload"]["intersection_id"] == "INT-01"
            assert ev_emergency["payload"]["status"] == "detected"

            # Second CV intersection connecting later still emits SYSTEM_STATUS, DENSITY_UPDATE, SIGNAL_UPDATE
            resp2 = client.post(
                "/api/v1/telemetry/cv",
                json=_sample_cv_payload(
                    source_id="cam-int03",
                    intersection_id="INT-03",
                    approaches=[
                        ApproachDensity(
                            approach_id="INT-03_W",
                            direction=Direction.W,
                            total_vehicles=5,
                            pcu_load=5.0,
                            density_score=0.33,
                            congestion_level=CongestionLevel.MODERATE,
                        )
                    ],
                ),
            )
            assert resp2.status_code == 200
            ev4 = ws.receive_json()
            ev5 = ws.receive_json()
            ev6 = ws.receive_json()
            assert [ev4["event"], ev5["event"], ev6["event"]] == [
                "SYSTEM_STATUS",
                "DENSITY_UPDATE",
                "SIGNAL_UPDATE",
            ]


def test_distinguishes_real_cv_from_mock_and_preserves_mock_fallback() -> None:
    app = create_app()
    with TestClient(app) as client:
        # 1. Mock telemetry keeps mode="mock"
        mock_resp = client.post(
            "/api/v1/telemetry/cv",
            json=_sample_cv_payload(
                source_id="mock-int03",
                intersection_id="INT-03",
                approaches=[
                    ApproachDensity(
                        approach_id="INT-03_W",
                        direction=Direction.W,
                        total_vehicles=4,
                        pcu_load=4.0,
                        density_score=0.25,
                        congestion_level=CongestionLevel.LOW,
                    )
                ],
            ),
        )
        assert mock_resp.status_code == 200
        assert mock_resp.json()["telemetry_source"] == "mock"
        assert mock_resp.json()["mode"] == "mock"
        assert client.get("/api/health").json()["mode"] == "mock"

        # 2. Real CV telemetry promotes mode to "hybrid" without wiping mock INT-03
        cv_resp = client.post(
            "/api/v1/telemetry/cv",
            json=_sample_cv_payload(source_id="cam-int01", intersection_id="INT-01"),
        )
        assert cv_resp.status_code == 200
        assert cv_resp.json()["telemetry_source"] == "cv_live"
        assert cv_resp.json()["mode"] == "hybrid"

        # 3. HTTP mock POST and background fallback must NOT overwrite live CV INT-01
        http_mock_resp = client.post(
            "/api/v1/telemetry/cv",
            json=_sample_cv_payload(
                source_id="mock-int01",
                intersection_id="INT-01",
                approaches=[
                    ApproachDensity(
                        approach_id="INT-01_E",
                        direction=Direction.E,
                        total_vehicles=0,
                        pcu_load=0.0,
                        density_score=0.0,
                        congestion_level=CongestionLevel.LOW,
                    )
                ],
            ),
        )
        assert http_mock_resp.status_code == 200
        assert http_mock_resp.json()["accepted"] is False
        assert http_mock_resp.json()["skipped"] is True
        assert http_mock_resp.json()["reason"] == "live_cv_active"

        fallback_payload = TrafficDensity(
            source_id="mock-fallback",
            intersection_id="INT-01",
            approaches=[
                ApproachDensity(
                    approach_id="INT-01_E",
                    direction=Direction.E,
                    total_vehicles=0,
                    pcu_load=0.0,
                    density_score=0.0,
                    congestion_level=CongestionLevel.LOW,
                )
            ],
        )
        asyncio.run(
            app.state.store.apply_cv_telemetry(
                fallback_payload,
                signal_engine=app.state.signal_engine,
                source_kind="mock",
                skip_if_live_cv=True,
            )
        )
        int01 = client.get("/api/v1/intersections/INT-01").json()
        assert int01["telemetry_source"] == "cv_live"
        assert int01["total_detected_vehicles"] == 12

        # 4. Switching explicitly back to mock mode continues working
        mode_resp = client.post("/api/v1/simulation/mode", json={"mode": "mock"})
        assert mode_resp.status_code == 200
        assert mode_resp.json()["mode"] == "mock"


def test_cv_ingestion_does_not_override_active_emergency_preemption() -> None:
    app = create_app()
    dispatch = EmergencyDispatchPayload(
        alert=EmergencyAlert(
            alert_id="EMG-55",
            vehicle_id="AMB-55",
            status=EmergencyStatus.EN_ROUTE,
            position=GeoPoint(x=200.0, y=0.0),
            origin_node="INT-04",
            destination_node="INT-06",
            detected_by="gps_beacon",
        ),
        route=EmergencyRoute(
            vehicle_id="AMB-55",
            route_id="RT-55",
            node_sequence=["INT-04", "INT-05", "INT-06"],
            edge_sequence=["EDGE_04_05", "EDGE_05_06"],
            total_distance_m=800.0,
            estimated_travel_time_sec=50.0,
            baseline_travel_time_sec=80.0,
            time_saved_sec=30.0,
            upcoming_intersections=[
                CorridorIntersectionETA(
                    intersection_id="INT-05",
                    approach_direction=Direction.W,
                    eta_sec=10.0,
                    distance_m=160.0,
                    preemption_required=True,
                )
            ],
        ),
    )
    with TestClient(app) as client:
        client.post("/api/v1/emergency/telemetry", json=dispatch.model_dump(mode="json"))
        before_signal = client.get("/api/v1/intersections/INT-05").json()["signal"]

        cv_resp = client.post(
            "/api/v1/telemetry/cv",
            json=_sample_cv_payload(
                source_id="cam-int05",
                intersection_id="INT-05",
                approaches=[
                    ApproachDensity(
                        approach_id="INT-05_N",
                        direction=Direction.N,
                        total_vehicles=14,
                        pcu_load=14.0,
                        density_score=0.9,
                        congestion_level=CongestionLevel.CRITICAL,
                    )
                ],
            ),
        )
        assert cv_resp.status_code == 200
        assert cv_resp.json()["recommendation"]["applied"] is False

        int05 = client.get("/api/v1/intersections/INT-05").json()
        assert int05["signal"]["control_mode"] == SignalControlMode.PREEMPTED.value
        assert int05["signal"]["preempted_for_vehicle_id"] == "AMB-55"
        assert int05["signal"]["phase_colors"] == before_signal["phase_colors"]
        assert int05["signal"]["recommended_phases"] == before_signal["recommended_phases"]
        assert int05["avg_density"] == 0.9

        # Arrival via telemetry releases preempted intersection cleanly
        arrived = EmergencyDispatchPayload(
            alert=EmergencyAlert(
                alert_id="EMG-55",
                vehicle_id="AMB-55",
                status=EmergencyStatus.ARRIVED,
                position=GeoPoint(x=800.0, y=0.0),
                origin_node="INT-04",
                destination_node="INT-06",
                detected_by="gps_beacon",
            )
        )
        rel_resp = client.post("/api/v1/emergency/telemetry", json=arrived.model_dump(mode="json"))
        assert rel_resp.status_code == 200
        assert rel_resp.json()["released_intersections"] == ["INT-05"]
        int05_after = client.get("/api/v1/intersections/INT-05").json()
        assert int05_after["signal"]["control_mode"] == SignalControlMode.ADAPTIVE.value
        assert int05_after["signal"]["preempted_for_vehicle_id"] is None


def test_dashboard_api_shapes_and_signal_override_compatibility() -> None:
    app = create_app()
    with TestClient(app) as client:
        client.post("/api/v1/telemetry/cv", json=_sample_cv_payload())

        health = client.get("/api/health").json()
        assert {"status", "service", "version", "mode", "sim_running", "ws_clients", "intersections_loaded", "uptime_sec", "timestamp"} <= set(health.keys())

        topology = client.get("/api/v1/topology").json()
        assert {"city_name", "intersections", "edges"} <= set(topology.keys())

        weights = client.get("/api/v1/network/weights").json()
        assert "EDGE_02_01" in weights
        assert {"edge_id", "from_intersection", "to_intersection", "density_score", "congestion_level", "effective_speed_mps", "travel_time_sec", "blocked"} <= set(weights["EDGE_02_01"].keys())

        state = client.get("/api/v1/state").json()
        assert {"mode", "sim_running", "sim_step", "topology", "intersections", "edge_weights", "active_emergencies", "active_routes", "recent_v2v_messages", "metrics"} <= set(state.keys())
        int01 = state["intersections"]["INT-01"]
        assert {"config", "approaches", "avg_density", "congestion_level", "signal", "latest_recommendation", "telemetry_source", "last_source_id", "total_detected_vehicles"} <= set(int01.keys())

        override_resp = client.post(
            "/api/v1/signals/INT-01/override",
            json={"mode": "manual", "force_green_direction": "N", "duration_sec": 40, "reason": "operator_test"},
        )
        assert override_resp.status_code == 200
        assert override_resp.json()["control_mode"] == "manual"
        assert override_resp.json()["phase_colors"]["N"] == "green"
