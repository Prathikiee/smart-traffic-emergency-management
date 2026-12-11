"""Unit tests for emergency_module sighting validation, dedup keys, and V2V targeting."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from emergency_module.src.detector import EmergencyDetector
from emergency_module.src.v2v_engine import prepare_v2v_target_context
from traffic_contracts import (
    CityTopology,
    VehicleClass,
    VehicleDetection,
)


def _load_topology() -> CityTopology:
    grid_path = Path(__file__).resolve().parents[2] / "config" / "city_grid.json"
    return CityTopology.model_validate(json.loads(grid_path.read_text(encoding="utf-8")))


def test_emergency_detector_validates_sighting_and_builds_v2v_context() -> None:
    topology = _load_topology()
    detector = EmergencyDetector(topology=topology)
    now = datetime.now(timezone.utc)
    det = VehicleDetection(
        track_id=42,
        vehicle_class=VehicleClass.AMBULANCE,
        confidence=0.84,
        approach_id="INT-01_E",
        is_emergency=True,
    )

    validation = detector.validate_sighting(
        intersection_id="INT-01",
        source_id="cam-int01",
        detection=det,
        timestamp=now,
        now=now,
    )
    assert validation.valid is True
    assert validation.approach_id == "INT-01_E"
    assert validation.incoming_edge_id == "EDGE_02_01"
    assert "EDGE_02_01" in validation.target_edge_ids

    alert = detector.build_alert_from_sighting(
        intersection_id="INT-01",
        source_id="cam-int01",
        frame_id=100,
        timestamp=now,
        detection=det,
        validation=validation,
    )
    assert alert.track_id == 42
    assert alert.intersection_id == "INT-01"
    assert alert.approach_id == "INT-01_E"
    assert alert.source_id == "cam-int01"
    assert alert.confidence == 0.84
    assert alert.lifecycle_state == "detected"

    ctx = prepare_v2v_target_context(alert, topology)
    assert ctx.intersection_id == "INT-01"
    assert "EDGE_02_01" in ctx.target_edge_ids
    assert "INT-02" in ctx.target_intersection_ids
    assert "INT-04" in ctx.target_intersection_ids


def test_emergency_detector_rejects_stale_and_low_confidence_sightings() -> None:
    topology = _load_topology()
    detector = EmergencyDetector(topology=topology, min_confidence=0.65, max_sighting_age_sec=30.0)
    now = datetime.now(timezone.utc)

    stale = detector.validate_sighting(
        intersection_id="INT-01",
        source_id="cam-int01",
        detection=VehicleDetection(
            track_id=1,
            vehicle_class=VehicleClass.AMBULANCE,
            confidence=0.9,
            approach_id="INT-01_E",
            is_emergency=True,
        ),
        timestamp=now - timedelta(seconds=60),
        now=now,
    )
    assert stale.valid is False
    assert stale.reason == "stale_sighting"

    low_conf = detector.validate_sighting(
        intersection_id="INT-01",
        source_id="cam-int01",
        detection=VehicleDetection(
            track_id=2,
            vehicle_class=VehicleClass.AMBULANCE,
            confidence=0.45,
            approach_id="INT-01_E",
            is_emergency=True,
        ),
        timestamp=now,
        now=now,
    )
    assert low_conf.valid is False
    assert low_conf.reason == "confidence_below_threshold"

    bad_approach = detector.validate_sighting(
        intersection_id="INT-01",
        source_id="cam-int01",
        detection=VehicleDetection(
            track_id=3,
            vehicle_class=VehicleClass.POLICE,
            confidence=0.9,
            approach_id="INT-05_N",
            is_emergency=True,
        ),
        timestamp=now,
        now=now,
    )
    assert bad_approach.valid is False
    assert bad_approach.reason == "invalid_approach_id"
