"""Adaptive signal timing recommendation calculator."""

from collections.abc import Iterable

from traffic_contracts import (
    AdaptiveTimingRecommendation,
    ApproachDensity,
    Direction,
    TrafficDensity,
)


class AdaptiveSignalEngine:
    """Computes bounded proportional green-time splits from approach PCU demand."""

    def __init__(
        self,
        cycle_sec: int = 70,
        min_green_sec: int = 15,
        max_green_sec: int = 45,
        clearance_per_phase_sec: int = 5,
    ) -> None:
        self.cycle_sec = cycle_sec
        self.min_green_sec = min_green_sec
        self.max_green_sec = max_green_sec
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
