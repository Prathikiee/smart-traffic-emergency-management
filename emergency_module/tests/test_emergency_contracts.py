"""Independent contract tests for emergency_module without running routing/V2V logic."""

from emergency_module.src.v2v_engine import V2VEngineStub
from traffic_contracts import (
    AlertSeverity,
    CorridorIntersectionETA,
    Direction,
    EmergencyAlert,
    EmergencyDispatchPayload,
    EmergencyRoute,
    EmergencyStatus,
    GeoPoint,
    V2VAction,
    V2VMessage,
)


def test_emergency_module_can_construct_dispatch_payload() -> None:
    alert = EmergencyAlert(
        alert_id="EMG-01",
        vehicle_id="AMB-01",
        status=EmergencyStatus.DISPATCHED,
        position=GeoPoint(x=0.0, y=0.0),
        origin_node="INT-04",
        destination_node="INT-03",
        detected_by="manual",
    )
    route = EmergencyRoute(
        vehicle_id="AMB-01",
        route_id="RT-01",
        node_sequence=["INT-04", "INT-05", "INT-06", "INT-03"],
        edge_sequence=["EDGE_04_05", "EDGE_05_06", "EDGE_06_03"],
        total_distance_m=1200.0,
        estimated_travel_time_sec=75.0,
        baseline_travel_time_sec=110.0,
        time_saved_sec=35.0,
        upcoming_intersections=[
            CorridorIntersectionETA(
                intersection_id="INT-05",
                approach_direction=Direction.W,
                eta_sec=18.0,
                distance_m=280.0,
                preemption_required=True,
            )
        ],
    )
    v2v = V2VMessage(
        message_id="V2V-01",
        sender_vehicle_id="AMB-01",
        target_edge_ids=["EDGE_04_05"],
        broadcast_center=GeoPoint(x=0.0, y=0.0),
        action=V2VAction.CLEAR_CENTER_LANE,
        severity=AlertSeverity.CRITICAL,
        message="Ambulance dispatched from INT-04 toward Hospital at INT-03",
    )
    payload = EmergencyDispatchPayload(alert=alert, route=route, v2v_messages=[v2v])
    assert payload.route is not None
    assert len(payload.v2v_messages) == 1
    assert V2VEngineStub().default_radius_m == 350.0
