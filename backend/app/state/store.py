"""Async-safe in-memory traffic, signal, emergency, and V2V state store."""

import asyncio
from collections import deque
from datetime import datetime, timezone
import time

from traffic_contracts import (
    AdaptiveTimingRecommendation,
    CityTopology,
    CongestionLevel,
    DashboardSnapshot,
    DataSourceMode,
    Direction,
    EdgeWeight,
    EmergencyAlert,
    EmergencyRoute,
    EmergencyStatus,
    IntersectionLiveState,
    PhaseTiming,
    SignalColor,
    SignalControlMode,
    SignalTiming,
    SystemMetrics,
    TrafficDensity,
    V2VMessage,
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def density_to_congestion_level(density_score: float) -> CongestionLevel:
    """Map normalized density [0, 1] into discrete congestion tier."""
    if density_score >= 0.85:
        return CongestionLevel.CRITICAL
    if density_score >= 0.60:
        return CongestionLevel.HIGH
    if density_score >= 0.30:
        return CongestionLevel.MODERATE
    return CongestionLevel.LOW


class TrafficStateStore:
    """Authoritative in-memory state hub for the 24-hour hackathon backend."""

    def __init__(self, topology: CityTopology, mode: DataSourceMode = DataSourceMode.MOCK) -> None:
        self._lock = asyncio.Lock()
        self.started_at_monotonic = time.monotonic()
        self.topology = topology
        self.mode = mode
        self.sim_running = False
        self.sim_step = 0
        self.total_v2v_alerts_sent = 0

        self.intersections: dict[str, IntersectionLiveState] = {}
        self.edge_weights: dict[str, EdgeWeight] = {}
        self.active_emergencies: dict[str, EmergencyAlert] = {}
        self.active_routes: dict[str, EmergencyRoute] = {}
        self.recent_v2v_messages: deque[V2VMessage] = deque(maxlen=100)

        self._initialize_from_topology()

    def _initialize_from_topology(self) -> None:
        now = _utc_now()
        for idx, intersection in enumerate(self.topology.intersections):
            ns_active = idx % 2 == 0
            signal = SignalTiming(
                intersection_id=intersection.intersection_id,
                control_mode=SignalControlMode.ADAPTIVE,
                current_phase_id="NS" if ns_active else "EW",
                phase_colors={
                    Direction.N: SignalColor.GREEN if ns_active else SignalColor.RED,
                    Direction.S: SignalColor.GREEN if ns_active else SignalColor.RED,
                    Direction.E: SignalColor.RED if ns_active else SignalColor.GREEN,
                    Direction.W: SignalColor.RED if ns_active else SignalColor.GREEN,
                },
                remaining_sec=30.0,
                cycle_length_sec=70,
                recommended_phases=[
                    PhaseTiming(
                        phase_id="NS",
                        green_directions=[Direction.N, Direction.S],
                        recommended_green_sec=30,
                    ),
                    PhaseTiming(
                        phase_id="EW",
                        green_directions=[Direction.E, Direction.W],
                        recommended_green_sec=30,
                    ),
                ],
                reason="initial_baseline",
                updated_at=now,
            )
            self.intersections[intersection.intersection_id] = IntersectionLiveState(
                config=intersection,
                approaches={},
                avg_density=0.0,
                congestion_level=CongestionLevel.LOW,
                signal=signal,
                latest_recommendation=None,
            )

        for edge in self.topology.edges:
            self.edge_weights[edge.edge_id] = EdgeWeight(
                edge_id=edge.edge_id,
                from_intersection=edge.from_intersection,
                to_intersection=edge.to_intersection,
                density_score=0.0,
                congestion_level=CongestionLevel.LOW,
                effective_speed_mps=edge.speed_limit_mps,
                travel_time_sec=round(edge.length_m / edge.speed_limit_mps, 2),
                blocked=False,
            )

    @property
    def uptime_sec(self) -> float:
        return round(time.monotonic() - self.started_at_monotonic, 2)

    async def apply_cv_telemetry(
        self,
        payload: TrafficDensity,
        recommendation: AdaptiveTimingRecommendation | None = None,
    ) -> IntersectionLiveState:
        """Store incoming CV density update and recalculate linked edge weights."""
        async with self._lock:
            state = self.intersections.get(payload.intersection_id)
            if state is None:
                raise KeyError(f"Unknown intersection_id: {payload.intersection_id}")

            for approach in payload.approaches:
                state.approaches[approach.direction] = approach
                # Propagate approach density onto the incoming road edge for NetworkX routing
                for cfg_approach in state.config.approaches:
                    if cfg_approach.approach_id == approach.approach_id:
                        edge_weight = self.edge_weights.get(cfg_approach.incoming_edge_id)
                        edge_cfg = next(
                            (e for e in self.topology.edges if e.edge_id == cfg_approach.incoming_edge_id),
                            None,
                        )
                        if edge_weight is not None and edge_cfg is not None:
                            effective_speed = max(
                                2.0,
                                edge_cfg.speed_limit_mps * (1.0 - 0.75 * approach.density_score),
                            )
                            self.edge_weights[edge_cfg.edge_id] = EdgeWeight(
                                edge_id=edge_cfg.edge_id,
                                from_intersection=edge_cfg.from_intersection,
                                to_intersection=edge_cfg.to_intersection,
                                density_score=approach.density_score,
                                congestion_level=approach.congestion_level,
                                effective_speed_mps=round(effective_speed, 2),
                                travel_time_sec=round(edge_cfg.length_m / effective_speed, 2),
                                blocked=edge_weight.blocked,
                            )

            if state.approaches:
                avg_density = sum(a.density_score for a in state.approaches.values()) / len(state.approaches)
            else:
                avg_density = 0.0

            state.avg_density = round(avg_density, 3)
            state.congestion_level = density_to_congestion_level(state.avg_density)
            if recommendation is not None:
                state.latest_recommendation = recommendation
                state.signal.recommended_phases = [
                    PhaseTiming(
                        phase_id="NS",
                        green_directions=[Direction.N, Direction.S],
                        recommended_green_sec=recommendation.recommended_ns_green_sec,
                    ),
                    PhaseTiming(
                        phase_id="EW",
                        green_directions=[Direction.E, Direction.W],
                        recommended_green_sec=recommendation.recommended_ew_green_sec,
                    ),
                ]
                state.signal.updated_at = _utc_now()
            return state.model_copy(deep=True)

    async def upsert_emergency(
        self,
        alert: EmergencyAlert,
        route: EmergencyRoute | None = None,
        v2v_messages: list[V2VMessage] | None = None,
    ) -> list[str]:
        """Update active emergency state, route, V2V log, and apply corridor preemption stubs."""
        async with self._lock:
            if alert.status in (EmergencyStatus.ARRIVED, EmergencyStatus.CLEARED):
                self.active_emergencies.pop(alert.vehicle_id, None)
                self.active_routes.pop(alert.vehicle_id, None)
            else:
                self.active_emergencies[alert.vehicle_id] = alert
                if route is not None:
                    self.active_routes[alert.vehicle_id] = route

            if v2v_messages:
                for msg in v2v_messages:
                    self.recent_v2v_messages.appendleft(msg)
                self.total_v2v_alerts_sent += len(v2v_messages)

            preempted_ids: list[str] = []
            if route is not None:
                for junction in route.upcoming_intersections:
                    if not junction.preemption_required:
                        continue
                    intersection_state = self.intersections.get(junction.intersection_id)
                    if intersection_state is None:
                        continue
                    ns_green = junction.approach_direction in (Direction.N, Direction.S)
                    intersection_state.signal.control_mode = SignalControlMode.PREEMPTED
                    intersection_state.signal.current_phase_id = "NS" if ns_green else "EW"
                    intersection_state.signal.phase_colors = {
                        Direction.N: SignalColor.GREEN if ns_green else SignalColor.RED,
                        Direction.S: SignalColor.GREEN if ns_green else SignalColor.RED,
                        Direction.E: SignalColor.RED if ns_green else SignalColor.GREEN,
                        Direction.W: SignalColor.RED if ns_green else SignalColor.GREEN,
                    }
                    intersection_state.signal.preempted_for_vehicle_id = alert.vehicle_id
                    intersection_state.signal.reason = f"emergency_preemption:{alert.vehicle_id}"
                    intersection_state.signal.updated_at = _utc_now()
                    preempted_ids.append(junction.intersection_id)

            return preempted_ids

    async def clear_emergency(self, vehicle_id: str) -> list[str]:
        """Clear an emergency vehicle and restore affected preempted signals to adaptive mode."""
        async with self._lock:
            self.active_emergencies.pop(vehicle_id, None)
            self.active_routes.pop(vehicle_id, None)
            released: list[str] = []
            for int_id, state in self.intersections.items():
                if state.signal.preempted_for_vehicle_id == vehicle_id:
                    state.signal.control_mode = SignalControlMode.ADAPTIVE
                    state.signal.preempted_for_vehicle_id = None
                    state.signal.reason = "preemption_cleared"
                    state.signal.updated_at = _utc_now()
                    released.append(int_id)
            return released

    async def add_v2v_messages(self, messages: list[V2VMessage]) -> int:
        """Append standalone V2V alerts into the bounded message feed."""
        async with self._lock:
            for msg in messages:
                self.recent_v2v_messages.appendleft(msg)
            self.total_v2v_alerts_sent += len(messages)
            return len(messages)

    async def get_snapshot(self) -> DashboardSnapshot:
        """Produce a deep-copied full snapshot for initial UI hydration."""
        async with self._lock:
            densities = [s.avg_density for s in self.intersections.values()]
            avg_net_density = round(sum(densities) / len(densities), 3) if densities else 0.0
            preempted_count = sum(
                1
                for s in self.intersections.values()
                if s.signal.control_mode == SignalControlMode.PREEMPTED
            )
            metrics = SystemMetrics(
                avg_network_density=avg_net_density,
                avg_wait_time_sec=round(12.0 + avg_net_density * 35.0, 1),
                active_emergency_count=len(self.active_emergencies),
                preempted_intersections=preempted_count,
                total_v2v_alerts_sent=self.total_v2v_alerts_sent,
            )
            return DashboardSnapshot(
                mode=self.mode,
                sim_running=self.sim_running,
                sim_step=self.sim_step,
                topology=self.topology,
                intersections={k: v.model_copy(deep=True) for k, v in self.intersections.items()},
                edge_weights={k: v.model_copy(deep=True) for k, v in self.edge_weights.items()},
                active_emergencies=[e.model_copy(deep=True) for e in self.active_emergencies.values()],
                active_routes={k: v.model_copy(deep=True) for k, v in self.active_routes.items()},
                recent_v2v_messages=[m.model_copy(deep=True) for m in self.recent_v2v_messages],
                metrics=metrics,
            )
