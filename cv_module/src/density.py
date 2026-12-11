"""Approach density calculation interface stub."""

from traffic_contracts import ApproachDensity, TrafficDensity, VehicleDetection


class DensityEstimatorStub:
    """Interface boundary for ROI vehicle counting and congestion scoring."""

    def aggregate(
        self,
        source_id: str,
        intersection_id: str,
        detections: list[VehicleDetection],
        frame_id: int = 0,
        fps: float = 1.0,
    ) -> TrafficDensity:
        """Convert raw detections + camera ROIs into a TrafficDensity payload."""
        raise NotImplementedError("ROI density estimation will be implemented in cv_module Phase 2.")
