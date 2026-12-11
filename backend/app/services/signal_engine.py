"""Adaptive signal timing recommendation calculator and safe preemption safety helpers."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from traffic_contracts import (
    AdaptiveTimingRecommendation,
    ApproachConfig,
    ApproachDensity,
    Direction,
    IntersectionConfig,
    SignalColor,
    TrafficDensity,
)


@dataclass(frozen=True)
class SignalSafetyConfig:
    """Configured signal clearance and safety intervals (seconds)."""

    min_green_sec: float = 15.0
    yellow_sec: float = 3.0
    all_red_sec: float = 2.0
    pedestrian_clearance_sec: float = 4.0
    preemption_hold_sec: float = 45.0


@dataclass(frozen=True)
class PriorityCandidate:
    """Normalized signal priority request for deterministic multi-emergency arbitration."""

    vehicle_id: str
    alert_id: str | None
    intersection_id: str
    approach_id: str
    target_phase_id: str
    priority_level: int
    confidence: float
    requested_at: datetime
    reason: str


def phase_for_direction(direction: Direction) -> str:
    """Map an approach compass direction to its non-conflicting phase group."""
    return "NS" if direction in (Direction.N, Direction.S) else "EW"


def colors_for_phase(phase_id: str, active_color: SignalColor) -> dict[Direction, SignalColor]:
    """Build signal colors for ``phase_id``, guaranteeing conflicting directions stay RED."""
    if active_color == SignalColor.RED:
        return {
            Direction.N: SignalColor.RED,
            Direction.S: SignalColor.RED,
            Direction.E: SignalColor.RED,
            Direction.W: SignalColor.RED,
        }

    if phase_id == "NS":
        return {
            Direction.N: active_color,
            Direction.S: active_color,
            Direction.E: SignalColor.RED,
            Direction.W: SignalColor.RED,
        }
    return {
        Direction.N: SignalColor.RED,
        Direction.S: SignalColor.RED,
        Direction.E: active_color,
        Direction.W: active_color,
    }


def has_conflicting_non_red(phase_colors: dict[Direction, SignalColor]) -> bool:
    """Safety invariant check: returns True if both NS and EW are green/yellow simultaneously."""
    ns_active = any(
        phase_colors.get(d, SignalColor.RED) != SignalColor.RED for d in (Direction.N, Direction.S)
    )
    ew_active = any(
        phase_colors.get(d, SignalColor.RED) != SignalColor.RED for d in (Direction.E, Direction.W)
    )
    return ns_active and ew_active


class AdaptiveSignalEngine:
    """Computes bounded proportional green-time splits and enforces safe preemption invariants."""

    def __init__(
        self,
        cycle_sec: int = 70,
        min_green_sec: int = 15,
        max_green_sec: int = 45,
        clearance_per_phase_sec: int = 5,
        safety_config: SignalSafetyConfig | None = None,
    ) -> None:
        self.cycle_sec = cycle_sec
        self.min_green_sec = min_green_sec
        self.max_green_sec = max_green_sec
        self.safety = safety_config or SignalSafetyConfig(
            min_green_sec=float(min_green_sec),
            yellow_sec=3.0,
            all_red_sec=2.0,
            pedestrian_clearance_sec=4.0,
            preemption_hold_sec=float(max_green_sec),
        )
        self.effective_green_budget = max(
            2 * min_green_sec,
            cycle_sec - 2 * clearance_per_phase_sec,
        )

    def recommend_from_approaches(
        self,
        intersection_id: str,
        approaches: Iterable[ApproachDensity],
        applied: bool = True,
    ) -> AdaptiveTimingRecommendation:
        """Compute adaptive NS vs. EW green seconds across merged intersection approaches."""
        ns_demand = 0.0
        ew_demand = 0.0

        for approach in approaches:
            if approach.direction in (Direction.N, Direction.S):
                ns_demand = max(ns_demand, approach.pcu_load)
            elif approach.direction in (Direction.E, Direction.W):
                ew_demand = max(ew_demand, approach.pcu_load)

        total_demand = ns_demand + ew_demand
        if total_demand <= 0.0:
            ns_green = self.effective_green_budget // 2
        else:
            raw_ns = round(self.effective_green_budget * (ns_demand / total_demand))
            ns_green = max(self.min_green_sec, min(self.max_green_sec, raw_ns))

        ew_green = max(
            self.min_green_sec,
            min(self.max_green_sec, self.effective_green_budget - ns_green),
        )
        # Rebalance to ensure exact budget conservation within bounds
        ns_green = max(self.min_green_sec, min(self.max_green_sec, self.effective_green_budget - ew_green))

        imbalance = abs(ns_demand - ew_demand) / (total_demand + 1e-6)
        est_wait_reduction = round(min(45.0, imbalance * 35.0), 1)

        return AdaptiveTimingRecommendation(
            intersection_id=intersection_id,
            ns_demand_pcu=round(ns_demand, 2),
            ew_demand_pcu=round(ew_demand, 2),
            recommended_ns_green_sec=ns_green,
            recommended_ew_green_sec=ew_green,
            estimated_wait_reduction_pct=est_wait_reduction,
            applied=applied,
        )

    def recommend(self, telemetry: TrafficDensity, applied: bool = True) -> AdaptiveTimingRecommendation:
        """Compute adaptive NS vs. EW green seconds for a single telemetry frame."""
        return self.recommend_from_approaches(
            intersection_id=telemetry.intersection_id,
            approaches=telemetry.approaches,
            applied=applied,
        )

    @staticmethod
    def validate_priority_request(
        intersection: IntersectionConfig,
        approach_id: str | None,
    ) -> tuple[bool, ApproachConfig | None, str]:
        """Reject unassigned or invalid approaches before granting signal priority."""
        if approach_id is None or not approach_id.strip():
            return False, None, "unassigned_or_missing_approach"
        normalized = approach_id.strip()
        if normalized.lower() == "unassigned":
            return False, None, "unassigned_approach"

        matched = next(
            (app for app in intersection.approaches if app.approach_id == normalized),
            None,
        )
        if matched is None:
            return False, None, f"invalid_approach_for_intersection:{normalized}"
        return True, matched, "valid"

    @staticmethod
    def _rank_key(candidate: PriorityCandidate) -> tuple[int, datetime, float, str]:
        """Deterministic arbitration key: lowest priority_level, earliest arrival, highest confidence."""
        return (
            candidate.priority_level,
            candidate.requested_at,
            -candidate.confidence,
            candidate.vehicle_id,
        )

    @classmethod
    def arbitrate_priority(
        cls,
        active: PriorityCandidate | None,
        candidate: PriorityCandidate,
    ) -> str:
        """Decide how to handle ``candidate`` relative to an active holder at the intersection.

        Returns one of: ``'grant'``, ``'duplicate'``, ``'compatible'``, ``'supersede'``, ``'queue'``.
        """
        if active is None:
            return "grant"
        if active.vehicle_id == candidate.vehicle_id:
            if active.approach_id == candidate.approach_id:
                return "duplicate"
            if active.target_phase_id == candidate.target_phase_id:
                return "duplicate"
        if active.target_phase_id == candidate.target_phase_id:
            return "compatible"
        if cls._rank_key(candidate) < cls._rank_key(active):
            return "supersede"
        return "queue"
