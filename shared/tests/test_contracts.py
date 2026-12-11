"""Contract validation tests for shared Pydantic v2 models and city topology."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from traffic_contracts import (
    AlertSeverity,
    ApproachDensity,
    BoundingBox,
    CityTopology,
    CongestionLevel,
    CorridorIntersectionETA,
    Direction,
    EmergencyAlert,
    EmergencyRoute,
    EmergencyStatus,
    GeoPoint,
    PhaseTiming,
    SignalColor,
    SignalControlMode,
    SignalTiming,
    TrafficDensity,
    V2VAction,
    V2VMessage,
    VehicleClass,
    VehicleDetection,
)


def test_city_grid_topology_loads_validly() -> None:
    grid_path = Path(__file__).resolve().parents[2] / "config" / "city_grid.json"
    raw = json.loads(grid_path.read_text(encoding="utf-8"))
    topology = CityTopology.model_validate(raw)
    assert topology.city_name == "MetroGrid-6"
    assert len(topology.intersections) == 6
    assert len(topology.edges) == 14


def test_vehicle_detection_and_traffic_density_models() -> None:
    detection = VehicleDetection(
        track_id=7,
        vehicle_class=VehicleClass.CAR,
        confidence=0.94,
        approach_id="INT-01_E",
        bbox=BoundingBox(x1=0.1, y1=0.2, x2=0.3, y2=0.45),
        is_emergency=False,
    )
    approach = ApproachDensity(
        approach_id="INT-01_E",
        direction=Direction.E,
        vehicle_counts={VehicleClass.CAR: 12, VehicleClass.BUS: 1},
        total_vehicles=13,
        pcu_load=14.5,
        density_score=0.68,
        queue_length_m=64.0,
        avg_speed_mps=5.2,
        congestion_level=CongestionLevel.HIGH,
    )
    payload = TrafficDensity(
        source_id="cam-int01",
        intersection_id="INT-01",
        frame_id=101,
        fps=2.0,
        approaches=[approach],
        detections=[detection],
    )
    assert payload.intersection_id == "INT-01"
    assert payload.approaches[0].density_score == pytest.approx(0.68)


def test_traffic_density_rejects_out_of_bounds_score() -> None:
    with pytest.raises(ValidationError):
        ApproachDensity(
            approach_id="INT-01_E",
            direction=Direction.E,
            total_vehicles=5,
            pcu_load=5.0,
            density_score=1.5,
            congestion_level=CongestionLevel.CRITICAL,
        )


def test_signal_timing_model() -> None:
    signal = SignalTiming(
        intersection_id="INT-01",
        control_mode=SignalControlMode.ADAPTIVE,
        current_phase_id="NS",
        phase_colors={
            Direction.N: SignalColor.GREEN,
            Direction.S: SignalColor.GREEN,
            Direction.E: SignalColor.RED,
            Direction.W: SignalColor.RED,
        },
        remaining_sec=28.0,
        cycle_length_sec=70,
        recommended_phases=[
            PhaseTiming(
                phase_id="NS",
                green_directions=[Direction.N, Direction.S],
                recommended_green_sec=36,
            ),
            PhaseTiming(
                phase_id="EW",
                green_directions=[Direction.E, Direction.W],
                recommended_green_sec=24,
            ),
        ],
    )
    assert signal.recommended_phases[0].recommended_green_sec == 36


def test_emergency_alert_route_and_v2v_message_models() -> None:
    alert = EmergencyAlert(
        alert_id="EMG-001",
        vehicle_id="AMB-101",
        vehicle_type=VehicleClass.AMBULANCE,
        status=EmergencyStatus.EN_ROUTE,
        position=GeoPoint(x=120.0, y=0.0),
        current_edge_id="EDGE_04_05",
        heading_deg=90.0,
        speed_mps=17.5,
        origin_node="INT-04",
        destination_node="INT-03",
        detected_by="cv",
    )
    route = EmergencyRoute(
        vehicle_id="AMB-101",
        route_id="RT-001",
        node_sequence=["INT-04", "INT-05", "INT-06", "INT-03"],
        edge_sequence=["EDGE_04_05", "EDGE_05_06", "EDGE_06_03"],
        total_distance_m=1200.0,
        estimated_travel_time_sec=72.0,
        baseline_travel_time_sec=110.0,
        time_saved_sec=38.0,
        upcoming_intersections=[
            CorridorIntersectionETA(
                intersection_id="INT-05",
                approach_direction=Direction.W,
                eta_sec=16.0,
                distance_m=280.0,
                preemption_required=True,
            )
        ],
    )
    v2v = V2VMessage(
        message_id="V2V-001",
        sender_vehicle_id="AMB-101",
        target_edge_ids=["EDGE_04_05", "EDGE_05_06"],
        target_vehicle_ids=["veh_12", "veh_19"],
        broadcast_center=GeoPoint(x=120.0, y=0.0),
        radius_m=350.0,
        action=V2VAction.YIELD_RIGHT,
        severity=AlertSeverity.CRITICAL,
        message="Emergency ambulance approaching from West. Yield to right lane.",
        eta_sec=16.0,
    )
    assert alert.vehicle_id == "AMB-101"
    assert route.upcoming_intersections[0].preemption_required is True
    assert v2v.action == V2VAction.YIELD_RIGHT
