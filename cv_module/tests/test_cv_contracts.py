"""Independent contract tests for cv_module without heavy CV runtime deps."""

from cv_module.src.detector import VehicleDetectorStub
from traffic_contracts import (
    ApproachDensity,
    BoundingBox,
    CongestionLevel,
    Direction,
    TrafficDensity,
    VehicleClass,
    VehicleDetection,
)


def test_cv_module_can_build_shared_telemetry_contract() -> None:
    detection = VehicleDetection(
        track_id=1,
        vehicle_class=VehicleClass.AMBULANCE,
        confidence=0.91,
        approach_id="INT-01_E",
        bbox=BoundingBox(x1=0.2, y1=0.3, x2=0.4, y2=0.5),
        is_emergency=True,
    )
    payload = TrafficDensity(
        source_id="cam-int01",
        intersection_id="INT-01",
        frame_id=1,
        fps=2.0,
        approaches=[
            ApproachDensity(
                approach_id="INT-01_E",
                direction=Direction.E,
                vehicle_counts={VehicleClass.AMBULANCE: 1},
                total_vehicles=1,
                pcu_load=3.0,
                density_score=0.2,
                congestion_level=CongestionLevel.LOW,
                emergency_detected=True,
            )
        ],
        detections=[detection],
        emergency_sightings=[detection],
    )
    assert payload.emergency_sightings[0].is_emergency is True
    assert VehicleDetectorStub().weights_path == "cv_module/models/yolo11n.pt"
