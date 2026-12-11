"""Backend API and WebSocket smoke tests."""

from fastapi.testclient import TestClient

from app.main import create_app
from traffic_contracts import (
    AlertSeverity,
    CongestionLevel,
    CorridorIntersectionETA,
    Direction,
    EmergencyAlert,
    EmergencyDispatchPayload,
    EmergencyRoute,
    EmergencyStatus,
    GeoPoint,
    ApproachDensity,
    TrafficDensity,
    V2VAction,
    V2VMessage,
    VehicleClass,
)


def test_health_endpoint() -> None:
    app = create_app()
    with TestClient(app) as client:
        resp = client.get("/api/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert body["service"] == "smart-traffic-backend"
        assert body["intersections_loaded"] == 6


def test_topology_and_state_endpoints() -> None:
    app = create_app()
    with TestClient(app) as client:
        topo_resp = client.get("/api/v1/topology")
        assert topo_resp.status_code == 200
        assert topo_resp.json()["city_name"] == "MetroGrid-6"

        state_resp = client.get("/api/v1/state")
        assert state_resp.status_code == 200
        assert len(state_resp.json()["intersections"]) == 6


def test_cv_telemetry_triggers_adaptive_signal_recommendation() -> None:
    app = create_app()
    payload = TrafficDensity(
        source_id="cam-int02",
        intersection_id="INT-02",
        frame_id=12,
        fps=2.0,
        approaches=[
            ApproachDensity(
                approach_id="INT-02_S",
                direction=Direction.S,
                vehicle_counts={VehicleClass.CAR: 18, VehicleClass.BUS: 2},
                total_vehicles=20,
                pcu_load=23.0,
                density_score=0.82,
                queue_length_m=95.0,
                congestion_level=CongestionLevel.HIGH,
            ),
            ApproachDensity(
                approach_id="INT-02_E",
                direction=Direction.E,
                vehicle_counts={VehicleClass.CAR: 3},
                total_vehicles=3,
                pcu_load=3.0,
                density_score=0.15,
                queue_length_m=15.0,
                congestion_level=CongestionLevel.LOW,
            ),
        ],
    )
    with TestClient(app) as client:
        resp = client.post("/api/v1/telemetry/cv", json=payload.model_dump(mode="json"))
        assert resp.status_code == 200
        data = resp.json()
        assert data["accepted"] is True
        rec = data["recommendation"]
        assert rec["recommended_ns_green_sec"] > rec["recommended_ew_green_sec"]


def test_emergency_telemetry_and_v2v_preemption_flow() -> None:
    app = create_app()
    dispatch = EmergencyDispatchPayload(
        alert=EmergencyAlert(
            alert_id="EMG-99",
            vehicle_id="AMB-77",
            status=EmergencyStatus.EN_ROUTE,
            position=GeoPoint(x=200.0, y=0.0),
            origin_node="INT-04",
            destination_node="INT-03",
            detected_by="gps_beacon",
        ),
        route=EmergencyRoute(
            vehicle_id="AMB-77",
            route_id="RT-99",
            node_sequence=["INT-04", "INT-05", "INT-06", "INT-03"],
            edge_sequence=["EDGE_04_05", "EDGE_05_06", "EDGE_06_03"],
            total_distance_m=1200.0,
            estimated_travel_time_sec=70.0,
            baseline_travel_time_sec=105.0,
            time_saved_sec=35.0,
            upcoming_intersections=[
                CorridorIntersectionETA(
                    intersection_id="INT-05",
                    approach_direction=Direction.W,
                    eta_sec=12.0,
                    distance_m=200.0,
                    preemption_required=True,
                )
            ],
        ),
        v2v_messages=[
            V2VMessage(
                message_id="V2V-99",
                sender_vehicle_id="AMB-77",
                target_edge_ids=["EDGE_04_05"],
                broadcast_center=GeoPoint(x=200.0, y=0.0),
                radius_m=350.0,
                action=V2VAction.YIELD_RIGHT,
                severity=AlertSeverity.CRITICAL,
                message="Yield right lane for AMB-77",
            )
        ],
    )
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/emergency/telemetry",
            json=dispatch.model_dump(mode="json"),
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["preempted_intersections"] == ["INT-05"]
        assert body["alerts_broadcast"] == 1

        clear_resp = client.post("/api/v1/emergency/AMB-77/clear")
        assert clear_resp.status_code == 200
        assert clear_resp.json()["released_intersections"] == ["INT-05"]


def test_dashboard_websocket_sends_snapshot() -> None:
    app = create_app()
    with TestClient(app) as client:
        with client.websocket_connect("/ws/dashboard") as ws:
            msg = ws.receive_json()
            assert msg["event"] == "STATE_SNAPSHOT"
            assert msg["seq"] == 1
            assert len(msg["payload"]["intersections"]) == 6
