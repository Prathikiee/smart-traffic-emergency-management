"""Simulated V2V corridor targeting, warning/yield coordination, and lifecycle cancellation.

Note:
    This module implements software simulation of V2V messaging only. It does NOT
    communicate over real DSRC, C-V2X, ITS-G5, or hardware vehicle radios.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import uuid

from traffic_contracts import (
    AlertSeverity,
    CityTopology,
    EmergencyAlert,
    EmergencyRoute,
    EmergencyStatus,
    GeoPoint,
    IntersectionConfig,
    RoadEdgeConfig,
    V2VAction,
    V2VMessage,
)

from .detector import EmergencyDetector, EmergencyDetectorStub, V2VTargetContext


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def prepare_v2v_target_context(
    alert: EmergencyAlert,
    topology: CityTopology,
) -> V2VTargetContext:
    """Resolve relevant intersections and road edges for a simulated V2V broadcast."""
    return EmergencyDetector(topology=topology).build_v2v_target_context(alert)


@dataclass(frozen=True)
class V2VAffectedTargets:
    """Computed corridor and 1-hop adjacent targets for simulated V2V coordination."""

    corridor_edges: tuple[str, ...]
    corridor_intersections: tuple[str, ...]
    adjacent_edges: tuple[str, ...]
    adjacent_intersections: tuple[str, ...]
    warning_edges: tuple[str, ...]
    warning_intersections: tuple[str, ...]


class V2VEngine:
    """Simulated V2V coordination engine with targeting, deduplication, and cancellation."""

    def __init__(
        self,
        topology: CityTopology | None = None,
        *,
        default_radius_m: float = 350.0,
        warning_ttl_sec: float = 20.0,
        yield_ttl_sec: float = 15.0,
        cancellation_ttl_sec: float = 10.0,
        adjacent_lookahead_hops: int = 2,
    ) -> None:
        self.topology = topology
        self.default_radius_m = default_radius_m
        self.warning_ttl_sec = warning_ttl_sec
        self.yield_ttl_sec = yield_ttl_sec
        self.cancellation_ttl_sec = cancellation_ttl_sec
        self.adjacent_lookahead_hops = adjacent_lookahead_hops

        self._intersections: dict[str, IntersectionConfig] = {}
        self._edges_by_id: dict[str, RoadEdgeConfig] = {}
        self._incoming_edges: dict[str, list[RoadEdgeConfig]] = {}
        if topology is not None:
            self._index_topology(topology)

        self._last_state_signature: dict[str, tuple[object, ...]] = {}
        self._active_targets_by_vehicle: dict[str, V2VAffectedTargets] = {}

    def _index_topology(self, topology: CityTopology) -> None:
        self._intersections = {item.intersection_id: item for item in topology.intersections}
        self._edges_by_id = {edge.edge_id: edge for edge in topology.edges}
        self._incoming_edges = {item.intersection_id: [] for item in topology.intersections}
        for edge in topology.edges:
            self._incoming_edges.setdefault(edge.to_intersection, []).append(edge)

    def identify_affected_targets(
        self,
        alert: EmergencyAlert,
        route: EmergencyRoute | None = None,
    ) -> V2VAffectedTargets:
        """Determine corridor edges, adjacent feeder edges, and affected intersections."""
        corridor_edges: list[str] = []
        corridor_intersections: list[str] = []

        if route is not None:
            for edge_id in route.edge_sequence:
                if edge_id and edge_id not in corridor_edges:
                    corridor_edges.append(edge_id)
            if (
                alert.current_edge_id
                and alert.current_edge_id in self._edges_by_id
                and alert.current_edge_id not in corridor_edges
            ):
                corridor_edges.insert(0, alert.current_edge_id)
            for node_id in route.node_sequence:
                if node_id and node_id not in corridor_intersections:
                    corridor_intersections.append(node_id)
        else:
            active_int = alert.intersection_id or (
                alert.origin_node if alert.origin_node != "PENDING" else None
            )
            if active_int and (not self._intersections or active_int in self._intersections):
                corridor_intersections.append(active_int)

            if alert.current_edge_id and (
                not self._edges_by_id or alert.current_edge_id in self._edges_by_id
            ):
                corridor_edges.append(alert.current_edge_id)
            elif alert.target_edge_ids:
                for edge_id in alert.target_edge_ids:
                    if edge_id not in corridor_edges:
                        corridor_edges.append(edge_id)
            elif active_int:
                for edge in self._incoming_edges.get(active_int, []):
                    if edge.edge_id not in corridor_edges:
                        corridor_edges.append(edge.edge_id)

        # Adjacent junctions & feeder edges stay scoped to the active corridor head so distant
        # unrelated intersections are never unnecessarily targeted.
        adjacent_lookahead = corridor_intersections[: self.adjacent_lookahead_hops]
        adjacent_edges: list[str] = []
        adjacent_intersections: list[str] = []

        corridor_edge_set = set(corridor_edges)
        corridor_int_set = set(corridor_intersections)

        for junction_id in adjacent_lookahead:
            for edge in self._incoming_edges.get(junction_id, []):
                if edge.edge_id not in corridor_edge_set and edge.edge_id not in adjacent_edges:
                    adjacent_edges.append(edge.edge_id)
                if (
                    edge.from_intersection not in corridor_int_set
                    and edge.from_intersection not in adjacent_intersections
                ):
                    adjacent_intersections.append(edge.from_intersection)

        if route is None and corridor_edges:
            for edge_id in corridor_edges:
                edge = self._edges_by_id.get(edge_id)
                if edge is not None:
                    for node_id in (edge.from_intersection, edge.to_intersection):
                        if (
                            node_id not in corridor_int_set
                            and node_id not in adjacent_intersections
                        ):
                            adjacent_intersections.append(node_id)

        warning_edges = list(corridor_edges)
        for edge_id in adjacent_edges:
            if edge_id not in warning_edges:
                warning_edges.append(edge_id)

        warning_intersections = list(corridor_intersections)
        for int_id in adjacent_intersections:
            if int_id not in warning_intersections:
                warning_intersections.append(int_id)

        return V2VAffectedTargets(
            corridor_edges=tuple(corridor_edges),
            corridor_intersections=tuple(corridor_intersections),
            adjacent_edges=tuple(adjacent_edges),
            adjacent_intersections=tuple(adjacent_intersections),
            warning_edges=tuple(warning_edges),
            warning_intersections=tuple(warning_intersections),
        )

    @staticmethod
    def build_state_signature(
        alert: EmergencyAlert,
        route: EmergencyRoute | None,
        targets: V2VAffectedTargets,
    ) -> tuple[object, ...]:
        """Compute a deduplication fingerprint for the current emergency & corridor state."""
        return (
            alert.alert_id,
            alert.vehicle_id,
            alert.status.value,
            alert.lifecycle_state or "",
            alert.intersection_id or "",
            alert.approach_id or "",
            alert.current_edge_id or "",
            route.route_id if route is not None else "",
            targets.corridor_edges,
            targets.warning_intersections,
        )

    def _collect_simulated_vehicles(
        self,
        edge_ids: tuple[str, ...],
        simulated_vehicles_by_edge: dict[str, list[str]] | None,
    ) -> list[str]:
        collected: list[str] = []
        if simulated_vehicles_by_edge:
            for edge_id in edge_ids:
                for vid in simulated_vehicles_by_edge.get(edge_id, []):
                    if vid not in collected:
                        collected.append(vid)
        if not collected:
            for edge_id in edge_ids:
                collected.append(f"SIM-VEH-{edge_id}")
        return collected

    def generate_alerts(
        self,
        alert: EmergencyAlert,
        route: EmergencyRoute | None = None,
        *,
        simulated_vehicles_by_edge: dict[str, list[str]] | None = None,
        now: datetime | None = None,
        force: bool = False,
    ) -> list[V2VMessage]:
        """Generate targeted simulated warning and yield V2V messages, suppressing unchanged duplicates."""
        if alert.status in (EmergencyStatus.ARRIVED, EmergencyStatus.CLEARED) or (
            alert.lifecycle_state == "resolved"
        ):
            return self.generate_cancellation_alerts(alert, now=now, force=force)

        targets = self.identify_affected_targets(alert, route=route)
        signature = self.build_state_signature(alert, route=route, targets=targets)
        if not force and self._last_state_signature.get(alert.vehicle_id) == signature:
            return []

        ref_now = _normalize_utc(now or _utc_now())
        center: GeoPoint = alert.position
        first_eta: float | None = None
        if route is not None and route.upcoming_intersections:
            first_eta = route.upcoming_intersections[0].eta_sec

        yield_target_edges = targets.corridor_edges or targets.warning_edges
        target_vehicles = self._collect_simulated_vehicles(
            yield_target_edges,
            simulated_vehicles_by_edge,
        )

        destination_label = (
            alert.destination_node
            if alert.destination_node and alert.destination_node != "PENDING"
            else (targets.corridor_intersections[-1] if targets.corridor_intersections else "corridor")
        )
        route_label = f" route {route.route_id}" if route is not None else ""

        messages: list[V2VMessage] = []

        # 1. Corridor-wide & adjacent intersection warning for approaching cross-traffic
        warning_edges = list(targets.warning_edges)
        if warning_edges or targets.warning_intersections:
            messages.append(
                V2VMessage(
                    message_id=f"V2V-WARN-{uuid.uuid4().hex[:8].upper()}",
                    alert_id=alert.alert_id,
                    emergency_id=alert.alert_id,
                    sender_vehicle_id=alert.vehicle_id,
                    target_edge_ids=warning_edges,
                    target_intersection_ids=list(targets.warning_intersections),
                    target_vehicle_ids=list(target_vehicles),
                    broadcast_center=center,
                    radius_m=self.default_radius_m,
                    action=V2VAction.HOLD_BEFORE_INTERSECTION,
                    severity=AlertSeverity.WARNING,
                    message_type="warning",
                    status="active",
                    simulated=True,
                    message=(
                        f"[SIMULATED V2V] Emergency {alert.vehicle_id} ({alert.vehicle_type.value}) "
                        f"active{route_label} toward {destination_label}; hold clear of affected junctions."
                    ),
                    eta_sec=first_eta,
                    timestamp=ref_now,
                    expires_at=ref_now + timedelta(seconds=self.warning_ttl_sec),
                )
            )

        # 2. Direct corridor yield instruction for simulated vehicles ahead on affected edges
        if yield_target_edges:
            yield_action = (
                V2VAction.YIELD_RIGHT
                if alert.priority_level <= 2
                else V2VAction.CLEAR_CENTER_LANE
            )
            messages.append(
                V2VMessage(
                    message_id=f"V2V-YLD-{uuid.uuid4().hex[:8].upper()}",
                    alert_id=alert.alert_id,
                    emergency_id=alert.alert_id,
                    sender_vehicle_id=alert.vehicle_id,
                    target_edge_ids=list(yield_target_edges),
                    target_intersection_ids=list(targets.corridor_intersections),
                    target_vehicle_ids=list(target_vehicles),
                    broadcast_center=center,
                    radius_m=self.default_radius_m,
                    action=yield_action,
                    severity=AlertSeverity.CRITICAL,
                    message_type="yield",
                    status="active",
                    simulated=True,
                    message=(
                        f"[SIMULATED YIELD] Vehicles on {', '.join(yield_target_edges)} "
                        f"yield right lane for emergency unit {alert.vehicle_id}."
                    ),
                    eta_sec=first_eta,
                    timestamp=ref_now,
                    expires_at=ref_now + timedelta(seconds=self.yield_ttl_sec),
                )
            )

        if messages:
            self._last_state_signature[alert.vehicle_id] = signature
            self._active_targets_by_vehicle[alert.vehicle_id] = targets

        return messages

    def generate_cancellation_alerts(
        self,
        alert: EmergencyAlert,
        *,
        route: EmergencyRoute | None = None,
        now: datetime | None = None,
        force: bool = False,
    ) -> list[V2VMessage]:
        """Publish simulated cancellation/clear notice once when an emergency resolves."""
        had_active = alert.vehicle_id in self._active_targets_by_vehicle
        prior_targets = self._active_targets_by_vehicle.pop(alert.vehicle_id, None)
        self._last_state_signature.pop(alert.vehicle_id, None)

        if not had_active and not force:
            return []

        if prior_targets is None:
            prior_targets = self.identify_affected_targets(alert, route=route)

        ref_now = _normalize_utc(now or _utc_now())
        target_edges = list(prior_targets.warning_edges or alert.target_edge_ids)
        target_intersections = list(prior_targets.warning_intersections)

        return [
            V2VMessage(
                message_id=f"V2V-CLR-{uuid.uuid4().hex[:8].upper()}",
                alert_id=alert.alert_id,
                emergency_id=alert.alert_id,
                sender_vehicle_id=alert.vehicle_id,
                target_edge_ids=target_edges,
                target_intersection_ids=target_intersections,
                target_vehicle_ids=[],
                broadcast_center=alert.position,
                radius_m=self.default_radius_m,
                action=V2VAction.CORRIDOR_CLEARED,
                severity=AlertSeverity.INFO,
                message_type="cancellation",
                status="cancelled",
                simulated=True,
                message=(
                    f"[SIMULATED V2V CLEAR] Emergency {alert.vehicle_id} resolved "
                    f"({alert.status.value}); cancel yield instructions and resume normal flow."
                ),
                eta_sec=0.0,
                timestamp=ref_now,
                expires_at=ref_now + timedelta(seconds=self.cancellation_ttl_sec),
            )
        ]

    def reset_vehicle(self, vehicle_id: str) -> None:
        """Clear dedup state for a resolved/removed emergency vehicle."""
        self._last_state_signature.pop(vehicle_id, None)
        self._active_targets_by_vehicle.pop(vehicle_id, None)


V2VEngineStub = V2VEngine

__all__ = [
    "EmergencyDetectorStub",
    "V2VAffectedTargets",
    "V2VEngine",
    "V2VEngineStub",
    "V2VTargetContext",
    "prepare_v2v_target_context",
]
