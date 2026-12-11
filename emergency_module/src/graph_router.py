"""Congestion-aware NetworkX emergency route guidance on the canonical CityTopology."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import uuid

import networkx as nx

from traffic_contracts import (
    ApproachConfig,
    CityTopology,
    CorridorIntersectionETA,
    Direction,
    EdgeWeight,
    EmergencyRoute,
    IntersectionConfig,
    RoadEdgeConfig,
)


class RoutePlanningError(ValueError):
    """Base error raised when dynamic route computation cannot produce a valid path."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


class InvalidRouteLocationError(RoutePlanningError):
    """Raised when origin or destination is not present in the canonical topology."""


class UnreachableRouteError(RoutePlanningError):
    """Raised when no unblocked path connects origin and destination."""


@dataclass(frozen=True)
class RoutePlanResult:
    """Structured outcome returned by non-raising ``DynamicGraphRouter.plan_route``."""

    reachable: bool
    route: EmergencyRoute | None = None
    total_cost_sec: float | None = None
    reason: str | None = None
    detail: str | None = None
    resolved_origin_node: str | None = None
    resolved_destination_node: str | None = None
    avoided_blocked_edges: tuple[str, ...] = ()
    metadata: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class RecalculationDecision:
    """Decision on whether an active route should be recalculated after network changes."""

    should_recalculate: bool
    reason: str
    candidate_result: RoutePlanResult | None = None
    current_path_cost_sec: float | None = None
    candidate_path_cost_sec: float | None = None


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


class DynamicGraphRouter:
    """Congestion-aware shortest-time route planner built directly on CityTopology."""

    def __init__(
        self,
        topology: CityTopology,
        *,
        preemption_horizon_sec: float = 120.0,
        min_recalc_relative_delta: float = 0.12,
        min_recalc_abs_delta_sec: float = 5.0,
        min_recalc_interval_sec: float = 2.0,
        per_junction_signal_delay_sec: float = 10.0,
    ) -> None:
        self.topology = topology
        self.preemption_horizon_sec = preemption_horizon_sec
        self.min_recalc_relative_delta = min_recalc_relative_delta
        self.min_recalc_abs_delta_sec = min_recalc_abs_delta_sec
        self.min_recalc_interval_sec = min_recalc_interval_sec
        self.per_junction_signal_delay_sec = per_junction_signal_delay_sec

        self._intersections: dict[str, IntersectionConfig] = {
            item.intersection_id: item for item in topology.intersections
        }
        self._edges: dict[str, RoadEdgeConfig] = {
            edge.edge_id: edge for edge in topology.edges
        }
        self._edges_by_pair: dict[tuple[str, str], RoadEdgeConfig] = {
            (edge.from_intersection, edge.to_intersection): edge for edge in topology.edges
        }
        self._approaches: dict[str, tuple[str, ApproachConfig]] = {}
        self._incoming_approach_by_edge: dict[tuple[str, str], Direction] = {}
        for junction in topology.intersections:
            for app in junction.approaches:
                self._approaches[app.approach_id] = (junction.intersection_id, app)
                self._incoming_approach_by_edge[(junction.intersection_id, app.incoming_edge_id)] = (
                    app.direction
                )

    def resolve_location(
        self,
        location: str | None,
    ) -> tuple[str | None, str | None]:
        """Resolve an intersection ID, approach ID, or edge ID to ``(intersection_id, approach_id)``."""
        if not location or not location.strip():
            return None, None
        clean = location.strip()
        if clean == "PENDING":
            return None, None
        if clean in self._intersections:
            return clean, None
        if clean in self._approaches:
            int_id, app_cfg = self._approaches[clean]
            return int_id, app_cfg.approach_id
        if clean in self._edges:
            edge = self._edges[clean]
            return edge.to_intersection, None
        return None, None

    def resolve_default_destination(
        self,
        origin_node: str,
        *,
        edge_weights: dict[str, EdgeWeight] | None = None,
        closed_edges: set[str] | frozenset[str] | None = None,
    ) -> str | None:
        """Resolve a canonical hospital destination node for ``origin_node``."""
        resolved_origin, _ = self.resolve_location(origin_node)
        if resolved_origin is None:
            return None

        hospital_nodes = [
            item.intersection_id
            for item in self.topology.intersections
            if "hospital" in item.name.lower()
        ]
        if not hospital_nodes:
            return None

        candidates = [n for n in hospital_nodes if n != resolved_origin] or hospital_nodes
        best_dest: str | None = None
        best_cost = float("inf")
        for dest in candidates:
            plan = self.plan_route(
                vehicle_id="DEFAULT-PROBE",
                origin_node=resolved_origin,
                destination_node=dest,
                edge_weights=edge_weights,
                closed_edges=closed_edges,
            )
            if (
                plan.reachable
                and plan.total_cost_sec is not None
                and plan.total_cost_sec < best_cost
            ):
                best_cost = plan.total_cost_sec
                best_dest = dest

        return best_dest or candidates[0]

    def _edge_traversal_cost(
        self,
        edge: RoadEdgeConfig,
        edge_weights: dict[str, EdgeWeight] | None,
    ) -> tuple[float, float, float, bool]:
        """Return ``(routing_cost_sec, ambient_time_sec, density_score, blocked)`` for an edge."""
        weight = edge_weights.get(edge.edge_id) if edge_weights else None
        if weight is None:
            free_flow = edge.length_m / edge.speed_limit_mps
            return free_flow, free_flow, 0.0, False
        if weight.blocked or weight.effective_speed_mps <= 0.0:
            return float("inf"), float("inf"), weight.density_score, True
        ambient = float(weight.travel_time_sec)
        # Small density tie-breaker breaks ties toward less congested equal-time corridors.
        routing_cost = ambient * (1.0 + 0.05 * float(weight.density_score))
        return routing_cost, ambient, float(weight.density_score), False

    def compute_congestion_signature(
        self,
        edge_weights: dict[str, EdgeWeight] | None = None,
        closed_edges: set[str] | frozenset[str] | None = None,
    ) -> str:
        """Build a stable fingerprint of quantized network congestion and blocked states."""
        closed = closed_edges or frozenset()
        parts: list[str] = []
        for edge_id in sorted(self._edges):
            ew = edge_weights.get(edge_id) if edge_weights else None
            if ew is None:
                parts.append(f"{edge_id}:0:{int(edge_id in closed)}")
            else:
                quant_density = round(float(ew.density_score), 2)
                quant_time = round(float(ew.travel_time_sec), 1)
                is_blocked = int(ew.blocked or edge_id in closed)
                parts.append(f"{edge_id}:{quant_density}:{quant_time}:{is_blocked}")
        digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]
        return digest

    def _build_weighted_graph(
        self,
        edge_weights: dict[str, EdgeWeight] | None = None,
        closed_edges: set[str] | frozenset[str] | None = None,
    ) -> tuple[nx.DiGraph, list[str]]:
        closed = set(closed_edges or ())
        blocked_edges: list[str] = []
        graph = nx.DiGraph()
        for intersection_id in self._intersections:
            graph.add_node(intersection_id)

        for edge_id, edge in self._edges.items():
            cost, ambient, density, ew_blocked = self._edge_traversal_cost(edge, edge_weights)
            if ew_blocked or edge_id in closed:
                blocked_edges.append(edge_id)
                continue
            graph.add_edge(
                edge.from_intersection,
                edge.to_intersection,
                edge_id=edge_id,
                cost=cost,
                ambient_time_sec=ambient,
                density_score=density,
                length_m=edge.length_m,
                speed_limit_mps=edge.speed_limit_mps,
            )
        return graph, sorted(blocked_edges)

    def path_cost(
        self,
        edge_sequence: list[str],
        edge_weights: dict[str, EdgeWeight] | None = None,
        closed_edges: set[str] | frozenset[str] | None = None,
    ) -> tuple[float | None, list[str]]:
        """Evaluate current weighted travel cost of an existing ``edge_sequence``."""
        closed = set(closed_edges or ())
        total_cost = 0.0
        blocked_on_path: list[str] = []
        for edge_id in edge_sequence:
            edge = self._edges.get(edge_id)
            if edge is None:
                return None, [edge_id]
            cost, _, _, ew_blocked = self._edge_traversal_cost(edge, edge_weights)
            if ew_blocked or edge_id in closed:
                blocked_on_path.append(edge_id)
                continue
            total_cost += cost
        if blocked_on_path:
            return None, blocked_on_path
        return round(total_cost, 2), []

    def plan_route(
        self,
        *,
        vehicle_id: str,
        origin_node: str,
        destination_node: str,
        edge_weights: dict[str, EdgeWeight] | None = None,
        speed_mps: float = 16.0,
        origin_approach_id: str | None = None,
        closed_edges: set[str] | frozenset[str] | None = None,
        route_id: str | None = None,
        recalculation_reason: str | None = None,
        recalculation_count: int = 0,
        computed_at: datetime | None = None,
    ) -> RoutePlanResult:
        """Compute congestion-aware route guidance without raising on invalid/blocked cases."""
        if speed_mps <= 0.0:
            return RoutePlanResult(
                reachable=False,
                reason="invalid_speed",
                detail="Emergency vehicle speed_mps must be greater than zero.",
            )

        resolved_origin, approach_from_origin = self.resolve_location(origin_node)
        if resolved_origin is None:
            return RoutePlanResult(
                reachable=False,
                reason="invalid_origin",
                detail=f"Origin location '{origin_node}' is not a valid topology node, approach, or edge.",
            )

        resolved_dest, _ = self.resolve_location(destination_node)
        if resolved_dest is None:
            return RoutePlanResult(
                reachable=False,
                reason="invalid_destination",
                detail=(
                    f"Destination location '{destination_node}' is not a valid canonical intersection."
                ),
                resolved_origin_node=resolved_origin,
            )

        effective_approach_id = origin_approach_id or approach_from_origin
        if effective_approach_id and effective_approach_id != "unassigned":
            app_entry = self._approaches.get(effective_approach_id)
            if app_entry is None or app_entry[0] != resolved_origin:
                return RoutePlanResult(
                    reachable=False,
                    reason="invalid_approach",
                    detail=(
                        f"Approach '{effective_approach_id}' does not belong to origin intersection "
                        f"'{resolved_origin}'."
                    ),
                    resolved_origin_node=resolved_origin,
                    resolved_destination_node=resolved_dest,
                )

        graph, blocked_edges = self._build_weighted_graph(
            edge_weights=edge_weights,
            closed_edges=closed_edges,
        )
        now = _normalize_utc(computed_at or _utc_now())
        sig = self.compute_congestion_signature(edge_weights=edge_weights, closed_edges=closed_edges)

        if resolved_origin == resolved_dest:
            upcoming: list[CorridorIntersectionETA] = []
            if effective_approach_id and effective_approach_id in self._approaches:
                _, app_cfg = self._approaches[effective_approach_id]
                upcoming.append(
                    CorridorIntersectionETA(
                        intersection_id=resolved_origin,
                        approach_direction=app_cfg.direction,
                        eta_sec=0.0,
                        distance_m=0.0,
                        preemption_required=True,
                    )
                )
            trivial_route = EmergencyRoute(
                vehicle_id=vehicle_id,
                route_id=route_id or f"RT-{uuid.uuid4().hex[:6].upper()}",
                node_sequence=[resolved_origin],
                edge_sequence=[],
                total_distance_m=0.0,
                estimated_travel_time_sec=0.0,
                baseline_travel_time_sec=0.0,
                time_saved_sec=0.0,
                upcoming_intersections=upcoming,
                origin_node=resolved_origin,
                destination_node=resolved_dest,
                total_cost_sec=0.0,
                avoided_blocked_edges=blocked_edges,
                recalculation_reason=recalculation_reason,
                recalculation_count=recalculation_count,
                congestion_signature=sig,
                computed_at=now,
            )
            return RoutePlanResult(
                reachable=True,
                route=trivial_route,
                total_cost_sec=0.0,
                resolved_origin_node=resolved_origin,
                resolved_destination_node=resolved_dest,
                avoided_blocked_edges=tuple(blocked_edges),
                metadata={
                    "hop_count": 0,
                    "blocked_edges_avoided": blocked_edges,
                    "origin_approach_id": effective_approach_id,
                },
            )

        try:
            node_sequence = nx.shortest_path(
                graph,
                source=resolved_origin,
                target=resolved_dest,
                weight="cost",
            )
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return RoutePlanResult(
                reachable=False,
                reason="unreachable_destination",
                detail=(
                    f"No unblocked path from '{resolved_origin}' to '{resolved_dest}' "
                    f"(blocked edges: {blocked_edges})."
                ),
                resolved_origin_node=resolved_origin,
                resolved_destination_node=resolved_dest,
                avoided_blocked_edges=tuple(blocked_edges),
                metadata={"blocked_edges_avoided": blocked_edges},
            )

        edge_sequence: list[str] = []
        upcoming: list[CorridorIntersectionETA] = []
        if effective_approach_id and effective_approach_id in self._approaches:
            _, app_cfg = self._approaches[effective_approach_id]
            upcoming.append(
                CorridorIntersectionETA(
                    intersection_id=resolved_origin,
                    approach_direction=app_cfg.direction,
                    eta_sec=0.0,
                    distance_m=0.0,
                    preemption_required=True,
                )
            )

        total_distance_m = 0.0
        total_cost_sec = 0.0
        emergency_travel_sec = 0.0
        baseline_travel_sec = 0.0

        for u, v in zip(node_sequence, node_sequence[1:]):
            edge = self._edges_by_pair[(u, v)]
            edge_sequence.append(edge.edge_id)
            cost, ambient_time, density, _ = self._edge_traversal_cost(edge, edge_weights)

            total_distance_m += edge.length_m
            total_cost_sec += cost

            # With corridor clearing and green-wave preemption, emergency slowdown from ambient
            # density is bounded and junction stop delay is avoided.
            emg_edge_speed = max(
                3.5,
                min(speed_mps, edge.speed_limit_mps * 1.15) * (1.0 - 0.35 * density),
            )
            emg_segment_sec = edge.length_m / emg_edge_speed
            emergency_travel_sec += emg_segment_sec
            baseline_travel_sec += ambient_time + self.per_junction_signal_delay_sec

            approach_dir = self._incoming_approach_by_edge.get((v, edge.edge_id), edge.direction)
            upcoming.append(
                CorridorIntersectionETA(
                    intersection_id=v,
                    approach_direction=approach_dir,
                    eta_sec=round(emergency_travel_sec, 2),
                    distance_m=round(total_distance_m, 2),
                    preemption_required=emergency_travel_sec <= self.preemption_horizon_sec,
                )
            )

        est_time = round(emergency_travel_sec, 2)
        base_time = round(max(est_time, baseline_travel_sec), 2)
        saved_time = round(max(0.0, base_time - est_time), 2)
        rounded_cost = round(total_cost_sec, 2)

        route = EmergencyRoute(
            vehicle_id=vehicle_id,
            route_id=route_id or f"RT-{uuid.uuid4().hex[:6].upper()}",
            node_sequence=list(node_sequence),
            edge_sequence=edge_sequence,
            total_distance_m=round(total_distance_m, 2),
            estimated_travel_time_sec=est_time,
            baseline_travel_time_sec=base_time,
            time_saved_sec=saved_time,
            upcoming_intersections=upcoming,
            origin_node=resolved_origin,
            destination_node=resolved_dest,
            total_cost_sec=rounded_cost,
            avoided_blocked_edges=blocked_edges,
            recalculation_reason=recalculation_reason,
            recalculation_count=recalculation_count,
            congestion_signature=sig,
            computed_at=now,
        )
        return RoutePlanResult(
            reachable=True,
            route=route,
            total_cost_sec=rounded_cost,
            resolved_origin_node=resolved_origin,
            resolved_destination_node=resolved_dest,
            avoided_blocked_edges=tuple(blocked_edges),
            metadata={
                "hop_count": len(edge_sequence),
                "blocked_edges_avoided": blocked_edges,
                "origin_approach_id": effective_approach_id,
                "congestion_signature": sig,
            },
        )

    def compute_route(
        self,
        vehicle_id: str,
        origin_node: str,
        destination_node: str,
        edge_weights: dict[str, EdgeWeight] | None = None,
        speed_mps: float = 16.0,
        *,
        origin_approach_id: str | None = None,
        closed_edges: set[str] | frozenset[str] | None = None,
        route_id: str | None = None,
        recalculation_reason: str | None = None,
        recalculation_count: int = 0,
    ) -> EmergencyRoute:
        """Compute optimal EmergencyRoute using live EdgeWeight travel times or raise RoutePlanningError."""
        result = self.plan_route(
            vehicle_id=vehicle_id,
            origin_node=origin_node,
            destination_node=destination_node,
            edge_weights=edge_weights,
            speed_mps=speed_mps,
            origin_approach_id=origin_approach_id,
            closed_edges=closed_edges,
            route_id=route_id,
            recalculation_reason=recalculation_reason,
            recalculation_count=recalculation_count,
        )
        if not result.reachable or result.route is None:
            if result.reason == "unreachable_destination":
                raise UnreachableRouteError(result.reason, result.detail or "Destination unreachable")
            raise InvalidRouteLocationError(
                result.reason or "invalid_route_request",
                result.detail or "Invalid origin or destination",
            )
        return result.route

    def should_recalculate(
        self,
        current_route: EmergencyRoute,
        *,
        origin_node: str,
        destination_node: str,
        edge_weights: dict[str, EdgeWeight] | None = None,
        speed_mps: float = 16.0,
        origin_approach_id: str | None = None,
        closed_edges: set[str] | frozenset[str] | None = None,
        now: datetime | None = None,
        force: bool = False,
    ) -> RecalculationDecision:
        """Decide whether congestion shifts or road closures justify rerouting without spamming."""
        ref_now = _normalize_utc(now or _utc_now())
        new_sig = self.compute_congestion_signature(edge_weights=edge_weights, closed_edges=closed_edges)

        current_cost_now, blocked_on_current = self.path_cost(
            current_route.edge_sequence,
            edge_weights=edge_weights,
            closed_edges=closed_edges,
        )

        # Any blocked edge on the active corridor requires immediate bypass regardless of cooldown.
        if blocked_on_current:
            candidate = self.plan_route(
                vehicle_id=current_route.vehicle_id,
                origin_node=origin_node,
                destination_node=destination_node,
                edge_weights=edge_weights,
                speed_mps=speed_mps,
                origin_approach_id=origin_approach_id,
                closed_edges=closed_edges,
                recalculation_reason=f"edge_blocked:{','.join(blocked_on_current)}",
                recalculation_count=current_route.recalculation_count + 1,
                computed_at=ref_now,
            )
            return RecalculationDecision(
                should_recalculate=True,
                reason=f"edge_blocked:{','.join(blocked_on_current)}",
                candidate_result=candidate,
                current_path_cost_sec=None,
                candidate_path_cost_sec=candidate.total_cost_sec,
            )

        if not force and current_route.congestion_signature == new_sig:
            return RecalculationDecision(
                should_recalculate=False,
                reason="unchanged_network_weights",
                current_path_cost_sec=current_cost_now,
            )

        elapsed_since_last = (ref_now - _normalize_utc(current_route.computed_at)).total_seconds()
        if not force and elapsed_since_last < self.min_recalc_interval_sec:
            # Allow urgent reroute if cost jumped dramatically; debounce small incremental updates.
            prior_cost = current_route.total_cost_sec or current_cost_now or 0.0
            cost_jump = abs((current_cost_now or 0.0) - prior_cost)
            urgent_threshold = max(self.min_recalc_abs_delta_sec * 2.0, prior_cost * 0.25)
            if cost_jump < urgent_threshold:
                return RecalculationDecision(
                    should_recalculate=False,
                    reason="debounced_within_min_interval",
                    current_path_cost_sec=current_cost_now,
                )

        candidate = self.plan_route(
            vehicle_id=current_route.vehicle_id,
            origin_node=origin_node,
            destination_node=destination_node,
            edge_weights=edge_weights,
            speed_mps=speed_mps,
            origin_approach_id=origin_approach_id,
            closed_edges=closed_edges,
            recalculation_reason="congestion_threshold_exceeded" if not force else "forced_recalculation",
            recalculation_count=current_route.recalculation_count + 1,
            computed_at=ref_now,
        )
        if not candidate.reachable or candidate.route is None or candidate.total_cost_sec is None:
            return RecalculationDecision(
                should_recalculate=force,
                reason=candidate.reason or "candidate_unreachable",
                candidate_result=candidate,
                current_path_cost_sec=current_cost_now,
                candidate_path_cost_sec=None,
            )

        if force:
            return RecalculationDecision(
                should_recalculate=True,
                reason="forced_recalculation",
                candidate_result=candidate,
                current_path_cost_sec=current_cost_now,
                candidate_path_cost_sec=candidate.total_cost_sec,
            )

        assert current_cost_now is not None
        prior_recorded = current_route.total_cost_sec if current_route.total_cost_sec is not None else current_cost_now
        path_switched = candidate.route.edge_sequence != current_route.edge_sequence
        cost_gain_via_switch = current_cost_now - candidate.total_cost_sec
        cost_shift_on_current = abs(current_cost_now - prior_recorded)
        threshold = max(self.min_recalc_abs_delta_sec, prior_recorded * self.min_recalc_relative_delta)

        if path_switched and cost_gain_via_switch >= threshold:
            candidate.route.recalculation_reason = "better_alternate_corridor"
            return RecalculationDecision(
                should_recalculate=True,
                reason="better_alternate_corridor",
                candidate_result=candidate,
                current_path_cost_sec=current_cost_now,
                candidate_path_cost_sec=candidate.total_cost_sec,
            )

        if cost_shift_on_current >= threshold:
            candidate.route.recalculation_reason = "significant_congestion_change"
            return RecalculationDecision(
                should_recalculate=True,
                reason="significant_congestion_change",
                candidate_result=candidate,
                current_path_cost_sec=current_cost_now,
                candidate_path_cost_sec=candidate.total_cost_sec,
            )

        return RecalculationDecision(
            should_recalculate=False,
            reason="below_recalculation_threshold",
            candidate_result=candidate,
            current_path_cost_sec=current_cost_now,
            candidate_path_cost_sec=candidate.total_cost_sec,
        )


DynamicGraphRouterStub = DynamicGraphRouter

__all__ = [
    "DynamicGraphRouter",
    "DynamicGraphRouterStub",
    "InvalidRouteLocationError",
    "RecalculationDecision",
    "RoutePlanResult",
    "RoutePlanningError",
    "UnreachableRouteError",
]
