"""Async-safe in-memory traffic, signal, preemption, emergency, and V2V state store."""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
import time
from typing import TYPE_CHECKING

from traffic_contracts import (
    AdaptiveTimingRecommendation,
    CityTopology,
    CongestionLevel,
    DashboardSnapshot,
    DataSourceMode,
    Direction,
    EdgeWeight,
    EdgeWeightUpdateRequest,
    EmergencyAlert,
    EmergencyPriorityRequest,
    EmergencyRoute,
    EmergencyStatus,
    IntersectionLiveState,
    PhaseTiming,
    PreemptionAuditRecord,
    RoadEdgeConfig,
    SignalColor,
    SignalControlMode,
    SignalOverrideRequest,
    SignalTiming,
    SystemMetrics,
    TrafficDensity,
    V2VAction,
    V2VMessage,
    VehicleDetection,
)

from ..services.signal_engine import (
    PriorityCandidate,
    colors_for_phase,
    has_conflicting_non_red,
    phase_for_direction,
)

if TYPE_CHECKING:
    from ..services.emergency_manager import (
        DynamicGraphRouter,
        EmergencyDetector,
        RoutePlanResult,
        V2VEngine,
    )
    from ..services.signal_engine import AdaptiveSignalEngine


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


@dataclass
class _IntersectionSignalRuntime:
    """Internal per-intersection safety transition and preemption queue state."""

    phase_elapsed_sec: float = 0.0
    active_holder: PriorityCandidate | None = None
    queued_candidates: list[PriorityCandidate] = field(default_factory=list)
    stage: str = "normal"
    stage_remaining_sec: float = 0.0
    ped_clearance_remaining_sec: float = 0.0
    adaptive_transition_stage: str = "green"
    active_audit: PreemptionAuditRecord | None = None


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
        self._signal_runtime: dict[str, _IntersectionSignalRuntime] = {}
        self.preemption_audit: deque[PreemptionAuditRecord] = deque(maxlen=100)

        self.edge_weights: dict[str, EdgeWeight] = {}
        self._edge_configs: dict[str, RoadEdgeConfig] = {
            edge.edge_id: edge for edge in topology.edges
        }
        self.active_emergencies: dict[str, EmergencyAlert] = {}
        self.active_routes: dict[str, EmergencyRoute] = {}
        self.route_status: dict[str, dict] = {}
        self.resolved_emergencies: deque[EmergencyAlert] = deque(maxlen=50)
        self._emergency_dedup_index: dict[str, str] = {}
        self._untracked_last_seen: dict[str, tuple[str, datetime]] = {}
        self._active_v2v_by_vehicle: dict[str, list[V2VMessage]] = {}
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
                phase_colors=colors_for_phase("NS" if ns_active else "EW", SignalColor.GREEN),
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
                preemption_stage="normal",
                pedestrian_clearance_remaining_sec=0.0,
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
            self._signal_runtime[intersection.intersection_id] = _IntersectionSignalRuntime()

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

    @staticmethod
    def _phase_green_duration(state: IntersectionLiveState, phase_id: str) -> float:
        for phase in state.signal.recommended_phases:
            if phase.phase_id == phase_id:
                return float(phase.recommended_green_sec)
        return 30.0

    @staticmethod
    def _sync_signal_safety_check(signal: SignalTiming) -> None:
        if has_conflicting_non_red(signal.phase_colors):
            raise RuntimeError(
                f"Safety violation at {signal.intersection_id}: simultaneous conflicting green/yellow!"
            )

    async def apply_cv_telemetry(
        self,
        payload: TrafficDensity,
        signal_engine: "AdaptiveSignalEngine | None" = None,
        recommendation: AdaptiveTimingRecommendation | None = None,
        source_kind: str = "cv_live",
        skip_if_live_cv: bool = False,
    ) -> dict:
        """Store incoming CV density update, compute adaptive timing, and update edge weights."""
        async with self._lock:
            state = self.intersections.get(payload.intersection_id)
            if state is None:
                raise KeyError(f"Unknown intersection_id: {payload.intersection_id}")

            if skip_if_live_cv and state.telemetry_source == "cv_live":
                return {
                    "live_state": state.model_copy(deep=True),
                    "recommendation": (
                        state.latest_recommendation.model_copy(deep=True)
                        if state.latest_recommendation is not None
                        else None
                    ),
                    "mode_changed": False,
                    "source_activated": False,
                    "skipped": True,
                    "updated_edge_weights": {},
                }

            prev_telemetry_source = state.telemetry_source
            prev_source_id = state.last_source_id

            approach_edge_map = {
                cfg.approach_id: cfg.incoming_edge_id for cfg in state.config.approaches
            }
            updated_edge_weights: dict[str, EdgeWeight] = {}

            for approach in payload.approaches:
                state.approaches[approach.direction] = approach.model_copy(deep=True)
                incoming_edge_id = approach_edge_map.get(approach.approach_id)
                if incoming_edge_id is None:
                    continue
                edge_weight = self.edge_weights.get(incoming_edge_id)
                edge_cfg = self._edge_configs.get(incoming_edge_id)
                if edge_weight is not None and edge_cfg is not None:
                    effective_speed = max(
                        2.0,
                        edge_cfg.speed_limit_mps * (1.0 - 0.75 * approach.density_score),
                    )
                    new_weight = EdgeWeight(
                        edge_id=edge_cfg.edge_id,
                        from_intersection=edge_cfg.from_intersection,
                        to_intersection=edge_cfg.to_intersection,
                        density_score=approach.density_score,
                        congestion_level=approach.congestion_level,
                        effective_speed_mps=round(effective_speed, 2),
                        travel_time_sec=round(edge_cfg.length_m / effective_speed, 2),
                        blocked=edge_weight.blocked,
                    )
                    self.edge_weights[edge_cfg.edge_id] = new_weight
                    updated_edge_weights[edge_cfg.edge_id] = new_weight.model_copy(deep=True)

            if state.approaches:
                avg_density = sum(a.density_score for a in state.approaches.values()) / len(state.approaches)
                total_vehicles = sum(a.total_vehicles for a in state.approaches.values())
            else:
                avg_density = 0.0
                total_vehicles = len(payload.detections)

            state.avg_density = round(avg_density, 3)
            state.congestion_level = density_to_congestion_level(state.avg_density)
            state.total_detected_vehicles = total_vehicles
            state.telemetry_source = source_kind
            state.last_source_id = payload.source_id
            state.last_frame_id = payload.frame_id
            state.last_telemetry_at = payload.timestamp
            state.latest_detections = [d.model_copy(deep=True) for d in payload.detections]
            state.latest_emergency_sightings = [
                d.model_copy(deep=True) for d in payload.emergency_sightings
            ]

            mode_changed = False
            if source_kind == "cv_live":
                all_cv_live = all(s.telemetry_source == "cv_live" for s in self.intersections.values())
                target_mode = DataSourceMode.CV_LIVE if all_cv_live else DataSourceMode.HYBRID
                if self.mode == DataSourceMode.MOCK or (
                    self.mode == DataSourceMode.HYBRID and target_mode == DataSourceMode.CV_LIVE
                ):
                    self.mode = target_mode
                    mode_changed = True

            source_activated = (
                prev_telemetry_source != source_kind or prev_source_id != payload.source_id
            )

            computed_rec = recommendation
            is_adaptive = state.signal.control_mode == SignalControlMode.ADAPTIVE
            if signal_engine is not None:
                computed_rec = signal_engine.recommend_from_approaches(
                    intersection_id=payload.intersection_id,
                    approaches=state.approaches.values(),
                    applied=is_adaptive,
                )

            if computed_rec is not None:
                state.latest_recommendation = computed_rec
                if is_adaptive:
                    state.signal.recommended_phases = [
                        PhaseTiming(
                            phase_id="NS",
                            green_directions=[Direction.N, Direction.S],
                            recommended_green_sec=computed_rec.recommended_ns_green_sec,
                        ),
                        PhaseTiming(
                            phase_id="EW",
                            green_directions=[Direction.E, Direction.W],
                            recommended_green_sec=computed_rec.recommended_ew_green_sec,
                        ),
                    ]
                    state.signal.updated_at = _utc_now()

            return {
                "live_state": state.model_copy(deep=True),
                "recommendation": (
                    computed_rec.model_copy(deep=True) if computed_rec is not None else None
                ),
                "mode_changed": mode_changed,
                "source_activated": source_activated,
                "skipped": False,
                "updated_edge_weights": updated_edge_weights,
            }

    def _begin_preemption_for_candidate_locked(
        self,
        state: IntersectionLiveState,
        runtime: _IntersectionSignalRuntime,
        candidate: PriorityCandidate,
        signal_engine: "AdaptiveSignalEngine",
    ) -> str:
        now = _utc_now()
        safety = signal_engine.safety
        runtime.active_holder = candidate

        audit = PreemptionAuditRecord(
            intersection_id=state.config.intersection_id,
            vehicle_id=candidate.vehicle_id,
            alert_id=candidate.alert_id,
            target_approach_id=candidate.approach_id,
            target_phase_id=candidate.target_phase_id,
            priority_level=candidate.priority_level,
            reason=candidate.reason,
            stage="initializing",
            granted_at=now,
            restoration_state="active",
        )
        runtime.active_audit = audit
        self.preemption_audit.appendleft(audit)

        state.signal.control_mode = SignalControlMode.PREEMPTED
        state.signal.preempted_for_vehicle_id = candidate.vehicle_id
        state.signal.target_approach_id = candidate.approach_id
        state.signal.preemption_started_at = now
        state.signal.updated_at = now

        # Case 1: Target phase already has GREEN and is not mid-clearance -> immediate priority green hold
        if (
            state.signal.current_phase_id == candidate.target_phase_id
            and runtime.adaptive_transition_stage == "green"
            and runtime.stage in ("normal", "priority_green")
        ):
            runtime.stage = "priority_green"
            runtime.stage_remaining_sec = safety.preemption_hold_sec
            runtime.ped_clearance_remaining_sec = 0.0
            state.signal.phase_colors = colors_for_phase(candidate.target_phase_id, SignalColor.GREEN)
            state.signal.preemption_stage = "priority_green"
            state.signal.pedestrian_clearance_remaining_sec = 0.0
            state.signal.remaining_sec = round(safety.preemption_hold_sec, 2)
            state.signal.reason = f"emergency_priority_green:{candidate.vehicle_id}:{candidate.approach_id}"
            audit.stage = "priority_green"
            audit.priority_green_at = now
            self._sync_signal_safety_check(state.signal)
            return "priority_green"

        # Case 2: Already mid-yellow or mid-all-red clearing out of conflicting phase
        if runtime.stage == "yellow_clearance" or runtime.adaptive_transition_stage == "yellow":
            runtime.stage = "yellow_clearance"
            if runtime.stage_remaining_sec <= 0:
                runtime.stage_remaining_sec = safety.yellow_sec
            runtime.ped_clearance_remaining_sec = 0.0
            state.signal.phase_colors = colors_for_phase(
                state.signal.current_phase_id, SignalColor.YELLOW
            )
            state.signal.preemption_stage = "yellow_clearance"
            state.signal.pedestrian_clearance_remaining_sec = 0.0
            state.signal.remaining_sec = round(runtime.stage_remaining_sec, 2)
            state.signal.reason = f"preempt_yellow_clearance:{candidate.vehicle_id}:{candidate.approach_id}"
            audit.stage = "yellow_clearance"
            self._sync_signal_safety_check(state.signal)
            return "preempting"

        if runtime.stage == "all_red_clearance" or runtime.adaptive_transition_stage == "all_red":
            runtime.stage = "all_red_clearance"
            if runtime.stage_remaining_sec <= 0:
                runtime.stage_remaining_sec = safety.all_red_sec
            runtime.ped_clearance_remaining_sec = 0.0
            state.signal.phase_colors = colors_for_phase(state.signal.current_phase_id, SignalColor.RED)
            state.signal.preemption_stage = "all_red_clearance"
            state.signal.pedestrian_clearance_remaining_sec = 0.0
            state.signal.remaining_sec = round(runtime.stage_remaining_sec, 2)
            state.signal.reason = f"preempt_all_red_clearance:{candidate.vehicle_id}:{candidate.approach_id}"
            audit.stage = "all_red_clearance"
            self._sync_signal_safety_check(state.signal)
            return "preempting"

        # Case 3: Conflicting phase currently has GREEN -> enforce min_green + pedestrian clearance -> yellow -> all_red
        min_green_rem = max(0.0, safety.min_green_sec - runtime.phase_elapsed_sec)
        ped_rem = max(0.0, safety.pedestrian_clearance_sec)

        state.signal.phase_colors = colors_for_phase(state.signal.current_phase_id, SignalColor.GREEN)
        if min_green_rem > 0.0:
            runtime.stage = "min_green_hold"
            runtime.stage_remaining_sec = min_green_rem
            runtime.ped_clearance_remaining_sec = ped_rem
        elif ped_rem > 0.0:
            runtime.stage = "pedestrian_clearance"
            runtime.stage_remaining_sec = ped_rem
            runtime.ped_clearance_remaining_sec = ped_rem
        else:
            runtime.stage = "yellow_clearance"
            runtime.stage_remaining_sec = safety.yellow_sec
            runtime.ped_clearance_remaining_sec = 0.0
            state.signal.phase_colors = colors_for_phase(
                state.signal.current_phase_id, SignalColor.YELLOW
            )

        state.signal.preemption_stage = runtime.stage
        state.signal.pedestrian_clearance_remaining_sec = round(runtime.ped_clearance_remaining_sec, 2)
        state.signal.remaining_sec = round(runtime.stage_remaining_sec, 2)
        state.signal.reason = f"preempt_{runtime.stage}:{candidate.vehicle_id}:{candidate.approach_id}"
        audit.stage = runtime.stage
        self._sync_signal_safety_check(state.signal)
        return "preempting"

    def _request_preemption_locked(
        self,
        *,
        intersection_id: str,
        approach_id: str | None,
        vehicle_id: str,
        alert_id: str | None,
        priority_level: int,
        confidence: float,
        reason: str,
        signal_engine: "AdaptiveSignalEngine",
        requested_at: datetime | None = None,
    ) -> dict:
        state = self.intersections.get(intersection_id)
        if state is None:
            return {
                "accepted": False,
                "status": "rejected",
                "reason": "unknown_intersection",
                "intersection_id": intersection_id,
                "vehicle_id": vehicle_id,
                "signal_changed": False,
            }

        valid, approach_cfg, val_reason = signal_engine.validate_priority_request(
            state.config, approach_id
        )
        if not valid or approach_cfg is None:
            self.preemption_audit.appendleft(
                PreemptionAuditRecord(
                    intersection_id=intersection_id,
                    vehicle_id=vehicle_id,
                    alert_id=alert_id,
                    target_approach_id=approach_id or "unassigned",
                    target_phase_id="NONE",
                    priority_level=priority_level,
                    reason=val_reason,
                    stage="rejected",
                    granted_at=_utc_now(),
                    restoration_state="rejected",
                )
            )
            return {
                "accepted": False,
                "status": "rejected",
                "reason": val_reason,
                "intersection_id": intersection_id,
                "vehicle_id": vehicle_id,
                "signal_changed": False,
            }

        candidate = PriorityCandidate(
            vehicle_id=vehicle_id,
            alert_id=alert_id,
            intersection_id=intersection_id,
            approach_id=approach_cfg.approach_id,
            target_phase_id=phase_for_direction(approach_cfg.direction),
            priority_level=priority_level,
            confidence=confidence,
            requested_at=requested_at or _utc_now(),
            reason=reason,
        )
        runtime = self._signal_runtime[intersection_id]
        decision = signal_engine.arbitrate_priority(runtime.active_holder, candidate)

        if decision == "duplicate":
            return {
                "accepted": True,
                "status": "duplicate_suppressed",
                "reason": "duplicate_active_preemption",
                "intersection_id": intersection_id,
                "vehicle_id": vehicle_id,
                "target_approach_id": candidate.approach_id,
                "target_phase_id": candidate.target_phase_id,
                "signal_changed": False,
            }

        if decision in ("compatible", "queue"):
            # Suppress duplicate queue entries for the same vehicle
            if any(
                q.vehicle_id == candidate.vehicle_id and q.approach_id == candidate.approach_id
                for q in runtime.queued_candidates
            ):
                return {
                    "accepted": True,
                    "status": "duplicate_suppressed",
                    "reason": "duplicate_queued_preemption",
                    "intersection_id": intersection_id,
                    "vehicle_id": vehicle_id,
                    "target_approach_id": candidate.approach_id,
                    "target_phase_id": candidate.target_phase_id,
                    "signal_changed": False,
                }
            runtime.queued_candidates.append(candidate)
            runtime.queued_candidates.sort(key=signal_engine._rank_key)
            holder_id = runtime.active_holder.vehicle_id if runtime.active_holder else "none"
            return {
                "accepted": True,
                "status": "compatible_joined" if decision == "compatible" else "queued",
                "reason": (
                    f"compatible_phase_active:{holder_id}"
                    if decision == "compatible"
                    else f"queued_behind:{holder_id}"
                ),
                "intersection_id": intersection_id,
                "vehicle_id": vehicle_id,
                "target_approach_id": candidate.approach_id,
                "target_phase_id": candidate.target_phase_id,
                "signal_changed": False,
            }

        if decision == "supersede" and runtime.active_holder is not None:
            previous = runtime.active_holder
            if runtime.active_audit is not None:
                runtime.active_audit.restored_at = _utc_now()
                runtime.active_audit.restoration_state = "superseded"
                runtime.active_audit.stage = "superseded"
            if previous.vehicle_id != candidate.vehicle_id:
                runtime.queued_candidates.append(previous)
                runtime.queued_candidates.sort(key=signal_engine._rank_key)

        stage_status = self._begin_preemption_for_candidate_locked(
            state=state,
            runtime=runtime,
            candidate=candidate,
            signal_engine=signal_engine,
        )
        return {
            "accepted": True,
            "status": stage_status,
            "reason": state.signal.reason,
            "intersection_id": intersection_id,
            "vehicle_id": vehicle_id,
            "target_approach_id": candidate.approach_id,
            "target_phase_id": candidate.target_phase_id,
            "preemption_stage": runtime.stage,
            "signal_changed": True,
        }

    async def request_signal_priority(
        self,
        request_data: EmergencyPriorityRequest,
        signal_engine: "AdaptiveSignalEngine",
    ) -> dict:
        """Public async entrypoint to request safe signal priority for an emergency vehicle."""
        async with self._lock:
            result = self._request_preemption_locked(
                intersection_id=request_data.intersection_id,
                approach_id=request_data.approach_id,
                vehicle_id=request_data.vehicle_id,
                alert_id=request_data.alert_id,
                priority_level=request_data.priority_level,
                confidence=request_data.confidence,
                reason=request_data.reason,
                signal_engine=signal_engine,
            )
            state = self.intersections.get(request_data.intersection_id)
            result["signal"] = state.signal.model_copy(deep=True) if state is not None else None
            return result

    def _restore_adaptive_locked(
        self,
        state: IntersectionLiveState,
        runtime: _IntersectionSignalRuntime,
        vehicle_id: str,
        reason: str,
    ) -> None:
        now = _utc_now()
        if runtime.active_audit is not None and runtime.active_audit.restoration_state == "active":
            runtime.active_audit.restored_at = now
            runtime.active_audit.restoration_state = "restored_adaptive"
            runtime.active_audit.stage = "resolved"

        runtime.active_holder = None
        runtime.active_audit = None
        runtime.stage = "normal"
        runtime.stage_remaining_sec = 0.0
        runtime.ped_clearance_remaining_sec = 0.0
        runtime.adaptive_transition_stage = "green"

        # If intersection was mid-clearance (yellow/all-red) when cancelled, switch safely to opposing green
        # so the cancelled phase does not jump backward from yellow/red straight back to green.
        if state.signal.preemption_stage in ("yellow_clearance", "all_red_clearance"):
            next_phase = "EW" if state.signal.current_phase_id == "NS" else "NS"
            state.signal.current_phase_id = next_phase
            runtime.phase_elapsed_sec = 0.0

        state.signal.phase_colors = colors_for_phase(state.signal.current_phase_id, SignalColor.GREEN)
        state.signal.control_mode = SignalControlMode.ADAPTIVE
        state.signal.preempted_for_vehicle_id = None
        state.signal.target_approach_id = None
        state.signal.preemption_stage = "normal"
        state.signal.pedestrian_clearance_remaining_sec = 0.0
        state.signal.restored_from_preemption_at = now
        state.signal.remaining_sec = max(
            1.0,
            self._phase_green_duration(state, state.signal.current_phase_id) - runtime.phase_elapsed_sec,
        )
        state.signal.reason = reason
        state.signal.updated_at = now

        if state.latest_recommendation is not None:
            rec = state.latest_recommendation.model_copy(update={"applied": True})
            state.latest_recommendation = rec
            state.signal.recommended_phases = [
                PhaseTiming(
                    phase_id="NS",
                    green_directions=[Direction.N, Direction.S],
                    recommended_green_sec=rec.recommended_ns_green_sec,
                ),
                PhaseTiming(
                    phase_id="EW",
                    green_directions=[Direction.E, Direction.W],
                    recommended_green_sec=rec.recommended_ew_green_sec,
                ),
            ]
        self._sync_signal_safety_check(state.signal)

    def _release_preemptions_locked(
        self,
        vehicle_id: str,
        reason: str,
        signal_engine: "AdaptiveSignalEngine | None" = None,
        target_intersections: set[str] | None = None,
    ) -> list[str]:
        released: list[str] = []
        for int_id, state in self.intersections.items():
            if target_intersections is not None and int_id not in target_intersections:
                continue
            runtime = self._signal_runtime[int_id]
            runtime.queued_candidates = [
                q for q in runtime.queued_candidates if q.vehicle_id != vehicle_id
            ]
            if (
                state.signal.preempted_for_vehicle_id == vehicle_id
                or (runtime.active_holder is not None and runtime.active_holder.vehicle_id == vehicle_id)
            ):
                if runtime.queued_candidates and signal_engine is not None:
                    if runtime.active_audit is not None and runtime.active_audit.restoration_state == "active":
                        runtime.active_audit.restored_at = _utc_now()
                        runtime.active_audit.restoration_state = "handed_off_to_queued"
                        runtime.active_audit.stage = "resolved"
                    next_cand = runtime.queued_candidates.pop(0)
                    runtime.active_holder = None
                    self._begin_preemption_for_candidate_locked(
                        state=state,
                        runtime=runtime,
                        candidate=next_cand,
                        signal_engine=signal_engine,
                    )
                else:
                    self._restore_adaptive_locked(
                        state=state,
                        runtime=runtime,
                        vehicle_id=vehicle_id,
                        reason=reason,
                    )
                released.append(int_id)
        return released

    async def advance_signal_transitions(
        self,
        elapsed_sec: float,
        signal_engine: "AdaptiveSignalEngine",
    ) -> list[SignalTiming]:
        """Advance signal phase timers and safety clearance stages by ``elapsed_sec``.

        Returns deep copies of signals whose phase, stage, or colors changed.
        """
        if elapsed_sec <= 0:
            return []

        async with self._lock:
            changed_signals: list[SignalTiming] = []
            safety = signal_engine.safety
            now = _utc_now()

            for int_id, state in self.intersections.items():
                runtime = self._signal_runtime[int_id]
                before_snapshot = (
                    state.signal.control_mode,
                    state.signal.current_phase_id,
                    dict(state.signal.phase_colors),
                    state.signal.preemption_stage,
                )

                remaining_dt = float(elapsed_sec)
                while remaining_dt > 1e-9:
                    if state.signal.control_mode == SignalControlMode.PREEMPTED and runtime.active_holder is not None:
                        holder = runtime.active_holder
                        if runtime.stage == "min_green_hold":
                            step = min(remaining_dt, runtime.stage_remaining_sec)
                            runtime.stage_remaining_sec = max(0.0, runtime.stage_remaining_sec - step)
                            runtime.phase_elapsed_sec += step
                            remaining_dt -= step
                            if runtime.stage_remaining_sec <= 1e-9:
                                if runtime.ped_clearance_remaining_sec > 0.0:
                                    runtime.stage = "pedestrian_clearance"
                                    runtime.stage_remaining_sec = runtime.ped_clearance_remaining_sec
                                else:
                                    runtime.stage = "yellow_clearance"
                                    runtime.stage_remaining_sec = safety.yellow_sec
                                    state.signal.phase_colors = colors_for_phase(
                                        state.signal.current_phase_id, SignalColor.YELLOW
                                    )
                        elif runtime.stage == "pedestrian_clearance":
                            step = min(remaining_dt, runtime.stage_remaining_sec)
                            runtime.stage_remaining_sec = max(0.0, runtime.stage_remaining_sec - step)
                            runtime.ped_clearance_remaining_sec = max(
                                0.0, runtime.ped_clearance_remaining_sec - step
                            )
                            runtime.phase_elapsed_sec += step
                            remaining_dt -= step
                            if runtime.stage_remaining_sec <= 1e-9:
                                runtime.stage = "yellow_clearance"
                                runtime.stage_remaining_sec = safety.yellow_sec
                                state.signal.phase_colors = colors_for_phase(
                                    state.signal.current_phase_id, SignalColor.YELLOW
                                )
                        elif runtime.stage == "yellow_clearance":
                            step = min(remaining_dt, runtime.stage_remaining_sec)
                            runtime.stage_remaining_sec = max(0.0, runtime.stage_remaining_sec - step)
                            remaining_dt -= step
                            if runtime.stage_remaining_sec <= 1e-9:
                                runtime.stage = "all_red_clearance"
                                runtime.stage_remaining_sec = safety.all_red_sec
                                state.signal.phase_colors = colors_for_phase(
                                    state.signal.current_phase_id, SignalColor.RED
                                )
                        elif runtime.stage == "all_red_clearance":
                            step = min(remaining_dt, runtime.stage_remaining_sec)
                            runtime.stage_remaining_sec = max(0.0, runtime.stage_remaining_sec - step)
                            remaining_dt -= step
                            if runtime.stage_remaining_sec <= 1e-9:
                                runtime.stage = "priority_green"
                                runtime.phase_elapsed_sec = 0.0
                                runtime.stage_remaining_sec = safety.preemption_hold_sec
                                state.signal.current_phase_id = holder.target_phase_id
                                state.signal.phase_colors = colors_for_phase(
                                    holder.target_phase_id, SignalColor.GREEN
                                )
                                if runtime.active_audit is not None:
                                    runtime.active_audit.priority_green_at = now
                        elif runtime.stage == "priority_green":
                            runtime.phase_elapsed_sec += remaining_dt
                            runtime.stage_remaining_sec = max(
                                1.0, runtime.stage_remaining_sec - remaining_dt
                            )
                            remaining_dt = 0.0
                        else:
                            remaining_dt = 0.0

                        state.signal.preemption_stage = runtime.stage
                        state.signal.pedestrian_clearance_remaining_sec = round(
                            runtime.ped_clearance_remaining_sec, 2
                        )
                        state.signal.remaining_sec = round(runtime.stage_remaining_sec, 2)
                        if runtime.stage == "priority_green":
                            state.signal.reason = (
                                f"emergency_priority_green:{holder.vehicle_id}:{holder.approach_id}"
                            )
                        else:
                            state.signal.reason = (
                                f"preempt_{runtime.stage}:{holder.vehicle_id}:{holder.approach_id}"
                            )
                        state.signal.updated_at = now
                        if runtime.active_audit is not None:
                            runtime.active_audit.stage = runtime.stage

                    elif state.signal.control_mode == SignalControlMode.ADAPTIVE:
                        if runtime.adaptive_transition_stage == "green":
                            step = min(remaining_dt, state.signal.remaining_sec)
                            state.signal.remaining_sec = round(
                                max(0.0, state.signal.remaining_sec - step), 2
                            )
                            runtime.phase_elapsed_sec += step
                            remaining_dt -= step
                            if state.signal.remaining_sec <= 1e-9:
                                runtime.adaptive_transition_stage = "yellow"
                                state.signal.phase_colors = colors_for_phase(
                                    state.signal.current_phase_id, SignalColor.YELLOW
                                )
                                state.signal.remaining_sec = round(safety.yellow_sec, 2)
                                state.signal.reason = "adaptive_yellow_clearance"
                        elif runtime.adaptive_transition_stage == "yellow":
                            step = min(remaining_dt, state.signal.remaining_sec)
                            state.signal.remaining_sec = round(
                                max(0.0, state.signal.remaining_sec - step), 2
                            )
                            remaining_dt -= step
                            if state.signal.remaining_sec <= 1e-9:
                                runtime.adaptive_transition_stage = "all_red"
                                state.signal.phase_colors = colors_for_phase(
                                    state.signal.current_phase_id, SignalColor.RED
                                )
                                state.signal.remaining_sec = round(safety.all_red_sec, 2)
                                state.signal.reason = "adaptive_all_red_clearance"
                        elif runtime.adaptive_transition_stage == "all_red":
                            step = min(remaining_dt, state.signal.remaining_sec)
                            state.signal.remaining_sec = round(
                                max(0.0, state.signal.remaining_sec - step), 2
                            )
                            remaining_dt -= step
                            if state.signal.remaining_sec <= 1e-9:
                                next_phase = "EW" if state.signal.current_phase_id == "NS" else "NS"
                                runtime.adaptive_transition_stage = "green"
                                runtime.phase_elapsed_sec = 0.0
                                state.signal.current_phase_id = next_phase
                                state.signal.phase_colors = colors_for_phase(
                                    next_phase, SignalColor.GREEN
                                )
                                state.signal.remaining_sec = round(
                                    self._phase_green_duration(state, next_phase), 2
                                )
                                state.signal.reason = "adaptive_cycle"
                        state.signal.updated_at = now
                    else:
                        remaining_dt = 0.0

                self._sync_signal_safety_check(state.signal)
                after_snapshot = (
                    state.signal.control_mode,
                    state.signal.current_phase_id,
                    dict(state.signal.phase_colors),
                    state.signal.preemption_stage,
                )
                if after_snapshot != before_snapshot:
                    changed_signals.append(state.signal.model_copy(deep=True))

            return changed_signals

    async def get_preemption_status(self) -> dict:
        """Return active preemptions, queued competing emergencies, and audit log."""
        async with self._lock:
            active_preemptions = {}
            queued = {}
            for int_id, rt in self._signal_runtime.items():
                if rt.active_holder is not None:
                    active_preemptions[int_id] = {
                        "vehicle_id": rt.active_holder.vehicle_id,
                        "alert_id": rt.active_holder.alert_id,
                        "approach_id": rt.active_holder.approach_id,
                        "target_phase_id": rt.active_holder.target_phase_id,
                        "priority_level": rt.active_holder.priority_level,
                        "stage": rt.stage,
                        "remaining_sec": round(rt.stage_remaining_sec, 2),
                        "pedestrian_clearance_remaining_sec": round(
                            rt.ped_clearance_remaining_sec, 2
                        ),
                    }
                if rt.queued_candidates:
                    queued[int_id] = [
                        {
                            "vehicle_id": q.vehicle_id,
                            "approach_id": q.approach_id,
                            "target_phase_id": q.target_phase_id,
                            "priority_level": q.priority_level,
                        }
                        for q in rt.queued_candidates
                    ]
            return {
                "active_preemptions": active_preemptions,
                "queued_requests": queued,
                "audit_log": [a.model_dump(mode="json") for a in self.preemption_audit],
            }

    async def apply_signal_override(
        self,
        intersection_id: str,
        override: SignalOverrideRequest,
    ) -> SignalTiming:
        """Apply an operator or preemption override atomically under store lock."""
        async with self._lock:
            state = self.intersections.get(intersection_id)
            if state is None:
                raise KeyError(f"Unknown intersection_id: {intersection_id}")

            runtime = self._signal_runtime[intersection_id]
            state.signal.control_mode = override.mode
            state.signal.reason = override.reason
            state.signal.updated_at = _utc_now()
            if override.mode != SignalControlMode.PREEMPTED:
                if runtime.active_audit is not None and runtime.active_audit.restoration_state == "active":
                    runtime.active_audit.restored_at = _utc_now()
                    runtime.active_audit.restoration_state = f"overridden_{override.mode.value}"
                    runtime.active_audit.stage = "overridden"
                runtime.active_holder = None
                runtime.active_audit = None
                runtime.stage = "normal"
                runtime.stage_remaining_sec = 0.0
                runtime.ped_clearance_remaining_sec = 0.0
                state.signal.preempted_for_vehicle_id = None
                state.signal.target_approach_id = None
                state.signal.preemption_stage = "normal"
                state.signal.pedestrian_clearance_remaining_sec = 0.0

            if override.force_green_direction is not None:
                ns_green = override.force_green_direction in (Direction.N, Direction.S)
                phase_id = "NS" if ns_green else "EW"
                state.signal.current_phase_id = phase_id
                state.signal.phase_colors = colors_for_phase(phase_id, SignalColor.GREEN)
                runtime.phase_elapsed_sec = 0.0
                runtime.adaptive_transition_stage = "green"
            if override.duration_sec is not None:
                state.signal.remaining_sec = float(override.duration_sec)

            self._sync_signal_safety_check(state.signal)
            return state.signal.model_copy(deep=True)

    def _find_active_vehicle_id(self, identifier: str) -> str | None:
        if identifier in self.active_emergencies:
            return identifier
        for vid, alert in self.active_emergencies.items():
            if alert.alert_id == identifier:
                return vid
        return None

    def _cleanup_dedup_for_vehicle(self, vehicle_id: str) -> None:
        stale_keys = [k for k, v in self._emergency_dedup_index.items() if v == vehicle_id]
        for key in stale_keys:
            self._emergency_dedup_index.pop(key, None)
        stale_untracked = [k for k, (v, _) in self._untracked_last_seen.items() if v == vehicle_id]
        for key in stale_untracked:
            self._untracked_last_seen.pop(key, None)

    async def ingest_cv_emergency_sightings(
        self,
        *,
        intersection_id: str,
        source_id: str,
        frame_id: int,
        timestamp: datetime,
        sightings: list[VehicleDetection],
        emergency_detector: "EmergencyDetector",
    ) -> dict:
        """Validate, deduplicate, and persist CV emergency vehicle sightings."""
        from ..services.emergency_manager import normalize_utc

        async with self._lock:
            created_alerts: list[EmergencyAlert] = []
            updated_alerts: list[EmergencyAlert] = []
            broadcast_alerts: list[EmergencyAlert] = []
            ignored_sightings: list[dict] = []
            duplicates_suppressed = 0
            now = _utc_now()
            sighting_ts = normalize_utc(timestamp)

            for det in sightings:
                validation = emergency_detector.validate_sighting(
                    intersection_id=intersection_id,
                    source_id=source_id,
                    detection=det,
                    timestamp=sighting_ts,
                    now=now,
                )
                if not validation.valid:
                    ignored_sightings.append(
                        {
                            "track_id": det.track_id,
                            "vehicle_class": det.vehicle_class.value,
                            "confidence": det.confidence,
                            "reason": validation.reason,
                        }
                    )
                    continue

                dedup_key = emergency_detector.build_dedup_key(
                    source_id=source_id,
                    intersection_id=intersection_id,
                    detection=det,
                    resolved_approach_id=validation.approach_id,
                )

                existing_vid: str | None = None
                if det.track_id is not None:
                    candidate_vid = self._emergency_dedup_index.get(dedup_key)
                    if candidate_vid and candidate_vid in self.active_emergencies:
                        existing_vid = candidate_vid
                else:
                    untracked_entry = self._untracked_last_seen.get(dedup_key)
                    if untracked_entry is not None:
                        cand_vid, prev_ts = untracked_entry
                        if (
                            cand_vid in self.active_emergencies
                            and (sighting_ts - prev_ts).total_seconds()
                            <= emergency_detector.untracked_cooldown_sec
                        ):
                            existing_vid = cand_vid

                if existing_vid is not None:
                    existing = self.active_emergencies[existing_vid]
                    approach_changed = (
                        validation.approach_id is not None
                        and validation.approach_id != existing.approach_id
                    )
                    existing.confidence = max(
                        existing.confidence or 0.0,
                        round(float(det.confidence), 4),
                    )
                    existing.timestamp = sighting_ts
                    existing.frame_id = frame_id
                    if validation.approach_id is not None:
                        existing.approach_id = validation.approach_id
                        existing.current_edge_id = validation.incoming_edge_id
                    if validation.target_edge_ids:
                        existing.target_edge_ids = list(validation.target_edge_ids)

                    if det.track_id is None:
                        self._untracked_last_seen[dedup_key] = (existing_vid, sighting_ts)

                    duplicates_suppressed += 1
                    copied = existing.model_copy(deep=True)
                    updated_alerts.append(copied)
                    if approach_changed:
                        broadcast_alerts.append(copied)
                else:
                    new_alert = emergency_detector.build_alert_from_sighting(
                        intersection_id=intersection_id,
                        source_id=source_id,
                        frame_id=frame_id,
                        timestamp=sighting_ts,
                        detection=det,
                        validation=validation,
                    )
                    self.active_emergencies[new_alert.vehicle_id] = new_alert
                    if det.track_id is not None:
                        self._emergency_dedup_index[dedup_key] = new_alert.vehicle_id
                    else:
                        self._untracked_last_seen[dedup_key] = (new_alert.vehicle_id, sighting_ts)
                    copied = new_alert.model_copy(deep=True)
                    created_alerts.append(copied)
                    broadcast_alerts.append(copied)

            return {
                "created_alerts": created_alerts,
                "updated_alerts": updated_alerts,
                "broadcast_alerts": broadcast_alerts,
                "ignored_sightings": ignored_sightings,
                "duplicates_suppressed": duplicates_suppressed,
                "active_emergency_ids": list(self.active_emergencies.keys()),
            }

    def _collect_simulated_vehicles_locked(
        self,
        edge_ids: tuple[str, ...] | list[str],
    ) -> dict[str, list[str]]:
        """Gather simulated non-emergency vehicle identifiers per edge from latest CV tracks."""
        edge_set = set(edge_ids)
        if not edge_set:
            return {}
        by_edge: dict[str, list[str]] = {}
        for int_id, state in self.intersections.items():
            approach_to_edge = {
                cfg.approach_id: cfg.incoming_edge_id
                for cfg in state.config.approaches
                if cfg.incoming_edge_id in edge_set
            }
            if not approach_to_edge:
                continue
            for det in state.latest_detections:
                if det.is_emergency:
                    continue
                edge_id = approach_to_edge.get(det.approach_id)
                if edge_id is None:
                    continue
                if det.track_id is not None:
                    sim_id = f"SIM-{int_id}-T{det.track_id}"
                else:
                    sim_id = f"SIM-{int_id}-{det.vehicle_class.value}"
                entries = by_edge.setdefault(edge_id, [])
                if sim_id not in entries:
                    entries.append(sim_id)
        return by_edge

    def _record_v2v_messages_locked(
        self,
        vehicle_id: str,
        messages: list[V2VMessage],
    ) -> None:
        if not messages:
            return
        for msg in messages:
            if msg.message_type == "cancellation" or msg.action == V2VAction.CORRIDOR_CLEARED:
                prior_active = self._active_v2v_by_vehicle.pop(vehicle_id, [])
                for item in prior_active:
                    item.status = "cancelled"
                for recent in self.recent_v2v_messages:
                    if recent.sender_vehicle_id == vehicle_id and recent.status == "active":
                        recent.status = "cancelled"
            else:
                self._active_v2v_by_vehicle.setdefault(vehicle_id, []).append(msg)
            self.recent_v2v_messages.appendleft(msg)
        self.total_v2v_alerts_sent += len(messages)

    def _generate_and_store_v2v_locked(
        self,
        alert: EmergencyAlert,
        route: EmergencyRoute | None,
        v2v_engine: "V2VEngine | None",
        *,
        force: bool = False,
    ) -> list[V2VMessage]:
        if v2v_engine is None:
            return []
        targets = v2v_engine.identify_affected_targets(alert, route=route)
        sim_vehicles = self._collect_simulated_vehicles_locked(targets.warning_edges)
        msgs = v2v_engine.generate_alerts(
            alert=alert,
            route=route,
            simulated_vehicles_by_edge=sim_vehicles,
            force=force,
        )
        self._record_v2v_messages_locked(alert.vehicle_id, msgs)
        return [m.model_copy(deep=True) for m in msgs]

    def _cancel_v2v_for_vehicle_locked(
        self,
        alert: EmergencyAlert,
        *,
        prior_route: EmergencyRoute | None,
        v2v_engine: "V2VEngine | None",
    ) -> list[V2VMessage]:
        prior_active = self._active_v2v_by_vehicle.get(alert.vehicle_id, [])
        had_active = len(prior_active) > 0
        for item in prior_active:
            item.status = "cancelled"
        for recent in self.recent_v2v_messages:
            if recent.sender_vehicle_id == alert.vehicle_id and recent.status == "active":
                recent.status = "cancelled"

        if v2v_engine is None:
            self._active_v2v_by_vehicle.pop(alert.vehicle_id, None)
            return []

        cancellation_msgs = v2v_engine.generate_cancellation_alerts(
            alert=alert,
            route=prior_route,
            force=had_active,
        )
        if cancellation_msgs:
            self._record_v2v_messages_locked(alert.vehicle_id, cancellation_msgs)
        else:
            self._active_v2v_by_vehicle.pop(alert.vehicle_id, None)
        return [m.model_copy(deep=True) for m in cancellation_msgs]

    def _apply_corridor_preemption_locked(
        self,
        *,
        alert: EmergencyAlert,
        route: EmergencyRoute | None,
        signal_engine: "AdaptiveSignalEngine | None",
        previous_route: EmergencyRoute | None = None,
    ) -> tuple[list[str], list[str], list[dict]]:
        preempted_ids: list[str] = []
        released_ids: list[str] = []
        preemption_results: list[dict] = []
        if signal_engine is None or alert.status not in (
            EmergencyStatus.DISPATCHED,
            EmergencyStatus.EN_ROUTE,
        ):
            return preempted_ids, released_ids, preemption_results

        if route is not None:
            new_junction_ids = {
                j.intersection_id for j in route.upcoming_intersections if j.preemption_required
            }
            if previous_route is not None:
                abandoned = {
                    j.intersection_id
                    for j in previous_route.upcoming_intersections
                    if j.preemption_required
                } - new_junction_ids
                if alert.intersection_id:
                    abandoned.discard(alert.intersection_id)
                if abandoned:
                    released_ids.extend(
                        self._release_preemptions_locked(
                            alert.vehicle_id,
                            reason=f"rerouted_corridor_released:{alert.vehicle_id}",
                            signal_engine=signal_engine,
                            target_intersections=abandoned,
                        )
                    )

            for junction in route.upcoming_intersections:
                if not junction.preemption_required:
                    continue
                int_state = self.intersections.get(junction.intersection_id)
                if int_state is None:
                    continue
                matched_app = next(
                    (
                        a.approach_id
                        for a in int_state.config.approaches
                        if a.direction == junction.approach_direction
                    ),
                    None,
                )
                res = self._request_preemption_locked(
                    intersection_id=junction.intersection_id,
                    approach_id=matched_app,
                    vehicle_id=alert.vehicle_id,
                    alert_id=alert.alert_id,
                    priority_level=alert.priority_level,
                    confidence=alert.confidence or 1.0,
                    reason=f"corridor_preemption:{alert.vehicle_id}",
                    signal_engine=signal_engine,
                    requested_at=alert.timestamp,
                )
                preemption_results.append(res)
                if res.get("signal_changed"):
                    preempted_ids.append(junction.intersection_id)
            return preempted_ids, released_ids, preemption_results

        target_int = alert.intersection_id or alert.origin_node
        if target_int and alert.approach_id:
            res = self._request_preemption_locked(
                intersection_id=target_int,
                approach_id=alert.approach_id,
                vehicle_id=alert.vehicle_id,
                alert_id=alert.alert_id,
                priority_level=alert.priority_level,
                confidence=alert.confidence or 1.0,
                reason=f"emergency_en_route:{alert.vehicle_id}",
                signal_engine=signal_engine,
                requested_at=alert.timestamp,
            )
            preemption_results.append(res)
            if res.get("signal_changed"):
                preempted_ids.append(target_int)
        return preempted_ids, released_ids, preemption_results

    def _plan_and_store_route_locked(
        self,
        *,
        alert: EmergencyAlert,
        graph_router: "DynamicGraphRouter",
        origin_node: str | None = None,
        destination_node: str | None = None,
        speed_mps: float | None = None,
        recalculation_reason: str | None = None,
        recalculation_count: int = 0,
    ) -> "RoutePlanResult":
        origin_loc = (
            origin_node
            or alert.approach_id
            or alert.intersection_id
            or alert.origin_node
        )
        dest_loc = destination_node or alert.destination_node
        effective_speed = speed_mps if speed_mps is not None else (alert.speed_mps or 16.0)
        plan = graph_router.plan_route(
            vehicle_id=alert.vehicle_id,
            origin_node=origin_loc,
            destination_node=dest_loc,
            edge_weights=self.edge_weights,
            speed_mps=effective_speed,
            origin_approach_id=alert.approach_id if origin_node is None else None,
            recalculation_reason=recalculation_reason,
            recalculation_count=recalculation_count,
        )
        if plan.reachable and plan.route is not None:
            self.active_routes[alert.vehicle_id] = plan.route
            self.route_status[alert.vehicle_id] = {
                "reachable": True,
                "reason": recalculation_reason or "route_computed",
                "detail": None,
                "origin_node": plan.resolved_origin_node,
                "destination_node": plan.resolved_destination_node,
                "total_cost_sec": plan.total_cost_sec,
                "avoided_blocked_edges": list(plan.avoided_blocked_edges),
                "updated_at": plan.route.computed_at.isoformat(),
            }
        else:
            self.active_routes.pop(alert.vehicle_id, None)
            self.route_status[alert.vehicle_id] = {
                "reachable": False,
                "reason": plan.reason,
                "detail": plan.detail,
                "origin_node": plan.resolved_origin_node,
                "destination_node": plan.resolved_destination_node,
                "total_cost_sec": None,
                "avoided_blocked_edges": list(plan.avoided_blocked_edges),
                "updated_at": _utc_now().isoformat(),
            }
        return plan

    async def update_edge_weight(
        self,
        edge_id: str,
        update: EdgeWeightUpdateRequest,
    ) -> EdgeWeight:
        """Apply congestion or closure updates to an edge weight in simulation."""
        async with self._lock:
            current = self.edge_weights.get(edge_id)
            edge_cfg = self._edge_configs.get(edge_id)
            if current is None or edge_cfg is None:
                raise KeyError(f"Unknown edge_id: {edge_id}")

            density = (
                update.density_score
                if update.density_score is not None
                else current.density_score
            )
            if update.effective_speed_mps is not None:
                eff_speed = update.effective_speed_mps
            elif update.density_score is not None:
                eff_speed = max(2.0, edge_cfg.speed_limit_mps * (1.0 - 0.75 * density))
            else:
                eff_speed = current.effective_speed_mps

            new_weight = EdgeWeight(
                edge_id=edge_cfg.edge_id,
                from_intersection=edge_cfg.from_intersection,
                to_intersection=edge_cfg.to_intersection,
                density_score=density,
                congestion_level=density_to_congestion_level(density),
                effective_speed_mps=round(eff_speed, 2),
                travel_time_sec=round(edge_cfg.length_m / eff_speed, 2),
                blocked=current.blocked if update.blocked is None else update.blocked,
            )
            self.edge_weights[edge_id] = new_weight
            return new_weight.model_copy(deep=True)

    async def dispatch_emergency_with_guidance(
        self,
        alert: EmergencyAlert,
        *,
        signal_engine: "AdaptiveSignalEngine | None" = None,
        graph_router: "DynamicGraphRouter | None" = None,
        v2v_engine: "V2VEngine | None" = None,
    ) -> dict:
        """Register an emergency dispatch, plan its initial route, generate V2V, and preempt corridor."""
        async with self._lock:
            stored_alert = alert.model_copy(deep=True)
            self.active_emergencies[stored_alert.vehicle_id] = stored_alert

            plan_result: RoutePlanResult | None = None
            route: EmergencyRoute | None = None
            if graph_router is not None and stored_alert.destination_node != "PENDING":
                plan_result = self._plan_and_store_route_locked(
                    alert=stored_alert,
                    graph_router=graph_router,
                    origin_node=stored_alert.origin_node,
                    destination_node=stored_alert.destination_node,
                    speed_mps=stored_alert.speed_mps,
                    recalculation_reason="initial_dispatch",
                    recalculation_count=0,
                )
                route = plan_result.route.model_copy(deep=True) if plan_result.route else None

            preempted_ids, released_ids, preemption_results = (
                self._apply_corridor_preemption_locked(
                    alert=stored_alert,
                    route=route,
                    signal_engine=signal_engine,
                )
            )
            v2v_messages = self._generate_and_store_v2v_locked(
                stored_alert,
                route,
                v2v_engine,
            )
            return {
                "alert": stored_alert.model_copy(deep=True),
                "route": route,
                "plan_result": plan_result,
                "v2v_messages": v2v_messages,
                "preempted_intersections": preempted_ids,
                "released_intersections": released_ids,
                "preemption_results": preemption_results,
            }

    async def compute_and_apply_route(
        self,
        identifier: str,
        *,
        graph_router: "DynamicGraphRouter",
        v2v_engine: "V2VEngine | None" = None,
        signal_engine: "AdaptiveSignalEngine | None" = None,
        origin_node: str | None = None,
        destination_node: str | None = None,
        speed_mps: float | None = None,
        force: bool = False,
        reason: str | None = None,
    ) -> dict | None:
        """Compute or refresh congestion-aware route guidance for an active emergency."""
        async with self._lock:
            vid = self._find_active_vehicle_id(identifier)
            if vid is None:
                return None

            alert = self.active_emergencies[vid]
            if origin_node is not None:
                resolved_origin, resolved_app = graph_router.resolve_location(origin_node)
                if resolved_origin is None:
                    return {
                        "found": True,
                        "reachable": False,
                        "reason": "invalid_origin",
                        "detail": f"Origin location '{origin_node}' is invalid.",
                        "alert": alert.model_copy(deep=True),
                        "route": None,
                        "route_changed": False,
                        "v2v_messages": [],
                        "changed_intersections": [],
                    }
                alert.intersection_id = resolved_origin
                alert.origin_node = resolved_origin
                if resolved_app is not None:
                    alert.approach_id = resolved_app

            if destination_node is not None:
                resolved_dest, _ = graph_router.resolve_location(destination_node)
                if resolved_dest is None:
                    return {
                        "found": True,
                        "reachable": False,
                        "reason": "invalid_destination",
                        "detail": f"Destination location '{destination_node}' is invalid.",
                        "alert": alert.model_copy(deep=True),
                        "route": None,
                        "route_changed": False,
                        "v2v_messages": [],
                        "changed_intersections": [],
                    }
                destination_changed = resolved_dest != alert.destination_node
                alert.destination_node = resolved_dest
            else:
                destination_changed = False

            if speed_mps is not None:
                alert.speed_mps = speed_mps

            existing_route = self.active_routes.get(vid)
            eff_origin = alert.approach_id or alert.intersection_id or alert.origin_node
            eff_dest = alert.destination_node

            if (
                existing_route is not None
                and not force
                and not destination_changed
                and origin_node is None
                and eff_dest != "PENDING"
            ):
                decision = graph_router.should_recalculate(
                    existing_route,
                    origin_node=eff_origin,
                    destination_node=eff_dest,
                    edge_weights=self.edge_weights,
                    speed_mps=alert.speed_mps or 16.0,
                    origin_approach_id=alert.approach_id,
                )
                if not decision.should_recalculate:
                    return {
                        "found": True,
                        "reachable": True,
                        "reason": decision.reason,
                        "detail": None,
                        "alert": alert.model_copy(deep=True),
                        "route": existing_route.model_copy(deep=True),
                        "route_changed": False,
                        "v2v_messages": [],
                        "changed_intersections": [],
                    }

            recalc_count = (existing_route.recalculation_count + 1) if existing_route else 0
            recalc_reason = reason or ("rerouted" if existing_route else "initial_route")
            plan = self._plan_and_store_route_locked(
                alert=alert,
                graph_router=graph_router,
                origin_node=eff_origin,
                destination_node=eff_dest,
                speed_mps=alert.speed_mps,
                recalculation_reason=recalc_reason,
                recalculation_count=recalc_count,
            )
            if not plan.reachable or plan.route is None:
                released_ids: list[str] = []
                if existing_route is not None and signal_engine is not None:
                    abandoned = {
                        j.intersection_id
                        for j in existing_route.upcoming_intersections
                        if j.preemption_required
                    }
                    if alert.intersection_id:
                        abandoned.discard(alert.intersection_id)
                    if abandoned:
                        released_ids = self._release_preemptions_locked(
                            vid,
                            reason=f"route_unreachable:{vid}",
                            signal_engine=signal_engine,
                            target_intersections=abandoned,
                        )
                return {
                    "found": True,
                    "reachable": False,
                    "reason": plan.reason,
                    "detail": plan.detail,
                    "alert": alert.model_copy(deep=True),
                    "route": None,
                    "route_changed": existing_route is not None,
                    "v2v_messages": [],
                    "changed_intersections": released_ids,
                }

            preempted_ids, released_ids, _ = self._apply_corridor_preemption_locked(
                alert=alert,
                route=plan.route,
                signal_engine=signal_engine,
                previous_route=existing_route,
            )
            v2v_messages = self._generate_and_store_v2v_locked(
                alert,
                plan.route,
                v2v_engine,
            )
            changed_ints = list(dict.fromkeys([*preempted_ids, *released_ids]))
            return {
                "found": True,
                "reachable": True,
                "reason": plan.route.recalculation_reason,
                "detail": None,
                "alert": alert.model_copy(deep=True),
                "route": plan.route.model_copy(deep=True),
                "route_changed": True,
                "v2v_messages": v2v_messages,
                "changed_intersections": changed_ints,
            }

    async def recalculate_active_routes(
        self,
        *,
        graph_router: "DynamicGraphRouter",
        v2v_engine: "V2VEngine | None" = None,
        signal_engine: "AdaptiveSignalEngine | None" = None,
        reason: str = "congestion_update",
    ) -> dict:
        """Re-evaluate active routed emergencies after meaningful congestion or blockage changes."""
        async with self._lock:
            updated_routes: list[EmergencyRoute] = []
            v2v_messages: list[V2VMessage] = []
            changed_intersections: list[str] = []
            unreachable_alerts: list[dict] = []

            for vid, alert in list(self.active_emergencies.items()):
                if alert.status not in (EmergencyStatus.DISPATCHED, EmergencyStatus.EN_ROUTE):
                    continue
                if not alert.destination_node or alert.destination_node == "PENDING":
                    continue
                current_route = self.active_routes.get(vid)
                if current_route is None:
                    continue

                eff_origin = alert.approach_id or alert.intersection_id or alert.origin_node
                decision = graph_router.should_recalculate(
                    current_route,
                    origin_node=eff_origin,
                    destination_node=alert.destination_node,
                    edge_weights=self.edge_weights,
                    speed_mps=alert.speed_mps or 16.0,
                    origin_approach_id=alert.approach_id,
                )
                if not decision.should_recalculate:
                    continue

                candidate = decision.candidate_result
                if candidate is None or not candidate.reachable or candidate.route is None:
                    self.active_routes.pop(vid, None)
                    self.route_status[vid] = {
                        "reachable": False,
                        "reason": candidate.reason if candidate else "unreachable_destination",
                        "detail": candidate.detail if candidate else None,
                        "origin_node": eff_origin,
                        "destination_node": alert.destination_node,
                        "total_cost_sec": None,
                        "avoided_blocked_edges": (
                            list(candidate.avoided_blocked_edges) if candidate else []
                        ),
                        "updated_at": _utc_now().isoformat(),
                    }
                    unreachable_alerts.append(
                        {"vehicle_id": vid, "alert_id": alert.alert_id, **self.route_status[vid]}
                    )
                    continue

                new_route = candidate.route
                new_route.recalculation_reason = f"{reason}:{decision.reason}"
                self.active_routes[vid] = new_route
                self.route_status[vid] = {
                    "reachable": True,
                    "reason": new_route.recalculation_reason,
                    "detail": None,
                    "origin_node": candidate.resolved_origin_node,
                    "destination_node": candidate.resolved_destination_node,
                    "total_cost_sec": candidate.total_cost_sec,
                    "avoided_blocked_edges": list(candidate.avoided_blocked_edges),
                    "updated_at": new_route.computed_at.isoformat(),
                }
                updated_routes.append(new_route.model_copy(deep=True))

                preempted_ids, released_ids, _ = self._apply_corridor_preemption_locked(
                    alert=alert,
                    route=new_route,
                    signal_engine=signal_engine,
                    previous_route=current_route,
                )
                for cid in (*preempted_ids, *released_ids):
                    if cid not in changed_intersections:
                        changed_intersections.append(cid)

                v2v_messages.extend(
                    self._generate_and_store_v2v_locked(alert, new_route, v2v_engine)
                )

            return {
                "updated_routes": updated_routes,
                "v2v_messages": v2v_messages,
                "changed_intersections": changed_intersections,
                "unreachable_alerts": unreachable_alerts,
            }

    async def get_emergency_route_info(self, identifier: str) -> dict | None:
        """Fetch current route and guidance metadata for an active emergency."""
        async with self._lock:
            vid = self._find_active_vehicle_id(identifier)
            if vid is None:
                return None
            alert = self.active_emergencies[vid]
            route = self.active_routes.get(vid)
            status_info = self.route_status.get(vid, {})
            return {
                "vehicle_id": vid,
                "alert_id": alert.alert_id,
                "origin_node": alert.origin_node,
                "destination_node": alert.destination_node,
                "has_route": route is not None,
                "reachable": status_info.get("reachable", route is not None),
                "reason": status_info.get("reason"),
                "detail": status_info.get("detail"),
                "total_cost_sec": (
                    route.total_cost_sec if route is not None else status_info.get("total_cost_sec")
                ),
                "avoided_blocked_edges": (
                    list(route.avoided_blocked_edges)
                    if route is not None
                    else status_info.get("avoided_blocked_edges", [])
                ),
                "route": route.model_copy(deep=True) if route is not None else None,
            }

    async def get_v2v_status(self, limit: int = 50) -> dict:
        """Return software-simulated V2V status summary, active instructions, and history."""
        async with self._lock:
            active_by_vehicle: dict[str, dict] = {}
            active_instruction_count = 0
            for vid, msgs in self._active_v2v_by_vehicle.items():
                active_msgs = [m for m in msgs if m.status == "active"]
                if not active_msgs:
                    continue
                active_instruction_count += len(active_msgs)
                target_edges: list[str] = []
                target_ints: list[str] = []
                for msg in active_msgs:
                    for eid in msg.target_edge_ids:
                        if eid not in target_edges:
                            target_edges.append(eid)
                    for iid in msg.target_intersection_ids:
                        if iid not in target_ints:
                            target_ints.append(iid)
                active_by_vehicle[vid] = {
                    "vehicle_id": vid,
                    "alert_id": active_msgs[-1].alert_id,
                    "target_edge_ids": target_edges,
                    "target_intersection_ids": target_ints,
                    "messages": [m.model_copy(deep=True) for m in active_msgs],
                }
            return {
                "simulation_only": True,
                "hardware_radio": False,
                "active_vehicle_count": len(active_by_vehicle),
                "active_instruction_count": active_instruction_count,
                "total_v2v_alerts_sent": self.total_v2v_alerts_sent,
                "active_by_vehicle": active_by_vehicle,
                "recent_messages": [
                    m.model_copy(deep=True) for m in list(self.recent_v2v_messages)[:limit]
                ],
            }

    async def activate_emergency(
        self,
        identifier: str,
        reason: str | None = None,
        signal_engine: "AdaptiveSignalEngine | None" = None,
        graph_router: "DynamicGraphRouter | None" = None,
        v2v_engine: "V2VEngine | None" = None,
        origin_node: str | None = None,
        destination_node: str | None = None,
        speed_mps: float | None = None,
    ) -> dict | None:
        """Transition an emergency to ``active`` (en_route), initiate route & V2V, and request priority."""
        async with self._lock:
            vid = self._find_active_vehicle_id(identifier)
            if vid is None:
                return None
            alert = self.active_emergencies[vid]

            if origin_node is not None and graph_router is not None:
                resolved_orig, resolved_app = graph_router.resolve_location(origin_node)
                if resolved_orig is None:
                    raise ValueError(f"Invalid origin_node '{origin_node}'")
                origin_changed = resolved_orig != alert.origin_node or (
                    resolved_app is not None and resolved_app != alert.approach_id
                )
                alert.origin_node = resolved_orig
                alert.intersection_id = resolved_orig
                if resolved_app is not None:
                    alert.approach_id = resolved_app
            else:
                origin_changed = False

            auto_resolved_dest = False
            if destination_node is not None and graph_router is not None:
                resolved_dest, _ = graph_router.resolve_location(destination_node)
                if resolved_dest is None:
                    raise ValueError(f"Invalid destination_node '{destination_node}'")
                dest_changed = resolved_dest != alert.destination_node
                alert.destination_node = resolved_dest
            else:
                dest_changed = False
                if (
                    (not alert.destination_node or alert.destination_node == "PENDING")
                    and graph_router is not None
                ):
                    origin_ref = (
                        alert.origin_node
                        if alert.origin_node and alert.origin_node != "PENDING"
                        else alert.intersection_id
                    )
                    if origin_ref:
                        default_dest = graph_router.resolve_default_destination(
                            origin_ref,
                            edge_weights=self.edge_weights,
                        )
                        if default_dest is not None:
                            alert.destination_node = default_dest
                            dest_changed = True
                            auto_resolved_dest = True

            if speed_mps is not None:
                alert.speed_mps = speed_mps

            already_active_unchanged = (
                alert.status == EmergencyStatus.EN_ROUTE
                and alert.lifecycle_state == "active"
                and not origin_changed
                and not dest_changed
                and speed_mps is None
            )

            alert.status = EmergencyStatus.EN_ROUTE
            alert.lifecycle_state = "active"
            if not already_active_unchanged:
                alert.timestamp = _utc_now()
            if reason and alert.destination_node == "PENDING":
                if reason not in alert.detected_by:
                    alert.detected_by = f"{alert.detected_by}:{reason}"

            route: EmergencyRoute | None = self.active_routes.get(vid)
            route_changed = False
            plan_result: RoutePlanResult | None = None
            if (
                graph_router is not None
                and alert.destination_node
                and alert.destination_node != "PENDING"
                and (route is None or dest_changed or origin_changed)
            ):
                plan_result = self._plan_and_store_route_locked(
                    alert=alert,
                    graph_router=graph_router,
                    recalculation_reason="emergency_activated",
                    recalculation_count=(route.recalculation_count + 1) if route else 0,
                )
                if plan_result.reachable and plan_result.route is not None:
                    route = plan_result.route.model_copy(deep=True)
                    route_changed = True
                else:
                    route = None

            preempt_route = None if auto_resolved_dest else route
            preempted_ids, _, preemption_results = self._apply_corridor_preemption_locked(
                alert=alert,
                route=preempt_route,
                signal_engine=signal_engine,
            )
            preempted_signals: list[SignalTiming] = []
            for pid in preempted_ids:
                int_state = self.intersections.get(pid)
                if int_state is not None:
                    preempted_signals.append(int_state.signal.model_copy(deep=True))

            preempted_signal = preempted_signals[0] if preempted_signals else None
            preemption_result = preemption_results[0] if preemption_results else None

            v2v_messages = self._generate_and_store_v2v_locked(alert, route, v2v_engine)

            return {
                "alert": alert.model_copy(deep=True),
                "route": route.model_copy(deep=True) if route is not None else None,
                "route_changed": route_changed,
                "plan_result": plan_result,
                "v2v_messages": v2v_messages,
                "preemption_result": preemption_result,
                "preempted_signal": preempted_signal,
                "preempted_signals": preempted_signals,
                "duplicate_suppressed": already_active_unchanged,
            }

    async def resolve_emergency(
        self,
        identifier: str,
        status_value: EmergencyStatus = EmergencyStatus.CLEARED,
        reason: str = "restored_adaptive_after_preemption",
        signal_engine: "AdaptiveSignalEngine | None" = None,
        v2v_engine: "V2VEngine | None" = None,
    ) -> tuple[EmergencyAlert | None, list[str], list[V2VMessage]]:
        """Resolve an emergency event, archive it, cancel active V2V yields, and release signals."""
        async with self._lock:
            vid = self._find_active_vehicle_id(identifier)
            if vid is None:
                released = self._release_preemptions_locked(
                    identifier,
                    reason=f"{reason}:{identifier}",
                    signal_engine=signal_engine,
                )
                self._cleanup_dedup_for_vehicle(identifier)
                return None, released, []

            alert = self.active_emergencies.pop(vid)
            prior_route = self.active_routes.pop(vid, None)
            self.route_status.pop(vid, None)
            self._cleanup_dedup_for_vehicle(vid)
            alert.status = status_value
            alert.lifecycle_state = "resolved"
            alert.timestamp = _utc_now()
            self.resolved_emergencies.appendleft(alert.model_copy(deep=True))

            cancellation_msgs = self._cancel_v2v_for_vehicle_locked(
                alert,
                prior_route=prior_route,
                v2v_engine=v2v_engine,
            )
            released = self._release_preemptions_locked(
                vid,
                reason=f"{reason}:{vid}",
                signal_engine=signal_engine,
            )
            return alert.model_copy(deep=True), released, cancellation_msgs

    async def get_emergency(self, identifier: str) -> EmergencyAlert | None:
        """Fetch an active or recently resolved emergency by vehicle_id or alert_id."""
        async with self._lock:
            vid = self._find_active_vehicle_id(identifier)
            if vid is not None:
                return self.active_emergencies[vid].model_copy(deep=True)
            for resolved in self.resolved_emergencies:
                if resolved.vehicle_id == identifier or resolved.alert_id == identifier:
                    return resolved.model_copy(deep=True)
            return None

    async def get_resolved_emergencies(self, limit: int = 50) -> list[EmergencyAlert]:
        async with self._lock:
            return [a.model_copy(deep=True) for a in list(self.resolved_emergencies)[:limit]]

    async def upsert_emergency(
        self,
        alert: EmergencyAlert,
        route: EmergencyRoute | None = None,
        v2v_messages: list[V2VMessage] | None = None,
        signal_engine: "AdaptiveSignalEngine | None" = None,
        graph_router: "DynamicGraphRouter | None" = None,
        v2v_engine: "V2VEngine | None" = None,
    ) -> tuple[list[str], list[str], list[dict], EmergencyRoute | None, list[V2VMessage]]:
        """Update active emergency state, route, V2V log, and safe corridor preemption.

        Returns ``(preempted_ids, released_ids, preemption_results, effective_route, emitted_v2v)``.
        """
        from ..services.emergency_manager import status_to_lifecycle

        async with self._lock:
            released_ids: list[str] = []
            preemption_results: list[dict] = []
            emitted_v2v: list[V2VMessage] = []
            stored_alert = alert.model_copy(deep=True)
            if stored_alert.lifecycle_state is None:
                stored_alert.lifecycle_state = status_to_lifecycle(stored_alert.status)

            if stored_alert.status in (EmergencyStatus.ARRIVED, EmergencyStatus.CLEARED):
                self.active_emergencies.pop(stored_alert.vehicle_id, None)
                prior_route = self.active_routes.pop(stored_alert.vehicle_id, None)
                self.route_status.pop(stored_alert.vehicle_id, None)
                self._cleanup_dedup_for_vehicle(stored_alert.vehicle_id)
                self.resolved_emergencies.appendleft(stored_alert.model_copy(deep=True))

                if v2v_messages:
                    self._record_v2v_messages_locked(stored_alert.vehicle_id, v2v_messages)
                    emitted_v2v.extend(m.model_copy(deep=True) for m in v2v_messages)
                else:
                    emitted_v2v.extend(
                        self._cancel_v2v_for_vehicle_locked(
                            stored_alert,
                            prior_route=prior_route,
                            v2v_engine=v2v_engine,
                        )
                    )

                released_ids = self._release_preemptions_locked(
                    stored_alert.vehicle_id,
                    reason=f"emergency_{stored_alert.status.value}:{stored_alert.vehicle_id}",
                    signal_engine=signal_engine,
                )
                return [], released_ids, preemption_results, None, emitted_v2v

            previous_route = self.active_routes.get(stored_alert.vehicle_id)
            self.active_emergencies[stored_alert.vehicle_id] = stored_alert

            effective_route = route
            if effective_route is not None:
                self.active_routes[stored_alert.vehicle_id] = effective_route
                self.route_status[stored_alert.vehicle_id] = {
                    "reachable": True,
                    "reason": "telemetry_route_supplied",
                    "detail": None,
                    "origin_node": stored_alert.origin_node,
                    "destination_node": stored_alert.destination_node,
                    "total_cost_sec": effective_route.total_cost_sec,
                    "avoided_blocked_edges": list(effective_route.avoided_blocked_edges),
                    "updated_at": effective_route.computed_at.isoformat(),
                }
            elif (
                graph_router is not None
                and stored_alert.status in (EmergencyStatus.DISPATCHED, EmergencyStatus.EN_ROUTE)
                and stored_alert.destination_node
                and stored_alert.destination_node != "PENDING"
            ):
                plan = self._plan_and_store_route_locked(
                    alert=stored_alert,
                    graph_router=graph_router,
                    recalculation_reason="telemetry_route_computed",
                    recalculation_count=(
                        (previous_route.recalculation_count + 1) if previous_route else 0
                    ),
                )
                effective_route = plan.route

            if v2v_messages:
                self._record_v2v_messages_locked(stored_alert.vehicle_id, v2v_messages)
                emitted_v2v.extend(m.model_copy(deep=True) for m in v2v_messages)
            elif (
                v2v_engine is not None
                and stored_alert.status in (EmergencyStatus.DISPATCHED, EmergencyStatus.EN_ROUTE)
            ):
                emitted_v2v.extend(
                    self._generate_and_store_v2v_locked(stored_alert, effective_route, v2v_engine)
                )

            preempted_ids, route_released, preemption_results = (
                self._apply_corridor_preemption_locked(
                    alert=stored_alert,
                    route=effective_route,
                    signal_engine=signal_engine,
                    previous_route=previous_route if effective_route is not None else None,
                )
            )
            released_ids.extend(route_released)
            return (
                preempted_ids,
                released_ids,
                preemption_results,
                effective_route.model_copy(deep=True) if effective_route is not None else None,
                emitted_v2v,
            )

    async def clear_emergency(
        self,
        vehicle_id: str,
        signal_engine: "AdaptiveSignalEngine | None" = None,
        v2v_engine: "V2VEngine | None" = None,
    ) -> tuple[list[str], list[V2VMessage]]:
        """Clear an emergency vehicle, cancel active yields, and restore preempted signals."""
        _, released, cancelled_v2v = await self.resolve_emergency(
            vehicle_id,
            status_value=EmergencyStatus.CLEARED,
            reason="restored_adaptive_after_preemption",
            signal_engine=signal_engine,
            v2v_engine=v2v_engine,
        )
        return released, cancelled_v2v

    async def add_v2v_messages(self, messages: list[V2VMessage]) -> int:
        """Append standalone V2V alerts into the bounded message feed."""
        async with self._lock:
            for msg in messages:
                self._record_v2v_messages_locked(msg.sender_vehicle_id, [msg])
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
