"""Unit tests for NetworkX congestion-aware routing and simulated V2V coordination."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest

from emergency_module.src.graph_router import (
    DynamicGraphRouter,
    InvalidRouteLocationError,
    UnreachableRouteError,
)
from emergency_module.src.v2v_engine import V2VEngine
from traffic_contracts import (
    CityTopology,
    CongestionLevel,
    EdgeWeight,
    EmergencyAlert,
    EmergencyStatus,
    GeoPoint,
    V2VAction,
    VehicleClass,
)


def _load_topology() -> CityTopology:
    grid_path = Path(__file__).resolve().parents[2] / "config" / "city_grid.json"
    return CityTopology.model_validate(json.loads(grid_path.read_text(encoding="utf-8")))


def _baseline_weights(topology: CityTopology) -> dict[str, EdgeWeight]:
    return {
        edge.edge_id: EdgeWeight(
            edge_id=edge.edge_id,
            from_intersection=edge.from_intersection,
            to_intersection=edge.to_intersection,
            density_score=0.05,
            congestion_level=CongestionLevel.LOW,
            effective_speed_mps=edge.speed_limit_mps,
            travel_time_sec=round(edge.length_m / edge.speed_limit_mps, 2),
            blocked=False,
        )
        for edge in topology.edges
    }


def _make_alert(
    topology: CityTopology,
    *,
    vehicle_id: str = "AMB-UNIT-1",
    alert_id: str = "EMG-UNIT-1",
    origin_node: str = "INT-04",
    destination_node: str = "INT-03",
    intersection_id: str | None = None,
    approach_id: str | None = None,
    current_edge_id: str | None = None,
    status: EmergencyStatus = EmergencyStatus.EN_ROUTE,
) -> EmergencyAlert:
    pos = next(
        item.position
        for item in topology.intersections
        if item.intersection_id == (intersection_id or origin_node)
    )
    return EmergencyAlert(
        alert_id=alert_id,
        vehicle_id=vehicle_id,
        vehicle_type=VehicleClass.AMBULANCE,
        status=status,
        position=GeoPoint.model_validate(pos.model_dump()),
        current_edge_id=current_edge_id,
        origin_node=origin_node,
        destination_node=destination_node,
        priority_level=1,
        detected_by="cv",
        intersection_id=intersection_id or origin_node,
        approach_id=approach_id,
        lifecycle_state="active" if status == EmergencyStatus.EN_ROUTE else status.value,
    )


def test_congestion_aware_route_selection_and_blocked_edge_avoidance() -> None:
    topology = _load_topology()
    router = DynamicGraphRouter(topology=topology)
    weights = _baseline_weights(topology)

    # Heavily congest northern & middle routes from INT-04 -> INT-03 so southern corridor wins
    for congested_id in ("EDGE_04_01", "EDGE_01_02", "EDGE_05_02"):
        weights[congested_id] = weights[congested_id].model_copy(
            update={
                "density_score": 0.90,
                "congestion_level": CongestionLevel.CRITICAL,
                "effective_speed_mps": 4.0,
                "travel_time_sec": 100.0,
            }
        )

    route = router.compute_route(
        vehicle_id="AMB-1",
        origin_node="INT-04",
        destination_node="INT-03",
        edge_weights=weights,
        speed_mps=16.0,
    )
    assert route.node_sequence == ["INT-04", "INT-05", "INT-06", "INT-03"]
    assert route.edge_sequence == ["EDGE_04_05", "EDGE_05_06", "EDGE_06_03"]
    assert route.total_distance_m == 1200.0
    assert route.total_cost_sec is not None
    assert route.total_cost_sec < 100.0
    assert route.time_saved_sec >= 0.0
    assert [u.intersection_id for u in route.upcoming_intersections] == ["INT-05", "INT-06", "INT-03"]

    # Blocking EDGE_04_05 forces reroute away from EDGE_04_05 cleanly
    weights_blocked = _baseline_weights(topology)
    weights_blocked["EDGE_04_05"] = weights_blocked["EDGE_04_05"].model_copy(update={"blocked": True})
    detour = router.compute_route(
        vehicle_id="AMB-1",
        origin_node="INT-04",
        destination_node="INT-03",
        edge_weights=weights_blocked,
    )
    assert "EDGE_04_05" not in detour.edge_sequence
    assert "EDGE_04_05" in detour.avoided_blocked_edges
    assert detour.node_sequence[0] == "INT-04"
    assert detour.node_sequence[-1] == "INT-03"


def test_approach_origin_resolution_unreachable_and_invalid_locations() -> None:
    topology = _load_topology()
    router = DynamicGraphRouter(topology=topology)
    weights = _baseline_weights(topology)

    # Valid approach origin (INT-01_E -> resolves to INT-01, prepends INT-01 preemption ETA)
    plan_from_approach = router.plan_route(
        vehicle_id="AMB-APP",
        origin_node="INT-01_E",
        destination_node="INT-03",
        edge_weights=weights,
    )
    assert plan_from_approach.reachable is True
    assert plan_from_approach.route is not None
    assert plan_from_approach.route.node_sequence == ["INT-01", "INT-02", "INT-03"]
    assert plan_from_approach.route.upcoming_intersections[0].intersection_id == "INT-01"
    assert plan_from_approach.route.upcoming_intersections[0].approach_direction.value == "E"

    # Unknown origin / destination / PENDING handled gracefully
    bad_orig = router.plan_route(
        vehicle_id="AMB-X",
        origin_node="INT-999",
        destination_node="INT-03",
        edge_weights=weights,
    )
    assert bad_orig.reachable is False
    assert bad_orig.reason == "invalid_origin"

    bad_dest = router.plan_route(
        vehicle_id="AMB-X",
        origin_node="INT-01",
        destination_node="PENDING",
        edge_weights=weights,
    )
    assert bad_dest.reachable is False
    assert bad_dest.reason == "invalid_destination"

    with pytest.raises(InvalidRouteLocationError):
        router.compute_route("AMB-X", "INT-999", "INT-03", weights)

    # Disconnect INT-03 by blocking both incoming edges EDGE_02_03 and EDGE_06_03
    for eid in ("EDGE_02_03", "EDGE_06_03"):
        weights[eid] = weights[eid].model_copy(update={"blocked": True})

    unreach = router.plan_route(
        vehicle_id="AMB-BLK",
        origin_node="INT-04",
        destination_node="INT-03",
        edge_weights=weights,
    )
    assert unreach.reachable is False
    assert unreach.reason == "unreachable_destination"
    assert set(unreach.avoided_blocked_edges) == {"EDGE_02_03", "EDGE_06_03"}

    with pytest.raises(UnreachableRouteError):
        router.compute_route("AMB-BLK", "INT-04", "INT-03", weights)


def test_route_recalculation_debounces_minor_noise_and_reroutes_on_meaningful_change() -> None:
    topology = _load_topology()
    router = DynamicGraphRouter(topology=topology, min_recalc_interval_sec=2.0)
    weights = _baseline_weights(topology)
    t0 = datetime(2026, 12, 11, 15, 0, 0, tzinfo=timezone.utc)

    initial = router.plan_route(
        vehicle_id="AMB-RECALC",
        origin_node="INT-04",
        destination_node="INT-03",
        edge_weights=weights,
        computed_at=t0,
    ).route
    assert initial is not None

    # 1. Identical weights -> suppressed
    d_same = router.should_recalculate(
        initial,
        origin_node="INT-04",
        destination_node="INT-03",
        edge_weights=weights,
        now=t0 + timedelta(seconds=10),
    )
    assert d_same.should_recalculate is False
    assert d_same.reason == "unchanged_network_weights"

    # 2. Minor congestion jitter (+1.5s on first edge) -> below threshold, no spam
    minor_weights = dict(weights)
    first_edge = initial.edge_sequence[0]
    minor_weights[first_edge] = minor_weights[first_edge].model_copy(
        update={"density_score": 0.08, "travel_time_sec": minor_weights[first_edge].travel_time_sec + 1.5}
    )
    d_minor = router.should_recalculate(
        initial,
        origin_node="INT-04",
        destination_node="INT-03",
        edge_weights=minor_weights,
        now=t0 + timedelta(seconds=5),
    )
    assert d_minor.should_recalculate is False
    assert d_minor.reason == "below_recalculation_threshold"

    # 3. Heavy congestion on entire initial path -> meaningful alternate corridor found
    heavy_weights = dict(weights)
    for eid in initial.edge_sequence:
        heavy_weights[eid] = heavy_weights[eid].model_copy(
            update={
                "density_score": 0.90,
                "congestion_level": CongestionLevel.CRITICAL,
                "effective_speed_mps": 4.0,
                "travel_time_sec": 100.0,
            }
        )
    d_major = router.should_recalculate(
        initial,
        origin_node="INT-04",
        destination_node="INT-03",
        edge_weights=heavy_weights,
        now=t0 + timedelta(seconds=5),
    )
    assert d_major.should_recalculate is True
    assert d_major.candidate_result is not None
    assert d_major.candidate_result.route is not None
    assert d_major.candidate_result.route.edge_sequence != initial.edge_sequence


def test_v2v_engine_targeting_dedup_unrelated_isolation_and_cancellation() -> None:
    topology = _load_topology()
    router = DynamicGraphRouter(topology=topology)
    v2v = V2VEngine(topology=topology)
    weights = _baseline_weights(topology)

    # Short southern corridor INT-01 -> INT-04 keeps INT-03 & INT-06 completely isolated
    alert = _make_alert(
        topology,
        vehicle_id="AMB-V2V",
        alert_id="EMG-V2V",
        origin_node="INT-01",
        destination_node="INT-04",
        intersection_id="INT-01",
        approach_id="INT-01_E",
        current_edge_id="EDGE_02_01",
    )
    route = router.compute_route("AMB-V2V", "INT-01", "INT-04", weights)

    targets = v2v.identify_affected_targets(alert, route=route)
    assert "EDGE_01_04" in targets.corridor_edges
    assert "INT-01" in targets.corridor_intersections
    assert "INT-04" in targets.corridor_intersections
    assert "INT-03" not in targets.warning_intersections
    assert "INT-06" not in targets.warning_intersections

    msgs = v2v.generate_alerts(
        alert,
        route=route,
        simulated_vehicles_by_edge={"EDGE_01_04": ["SIM-VEH-11", "SIM-VEH-12"]},
    )
    assert len(msgs) == 2
    by_type = {m.message_type: m for m in msgs}
    assert set(by_type.keys()) == {"warning", "yield"}
    for msg in msgs:
        assert msg.emergency_id == "EMG-V2V"
        assert msg.alert_id == "EMG-V2V"
        assert msg.sender_vehicle_id == "AMB-V2V"
        assert msg.simulated is True
        assert msg.status == "active"
        assert msg.expires_at > msg.timestamp
        assert "INT-03" not in msg.target_intersection_ids
        assert "INT-06" not in msg.target_intersection_ids
    assert by_type["yield"].action == V2VAction.YIELD_RIGHT
    assert by_type["yield"].target_vehicle_ids == ["SIM-VEH-11", "SIM-VEH-12"]

    # Unchanged repeat call suppresses duplicates
    assert v2v.generate_alerts(alert, route=route) == []

    # Route update emits updated targets
    new_route = router.compute_route("AMB-V2V", "INT-01", "INT-05", weights)
    updated_msgs = v2v.generate_alerts(alert, route=new_route)
    assert len(updated_msgs) == 2

    # Resolution publishes simulated cancellation once, then suppresses repeats
    resolved = alert.model_copy(update={"status": EmergencyStatus.CLEARED, "lifecycle_state": "resolved"})
    cancel_msgs = v2v.generate_alerts(resolved, route=new_route)
    assert len(cancel_msgs) == 1
    assert cancel_msgs[0].action == V2VAction.CORRIDOR_CLEARED
    assert cancel_msgs[0].message_type == "cancellation"
    assert cancel_msgs[0].status == "cancelled"
    assert cancel_msgs[0].simulated is True
    assert "INT-06" not in cancel_msgs[0].target_intersection_ids

    assert v2v.generate_cancellation_alerts(resolved) == []
