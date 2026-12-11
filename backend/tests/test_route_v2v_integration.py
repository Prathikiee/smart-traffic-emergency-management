"""Integration tests for emergency route guidance, V2V coordination, congestion rerouting, and WS events."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app
from traffic_contracts import (
    ApproachDensity,
    CongestionLevel,
    Direction,
    SignalControlMode,
    TrafficDensity,
    VehicleClass,
    VehicleDetection,
)


def _drain_until(ws, target_event: str, max_reads: int = 20) -> tuple[dict, list[dict]]:
    collected: list[dict] = []
    for _ in range(max_reads):
        ev = ws.receive_json()
        collected.append(ev)
        if ev["event"] == target_event:
            return ev, collected
    raise AssertionError(f"Did not receive event '{target_event}' within {max_reads} WS reads: {collected}")


def test_dispatch_computes_route_targets_v2v_and_isolates_unrelated_junctions() -> None:
    app = create_app()
    with TestClient(app) as client:
        with client.websocket_connect("/ws/dashboard") as ws:
            snap = ws.receive_json()
            assert snap["event"] == "STATE_SNAPSHOT"

            # Seed simulated non-emergency vehicle detections on EDGE_01_04 (approaching INT-04 via INT-04_N)
            cv_res = client.post(
                "/api/v1/telemetry/cv",
                json=TrafficDensity(
                    source_id="cam-int04",
                    intersection_id="INT-04",
                    frame_id=1,
                    fps=2.0,
                    approaches=[
                        ApproachDensity(
                            approach_id="INT-04_N",
                            direction=Direction.N,
                            vehicle_counts={VehicleClass.CAR: 2},
                            total_vehicles=2,
                            pcu_load=2.0,
                            density_score=0.15,
                            congestion_level=CongestionLevel.LOW,
                        )
                    ],
                    detections=[
                        VehicleDetection(
                            track_id=501,
                            vehicle_class=VehicleClass.CAR,
                            confidence=0.92,
                            approach_id="INT-04_N",
                            is_emergency=False,
                        )
                    ],
                ).model_dump(mode="json"),
            )
            assert cv_res.status_code == 200
            _drain_until(ws, "SIGNAL_UPDATE")

            r_disp = client.post(
                "/api/v1/emergency/dispatch",
                json={
                    "vehicle_id": "AMB-ROUTE-1",
                    "vehicle_type": "ambulance",
                    "origin_node": "INT-01",
                    "destination_node": "INT-04",
                    "speed_mps": 16.0,
                },
            )
            assert r_disp.status_code == 201
            body = r_disp.json()
            assert body["route"] is not None
            assert body["route"]["node_sequence"] == ["INT-01", "INT-04"]
            assert body["route"]["edge_sequence"] == ["EDGE_01_04"]
            assert body["route"]["total_cost_sec"] > 0

            assert len(body["v2v_messages"]) == 2
            yield_msg = next(m for m in body["v2v_messages"] if m["message_type"] == "yield")
            assert yield_msg["simulated"] is True
            assert yield_msg["sender_vehicle_id"] == "AMB-ROUTE-1"
            assert yield_msg["emergency_id"] == body["alert"]["alert_id"]
            assert "SIM-INT-04-T501" in yield_msg["target_vehicle_ids"]
            assert "EDGE_01_04" in yield_msg["target_edge_ids"]

            warn_msg = next(m for m in body["v2v_messages"] if m["message_type"] == "warning")
            assert "INT-03" not in warn_msg["target_intersection_ids"]
            assert "INT-06" not in warn_msg["target_intersection_ids"]

            # WebSocket receives EMERGENCY_ALERT, SIGNAL_UPDATE (INT-04 corridor preemption), ROUTE_UPDATE, V2V_NOTIFICATION
            events = [ws.receive_json()["event"] for _ in range(4)]
            assert events == [
                "EMERGENCY_ALERT",
                "SIGNAL_UPDATE",
                "ROUTE_UPDATE",
                "V2V_NOTIFICATION",
            ]

        # GET route & V2V status verify simulated state and isolation
        route_info = client.get("/api/v1/emergency/AMB-ROUTE-1/route").json()
        assert route_info["has_route"] is True
        assert route_info["reachable"] is True
        assert route_info["route"]["edge_sequence"] == ["EDGE_01_04"]

        v2v_status = client.get("/api/v1/v2v/status").json()
        assert v2v_status["simulation_only"] is True
        assert v2v_status["hardware_radio"] is False
        assert v2v_status["active_vehicle_count"] == 1
        assert "AMB-ROUTE-1" in v2v_status["active_by_vehicle"]

        # Unrelated intersections INT-03 and INT-06 remain in adaptive mode
        assert client.get("/api/v1/intersections/INT-03").json()["signal"]["control_mode"] == "adaptive"
        assert client.get("/api/v1/intersections/INT-06").json()["signal"]["control_mode"] == "adaptive"


def test_congestion_and_edge_closure_trigger_rerouting_and_preserve_signal_safety() -> None:
    app = create_app()
    with TestClient(app) as client:
        r_disp = client.post(
            "/api/v1/emergency/dispatch",
            json={
                "vehicle_id": "AMB-REROUTE",
                "origin_node": "INT-04",
                "destination_node": "INT-03",
                "speed_mps": 16.0,
            },
        )
        assert r_disp.status_code == 201
        initial_route = r_disp.json()["route"]
        initial_edges = list(initial_route["edge_sequence"])
        initial_id = initial_route["route_id"]

        # 1. Minor density change on unrelated approach does not needlessly reroute
        client.post(
            "/api/v1/telemetry/cv",
            json=TrafficDensity(
                source_id="cam-int01",
                intersection_id="INT-01",
                frame_id=2,
                fps=2.0,
                approaches=[
                    ApproachDensity(
                        approach_id="INT-01_E",
                        direction=Direction.E,
                        total_vehicles=2,
                        pcu_load=2.0,
                        density_score=0.12,
                        congestion_level=CongestionLevel.LOW,
                    )
                ],
            ).model_dump(mode="json"),
        )
        assert client.get("/api/v1/emergency/AMB-REROUTE/route").json()["route"]["route_id"] == initial_id

        # 2. Blocking the first edge on the chosen route forces immediate detour via clear corridor
        blocked_edge = initial_edges[0]
        with client.websocket_connect("/ws/dashboard") as ws:
            ws.receive_json()  # STATE_SNAPSHOT
            r_patch = client.patch(
                f"/api/v1/network/edges/{blocked_edge}",
                json={"blocked": True, "reason": "road_incident"},
            )
            assert r_patch.status_code == 200
            patch_body = r_patch.json()
            assert patch_body["edge_weight"]["blocked"] is True
            assert "AMB-REROUTE" in patch_body["rerouted_vehicles"]
            new_route = patch_body["updated_routes"][0]
            assert blocked_edge not in new_route["edge_sequence"]
            assert blocked_edge in new_route["avoided_blocked_edges"]
            assert new_route["recalculation_count"] >= 1

            ev_route, seen = _drain_until(ws, "ROUTE_UPDATE")
            assert ev_route["payload"]["route_id"] == new_route["route_id"]
            ev_v2v, _ = _drain_until(ws, "V2V_NOTIFICATION")
            alerts = ev_v2v["payload"]["alerts"]
            assert any(blocked_edge not in m["target_edge_ids"] for m in alerts if m["message_type"] == "yield")

        # Unblocking first edge, then heavily congesting new route via CV triggers adaptive reroute too
        client.patch(f"/api/v1/network/edges/{blocked_edge}", json={"blocked": False})
        for eid in new_route["edge_sequence"]:
            client.patch(f"/api/v1/network/edges/{eid}", json={"density_score": 0.92})
        rerouted_info = client.get("/api/v1/emergency/AMB-REROUTE/route").json()["route"]
        assert rerouted_info["edge_sequence"] != new_route["edge_sequence"]
        # Preempted signals strictly retain safety transitions (no bypass to green across conflicting approaches)
        for j in rerouted_info["upcoming_intersections"]:
            sig = client.get(f"/api/v1/intersections/{j['intersection_id']}").json()["signal"]
            assert sig["control_mode"] == SignalControlMode.PREEMPTED.value


def test_activation_dedup_resolution_cancellation_and_unreachable_api_handling() -> None:
    app = create_app()
    det = VehicleDetection(
        track_id=91,
        vehicle_class=VehicleClass.AMBULANCE,
        confidence=0.95,
        approach_id="INT-01_E",
        is_emergency=True,
    )
    with TestClient(app) as client:
        # 1. Detect via CV sighting -> activate with explicit destination_node
        r_s = client.post(
            "/api/v1/emergency/sightings",
            json={
                "source_id": "cam-int01",
                "intersection_id": "INT-01",
                "frame_id": 10,
                "sightings": [det.model_dump(mode="json")],
            },
        )
        assert r_s.status_code == 200
        alert_id = r_s.json()["created_alerts"][0]["alert_id"]
        vehicle_id = r_s.json()["created_alerts"][0]["vehicle_id"]

        r_act1 = client.post(
            f"/api/v1/emergency/{alert_id}/activate",
            json={"reason": "hospital_dispatch", "destination_node": "INT-02"},
        )
        assert r_act1.status_code == 200
        assert r_act1.json()["destination_node"] == "INT-02"
        assert client.get(f"/api/v1/emergency/{alert_id}/route").json()["route"]["node_sequence"] == [
            "INT-01",
            "INT-02",
        ]
        sent_after_first = client.get("/api/v1/v2v/status").json()["total_v2v_alerts_sent"]
        assert sent_after_first == 2

        # Duplicate /activate call on unchanged emergency suppresses duplicate V2V messages
        r_act2 = client.post(f"/api/v1/emergency/{alert_id}/activate", json={"reason": "hospital_dispatch"})
        assert r_act2.status_code == 200
        assert client.get("/api/v1/v2v/status").json()["total_v2v_alerts_sent"] == sent_after_first

        # Invalid route location rejected cleanly with 422
        r_bad_route = client.post(
            f"/api/v1/emergency/{alert_id}/route",
            json={"destination_node": "INT-999"},
        )
        assert r_bad_route.status_code == 422

        # Blocking all incoming edges to INT-02 makes forced route calculation gracefully report unreachable
        for eid in ("EDGE_01_02", "EDGE_03_02", "EDGE_05_02"):
            client.patch(f"/api/v1/network/edges/{eid}", json={"blocked": True})

        route_unreach = client.get(f"/api/v1/emergency/{alert_id}/route").json()
        assert route_unreach["reachable"] is False
        assert route_unreach["reason"] == "unreachable_destination"
        assert route_unreach["route"] is None

        # Resolve cancels active V2V yield instructions, emits cancellation once, and restores signals
        r_res = client.post(f"/api/v1/emergency/{alert_id}/resolve")
        assert r_res.status_code == 200
        cancelled = r_res.json()["cancelled_v2v_messages"]
        assert len(cancelled) == 1
        assert cancelled[0]["action"] == "corridor_cleared"
        assert cancelled[0]["message_type"] == "cancellation"
        assert cancelled[0]["status"] == "cancelled"

        v2v_after = client.get("/api/v1/v2v/status").json()
        assert v2v_after["active_vehicle_count"] == 0
        assert v2v_after["active_instruction_count"] == 0
        active_filtered = client.get("/api/v1/v2v/alerts", params={"active_only": True}).json()
        assert active_filtered == []

        # Repeated clear call is idempotent with zero duplicate cancellation messages
        total_before_dup_clear = v2v_after["total_v2v_alerts_sent"]
        r_dup_clear = client.post(f"/api/v1/emergency/{vehicle_id}/clear")
        assert r_dup_clear.status_code == 200
        assert r_dup_clear.json()["cancelled_v2v_messages"] == []
        assert client.get("/api/v1/v2v/status").json()["total_v2v_alerts_sent"] == total_before_dup_clear


def test_cv_activation_without_destination_automates_route_v2v_and_multi_emergency_isolation() -> None:
    app = create_app()
    det_1 = VehicleDetection(
        track_id=101,
        vehicle_class=VehicleClass.AMBULANCE,
        confidence=0.94,
        approach_id="INT-04_E",
        is_emergency=True,
    )
    det_2 = VehicleDetection(
        track_id=202,
        vehicle_class=VehicleClass.AMBULANCE,
        confidence=0.91,
        approach_id="INT-01_E",
        is_emergency=True,
    )

    with TestClient(app) as client:
        with client.websocket_connect("/ws/dashboard") as ws:
            ws.receive_json()  # STATE_SNAPSHOT

            # 1. Ingest and activate CV sighting #1 WITHOUT destination_node
            r_s1 = client.post(
                "/api/v1/emergency/sightings",
                json={
                    "source_id": "cam-int04",
                    "intersection_id": "INT-04",
                    "frame_id": 10,
                    "sightings": [det_1.model_dump(mode="json")],
                },
            )
            assert r_s1.status_code == 200
            a1_id = r_s1.json()["created_alerts"][0]["alert_id"]
            v1_id = r_s1.json()["created_alerts"][0]["vehicle_id"]
            assert ws.receive_json()["event"] == "EMERGENCY_ALERT"

            r_act1 = client.post(
                f"/api/v1/emergency/{a1_id}/activate",
                json={"reason": "cv_ambulance_confirmed"},
            )
            assert r_act1.status_code == 200
            act1 = r_act1.json()
            assert act1["status"] == "en_route"
            assert act1["destination_node"] in ("INT-03", "INT-06")

            # WebSocket receives EMERGENCY_ALERT, SIGNAL_UPDATE, ROUTE_UPDATE, V2V_NOTIFICATION
            events = [ws.receive_json()["event"] for _ in range(4)]
            assert events == [
                "EMERGENCY_ALERT",
                "SIGNAL_UPDATE",
                "ROUTE_UPDATE",
                "V2V_NOTIFICATION",
            ]

            route1_info = client.get(f"/api/v1/emergency/{a1_id}/route").json()
            assert route1_info["reachable"] is True
            route1 = route1_info["route"]
            assert route1["route_id"]
            assert route1["node_sequence"][0] == "INT-04"
            assert route1["node_sequence"][-1] == act1["destination_node"]
            assert len(route1["edge_sequence"]) >= 1
            assert route1["estimated_travel_time_sec"] > 0

            v2v_1 = client.get("/api/v1/v2v/alerts", params={"active_only": True}).json()
            assert len(v2v_1) >= 1
            assert all(m["simulated"] is True for m in v2v_1)

            # Duplicate activation suppresses duplicate route/V2V broadcasts
            sent_before_dup = client.get("/api/v1/v2v/status").json()["total_v2v_alerts_sent"]
            r_act1_dup = client.post(
                f"/api/v1/emergency/{a1_id}/activate",
                json={"reason": "cv_ambulance_confirmed"},
            )
            assert r_act1_dup.status_code == 200
            assert client.get("/api/v1/v2v/status").json()["total_v2v_alerts_sent"] == sent_before_dup

            # 2. Ingest and activate CV sighting #2 concurrently
            r_s2 = client.post(
                "/api/v1/emergency/sightings",
                json={
                    "source_id": "cam-int01",
                    "intersection_id": "INT-01",
                    "frame_id": 20,
                    "sightings": [det_2.model_dump(mode="json")],
                },
            )
            a2_id = r_s2.json()["created_alerts"][0]["alert_id"]
            v2_id = r_s2.json()["created_alerts"][0]["vehicle_id"]
            r_act2 = client.post(f"/api/v1/emergency/{a2_id}/activate")
            assert r_act2.status_code == 200

            # 3. Resolve emergency #1 -> clears only v1 route & v1 V2V, preserving v2
            r_res1 = client.post(f"/api/v1/emergency/{a1_id}/resolve")
            assert r_res1.status_code == 200
            assert len(r_res1.json()["cancelled_v2v_messages"]) == 1

            assert client.get(f"/api/v1/emergency/{v1_id}/route").status_code == 404
            route2_still_active = client.get(f"/api/v1/emergency/{v2_id}/route").json()
            assert route2_still_active["reachable"] is True

            active_v2v = client.get("/api/v1/v2v/alerts", params={"active_only": True}).json()
            assert len(active_v2v) >= 1
            assert all(m["sender_vehicle_id"] == v2_id for m in active_v2v)


def test_cv_activation_handles_unreachable_hospitals_honestly() -> None:
    app = create_app()
    det = VehicleDetection(
        track_id=303,
        vehicle_class=VehicleClass.AMBULANCE,
        confidence=0.93,
        approach_id="INT-04_E",
        is_emergency=True,
    )
    with TestClient(app) as client:
        # Block all incoming edges to both hospital intersections (INT-03 and INT-06)
        for eid in ("EDGE_02_03", "EDGE_06_03", "EDGE_03_06", "EDGE_05_06"):
            client.patch(f"/api/v1/network/edges/{eid}", json={"blocked": True})

        r_s = client.post(
            "/api/v1/emergency/sightings",
            json={
                "source_id": "cam-int04",
                "intersection_id": "INT-04",
                "frame_id": 30,
                "sightings": [det.model_dump(mode="json")],
            },
        )
        alert_id = r_s.json()["created_alerts"][0]["alert_id"]
        r_act = client.post(f"/api/v1/emergency/{alert_id}/activate")
        assert r_act.status_code == 200

        route_status = client.get(f"/api/v1/emergency/{alert_id}/route").json()
        assert route_status["reachable"] is False
        assert route_status["reason"] == "unreachable_destination"
        assert route_status["route"] is None
