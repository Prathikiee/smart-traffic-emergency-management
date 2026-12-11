"""Comprehensive tests for safe emergency signal preemption, transitions, and arbitration."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app
from app.services.signal_engine import has_conflicting_non_red
from traffic_contracts import (
    ApproachDensity,
    CongestionLevel,
    Direction,
    SignalColor,
    SignalControlMode,
    TrafficDensity,
    VehicleClass,
    VehicleDetection,
)


def _assert_signal_safe(signal_dict: dict) -> None:
    colors = {Direction(k): SignalColor(v) for k, v in signal_dict["phase_colors"].items()}
    assert not has_conflicting_non_red(colors), f"Conflicting non-red colors detected: {colors}"


def test_emergency_activation_requests_priority_and_preserves_other_intersections() -> None:
    app = create_app()
    det = VehicleDetection(
        track_id=10,
        vehicle_class=VehicleClass.AMBULANCE,
        confidence=0.92,
        approach_id="INT-01_E",
        is_emergency=True,
    )

    with TestClient(app) as client:
        r_sight = client.post(
            "/api/v1/emergency/sightings",
            json={
                "source_id": "cam-int01",
                "intersection_id": "INT-01",
                "frame_id": 1,
                "sightings": [det.model_dump(mode="json")],
            },
        )
        assert r_sight.status_code == 200
        alert = r_sight.json()["created_alerts"][0]

        # Detected alone does not preempt yet
        int01_before = client.get("/api/v1/intersections/INT-01").json()
        assert int01_before["signal"]["control_mode"] == SignalControlMode.ADAPTIVE.value

        # Transitioning to active requests signal priority on INT-01_E
        r_act = client.post(
            f"/api/v1/emergency/{alert['alert_id']}/activate",
            json={"reason": "confirmed_corridor"},
        )
        assert r_act.status_code == 200
        assert r_act.json()["status"] == "en_route"

        int01_after = client.get("/api/v1/intersections/INT-01").json()
        sig = int01_after["signal"]
        assert sig["control_mode"] == SignalControlMode.PREEMPTED.value
        assert sig["preempted_for_vehicle_id"] == alert["vehicle_id"]
        assert sig["target_approach_id"] == "INT-01_E"
        assert sig["preemption_started_at"] is not None
        assert "INT-01_E" in sig["reason"]
        _assert_signal_safe(sig)

        # Unrelated intersections remain operating in normal adaptive mode
        for other_id in ("INT-02", "INT-03", "INT-04", "INT-05", "INT-06"):
            other = client.get(f"/api/v1/intersections/{other_id}").json()
            assert other["signal"]["control_mode"] == SignalControlMode.ADAPTIVE.value


def test_safe_min_green_pedestrian_yellow_all_red_before_priority_green() -> None:
    app = create_app()

    with TestClient(app) as client:
        # INT-01 starts with NS=GREEN, EW=RED, phase_elapsed=0
        start_sig = client.get("/api/v1/intersections/INT-01").json()["signal"]
        assert start_sig["current_phase_id"] == "NS"
        assert start_sig["phase_colors"]["N"] == "green"
        assert start_sig["phase_colors"]["E"] == "red"

        # Request priority on INT-01_E (requires EW phase)
        r_pre = client.post(
            "/api/v1/signals/preempt",
            json={
                "vehicle_id": "AMB-SAFE-1",
                "intersection_id": "INT-01",
                "approach_id": "INT-01_E",
                "priority_level": 1,
                "reason": "unit_test_safe_transition",
            },
        )
        assert r_pre.status_code == 200
        assert r_pre.json()["status"] == "preempting"
        s0 = r_pre.json()["signal"]
        assert s0["preemption_stage"] == "min_green_hold"
        assert s0["phase_colors"]["N"] == "green"
        assert s0["phase_colors"]["E"] == "red"
        _assert_signal_safe(s0)

        # 1. Advance 5s -> still holding minimum green (not skipped!)
        client.post("/api/v1/signals/advance", json={"elapsed_sec": 5.0})
        s1 = client.get("/api/v1/intersections/INT-01").json()["signal"]
        assert s1["preemption_stage"] == "min_green_hold"
        assert s1["phase_colors"]["N"] == "green"
        assert s1["phase_colors"]["E"] == "red"
        _assert_signal_safe(s1)

        # 2. Advance remaining 10s of min_green -> enters pedestrian_clearance (4s)
        client.post("/api/v1/signals/advance", json={"elapsed_sec": 10.0})
        s2 = client.get("/api/v1/intersections/INT-01").json()["signal"]
        assert s2["preemption_stage"] == "pedestrian_clearance"
        assert s2["pedestrian_clearance_remaining_sec"] == 4.0
        assert s2["phase_colors"]["N"] == "green"
        assert s2["phase_colors"]["E"] == "red"
        _assert_signal_safe(s2)

        # 3. Advance 4s pedestrian clearance -> enters yellow_clearance (3s)
        client.post("/api/v1/signals/advance", json={"elapsed_sec": 4.0})
        s3 = client.get("/api/v1/intersections/INT-01").json()["signal"]
        assert s3["preemption_stage"] == "yellow_clearance"
        assert s3["phase_colors"] == {"N": "yellow", "S": "yellow", "E": "red", "W": "red"}
        _assert_signal_safe(s3)

        # 4. Advance 3s yellow -> enters all_red_clearance (2s), ALL directions RED
        client.post("/api/v1/signals/advance", json={"elapsed_sec": 3.0})
        s4 = client.get("/api/v1/intersections/INT-01").json()["signal"]
        assert s4["preemption_stage"] == "all_red_clearance"
        assert s4["phase_colors"] == {"N": "red", "S": "red", "E": "red", "W": "red"}
        _assert_signal_safe(s4)

        # 5. Advance 2s all-red -> priority green finally granted to EW only!
        client.post("/api/v1/signals/advance", json={"elapsed_sec": 2.0})
        s5 = client.get("/api/v1/intersections/INT-01").json()["signal"]
        assert s5["preemption_stage"] == "priority_green"
        assert s5["current_phase_id"] == "EW"
        assert s5["phase_colors"] == {"N": "red", "S": "red", "E": "green", "W": "green"}
        _assert_signal_safe(s5)


def test_duplicate_requests_suppressed_and_invalid_unassigned_rejected() -> None:
    app = create_app()
    with TestClient(app) as client:
        # Invalid/unassigned approach rejected via /signals/preempt -> 422
        r_unassigned = client.post(
            "/api/v1/signals/preempt",
            json={
                "vehicle_id": "AMB-BAD",
                "intersection_id": "INT-01",
                "approach_id": "unassigned",
            },
        )
        assert r_unassigned.status_code == 422

        r_wrong_approach = client.post(
            "/api/v1/signals/preempt",
            json={
                "vehicle_id": "AMB-BAD",
                "intersection_id": "INT-01",
                "approach_id": "INT-02_S",
            },
        )
        assert r_wrong_approach.status_code == 422

        # Unassigned CV sighting activates without granting unsafe signal priority
        unassigned_det = VehicleDetection(
            track_id=77,
            vehicle_class=VehicleClass.AMBULANCE,
            confidence=0.90,
            approach_id="unassigned",
            is_emergency=True,
        )
        r_cv = client.post(
            "/api/v1/emergency/sightings",
            json={
                "source_id": "cam-int01",
                "intersection_id": "INT-01",
                "frame_id": 1,
                "sightings": [unassigned_det.model_dump(mode="json")],
            },
        )
        assert r_cv.status_code == 200
        unassigned_aid = r_cv.json()["created_alerts"][0]["alert_id"]
        client.post(f"/api/v1/emergency/{unassigned_aid}/activate")
        assert (
            client.get("/api/v1/intersections/INT-01").json()["signal"]["control_mode"]
            == SignalControlMode.ADAPTIVE.value
        )

        # Valid request followed by duplicate request for same active emergency
        r1 = client.post(
            "/api/v1/signals/preempt",
            json={
                "vehicle_id": "AMB-DUP",
                "intersection_id": "INT-01",
                "approach_id": "INT-01_S",
                "priority_level": 1,
            },
        )
        assert r1.status_code == 200
        assert r1.json()["status"] == "priority_green"

        r2 = client.post(
            "/api/v1/signals/preempt",
            json={
                "vehicle_id": "AMB-DUP",
                "intersection_id": "INT-01",
                "approach_id": "INT-01_S",
                "priority_level": 1,
            },
        )
        assert r2.status_code == 200
        assert r2.json()["status"] == "duplicate_suppressed"

        preemptions = client.get("/api/v1/signals/preemptions").json()
        active_audits = [
            a
            for a in preemptions["audit_log"]
            if a["vehicle_id"] == "AMB-DUP" and a["restoration_state"] == "active"
        ]
        assert len(active_audits) == 1


def test_resolution_restores_adaptive_signal_scheduling_and_resumes_recommendations() -> None:
    app = create_app()
    det = VehicleDetection(
        track_id=21,
        vehicle_class=VehicleClass.POLICE,
        confidence=0.89,
        approach_id="INT-01_E",
        is_emergency=True,
    )

    with TestClient(app) as client:
        # 1. Seed CV density on INT-01 first
        density_payload = TrafficDensity(
            source_id="cam-int01",
            intersection_id="INT-01",
            frame_id=1,
            fps=2.0,
            approaches=[
                ApproachDensity(
                    approach_id="INT-01_E",
                    direction=Direction.E,
                    total_vehicles=12,
                    pcu_load=14.0,
                    density_score=0.80,
                    congestion_level=CongestionLevel.HIGH,
                ),
                ApproachDensity(
                    approach_id="INT-01_S",
                    direction=Direction.S,
                    total_vehicles=2,
                    pcu_load=2.0,
                    density_score=0.13,
                    congestion_level=CongestionLevel.LOW,
                ),
            ],
        )
        client.post("/api/v1/telemetry/cv", json=density_payload.model_dump(mode="json"))

        # 2. Detect & activate emergency on INT-01_E, advance through safety clearances to priority green
        r_s = client.post(
            "/api/v1/emergency/sightings",
            json={
                "source_id": "cam-int01",
                "intersection_id": "INT-01",
                "frame_id": 2,
                "sightings": [det.model_dump(mode="json")],
            },
        )
        alert_id = r_s.json()["created_alerts"][0]["alert_id"]
        vehicle_id = r_s.json()["created_alerts"][0]["vehicle_id"]

        with client.websocket_connect("/ws/dashboard") as ws:
            ws.receive_json()  # STATE_SNAPSHOT
            client.post(f"/api/v1/emergency/{alert_id}/activate")
            e1 = ws.receive_json()
            e2 = ws.receive_json()
            assert [e1["event"], e2["event"]] == ["EMERGENCY_ALERT", "SIGNAL_UPDATE"]

            # Advance 24s total (15s min_green + 4s ped + 3s yellow + 2s all_red) -> priority_green
            client.post("/api/v1/signals/advance", json={"elapsed_sec": 24.0})
            sig_green = client.get("/api/v1/intersections/INT-01").json()["signal"]
            assert sig_green["preemption_stage"] == "priority_green"
            assert sig_green["phase_colors"]["E"] == "green"

            # Drain WS SIGNAL_UPDATE emitted by advance
            while True:
                msg = ws.receive_json()
                if msg["event"] == "SIGNAL_UPDATE" and msg["payload"]["signal"]["preemption_stage"] == "priority_green":
                    break

            # 3. Resolve emergency -> restores adaptive scheduling and broadcasts both events
            r_res = client.post(f"/api/v1/emergency/{alert_id}/resolve")
            assert r_res.status_code == 200
            assert r_res.json()["released_intersections"] == ["INT-01"]

            ev_emg = ws.receive_json()
            ev_sig = ws.receive_json()
            assert ev_emg["event"] == "EMERGENCY_ALERT"
            assert ev_emg["payload"]["status"] == "cleared"
            assert ev_sig["event"] == "SIGNAL_UPDATE"
            assert ev_sig["payload"]["signal"]["control_mode"] == "adaptive"
            assert ev_sig["payload"]["signal"]["restored_from_preemption_at"] is not None

        int01_restored = client.get("/api/v1/intersections/INT-01").json()
        assert int01_restored["signal"]["control_mode"] == "adaptive"
        assert int01_restored["signal"]["preempted_for_vehicle_id"] is None
        assert int01_restored["signal"]["target_approach_id"] is None
        assert f"restored_adaptive_after_preemption:{vehicle_id}" in int01_restored["signal"]["reason"]
        assert int01_restored["latest_recommendation"]["applied"] is True

        # Subsequent CV telemetry updates apply adaptive recommendations again
        density_payload_2 = density_payload.model_copy(
            update={
                "frame_id": 3,
                "approaches": [
                    ApproachDensity(
                        approach_id="INT-01_E",
                        direction=Direction.E,
                        total_vehicles=1,
                        pcu_load=1.0,
                        density_score=0.07,
                        congestion_level=CongestionLevel.LOW,
                    ),
                    ApproachDensity(
                        approach_id="INT-01_S",
                        direction=Direction.S,
                        total_vehicles=14,
                        pcu_load=16.0,
                        density_score=0.90,
                        congestion_level=CongestionLevel.CRITICAL,
                    ),
                ],
            }
        )
        r_cv2 = client.post("/api/v1/telemetry/cv", json=density_payload_2.model_dump(mode="json"))
        assert r_cv2.status_code == 200
        assert r_cv2.json()["recommendation"]["applied"] is True
        assert (
            r_cv2.json()["recommendation"]["recommended_ns_green_sec"]
            > r_cv2.json()["recommendation"]["recommended_ew_green_sec"]
        )

        # Audit log records preemption & restoration
        audit = client.get("/api/v1/signals/preemptions").json()["audit_log"]
        matching = [a for a in audit if a["vehicle_id"] == vehicle_id]
        assert len(matching) == 1
        assert matching[0]["target_approach_id"] == "INT-01_E"
        assert matching[0]["restoration_state"] == "restored_adaptive"
        assert matching[0]["restored_at"] is not None


def test_competing_emergencies_follow_deterministic_arbitration_and_handoff() -> None:
    app = create_app()
    with TestClient(app) as client:
        # Scenario A: Equal priority (P1 vs P1) -> FIFO queues second conflicting vehicle, hands off safely on resolve
        r_first = client.post(
            "/api/v1/signals/preempt",
            json={
                "vehicle_id": "AMB-P1-FIRST",
                "intersection_id": "INT-01",
                "approach_id": "INT-01_E",
                "priority_level": 1,
            },
        )
        assert r_first.status_code == 200
        assert r_first.json()["status"] == "preempting"

        r_second = client.post(
            "/api/v1/signals/preempt",
            json={
                "vehicle_id": "AMB-P1-SECOND",
                "intersection_id": "INT-01",
                "approach_id": "INT-01_S",
                "priority_level": 1,
            },
        )
        assert r_second.status_code == 200
        assert r_second.json()["status"] == "queued"

        # Finish transition for FIRST -> EW gets GREEN
        client.post("/api/v1/signals/advance", json={"elapsed_sec": 24.0})
        sig_first = client.get("/api/v1/intersections/INT-01").json()["signal"]
        assert sig_first["preempted_for_vehicle_id"] == "AMB-P1-FIRST"
        assert sig_first["phase_colors"]["E"] == "green"
        _assert_signal_safe(sig_first)

        # Clear FIRST -> hands off deterministically to queued SECOND (safe transition from EW -> NS)
        client.post("/api/v1/emergency/AMB-P1-FIRST/clear")
        sig_handoff = client.get("/api/v1/intersections/INT-01").json()["signal"]
        assert sig_handoff["control_mode"] == "preempted"
        assert sig_handoff["preempted_for_vehicle_id"] == "AMB-P1-SECOND"
        assert sig_handoff["target_approach_id"] == "INT-01_S"
        assert sig_handoff["preemption_stage"] == "min_green_hold"
        _assert_signal_safe(sig_handoff)

        client.post("/api/v1/signals/advance", json={"elapsed_sec": 24.0})
        sig_second_green = client.get("/api/v1/intersections/INT-01").json()["signal"]
        assert sig_second_green["preemption_stage"] == "priority_green"
        assert sig_second_green["phase_colors"] == {"N": "green", "S": "green", "E": "red", "W": "red"}

        # Clear SECOND -> restores normal adaptive scheduling
        client.post("/api/v1/emergency/AMB-P1-SECOND/clear")
        assert (
            client.get("/api/v1/intersections/INT-01").json()["signal"]["control_mode"]
            == "adaptive"
        )

        # Scenario B: Strictly higher priority (P1) supersedes lower priority (P3) safely
        r_low = client.post(
            "/api/v1/signals/preempt",
            json={
                "vehicle_id": "ESCORT-P3",
                "intersection_id": "INT-02",
                "approach_id": "INT-02_S",
                "priority_level": 3,
            },
        )
        assert r_low.status_code == 200
        client.post("/api/v1/signals/advance", json={"elapsed_sec": 24.0})
        assert (
            client.get("/api/v1/intersections/INT-02").json()["signal"]["phase_colors"]["S"]
            == "green"
        )

        r_high = client.post(
            "/api/v1/signals/preempt",
            json={
                "vehicle_id": "AMB-P1-URGENT",
                "intersection_id": "INT-02",
                "approach_id": "INT-02_E",
                "priority_level": 1,
            },
        )
        assert r_high.status_code == 200
        assert r_high.json()["status"] == "preempting"
        sig_superseded = client.get("/api/v1/intersections/INT-02").json()["signal"]
        assert sig_superseded["preempted_for_vehicle_id"] == "AMB-P1-URGENT"
        assert sig_superseded["preemption_stage"] in ("min_green_hold", "pedestrian_clearance")
        assert sig_superseded["phase_colors"]["E"] == "red"
        _assert_signal_safe(sig_superseded)
