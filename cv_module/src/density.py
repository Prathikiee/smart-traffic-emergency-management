"""ROI-based lane assignment and simplified traffic density estimation.

Note:
    The density metric computed here follows the simplified occupancy/density
    proxy ``D_i = (N_i / C_i) * 100``, where ``N_i`` is the detected vehicle
    count for an approach and ``C_i`` is the configured estimated road capacity.
    This is a simplified occupancy/density proxy for adaptive signal demo
    purposes, not calibrated traffic flow or a scientifically validated
    measurement.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from traffic_contracts import (
    ApproachDensity,
    CongestionLevel,
    Direction,
    TrafficDensity,
    VehicleClass,
    VehicleDetection,
)

DEFAULT_APPROACH_CAPACITY = 15

PCU_WEIGHTS: dict[VehicleClass, float] = {
    VehicleClass.MOTORCYCLE: 0.5,
    VehicleClass.CAR: 1.0,
    VehicleClass.BUS: 2.5,
    VehicleClass.TRUCK: 2.5,
    VehicleClass.AMBULANCE: 2.0,
    VehicleClass.FIRE_TRUCK: 2.5,
    VehicleClass.POLICE: 1.5,
}


@dataclass(frozen=True)
class LaneROI:
    """Configurable normalized polygon region for an intersection approach/lane."""

    approach_id: str
    direction: Direction
    polygon_norm: list[tuple[float, float]]
    capacity: int = DEFAULT_APPROACH_CAPACITY


@dataclass(frozen=True)
class CameraROIConfig:
    """ROI configuration for a single camera source mapped to an intersection."""

    source_id: str
    intersection_id: str
    rois: list[LaneROI] = field(default_factory=list)


def load_camera_rois(
    config_path: str | Path,
    default_capacity: int = DEFAULT_APPROACH_CAPACITY,
) -> dict[str, CameraROIConfig]:
    """Load camera ROI definitions from JSON, keyed by ``source_id``."""
    path = Path(config_path)
    raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    configs: dict[str, CameraROIConfig] = {}

    for cam in raw.get("cameras", []):
        rois: list[LaneROI] = []
        for roi in cam.get("rois", []):
            polygon = [(float(pt[0]), float(pt[1])) for pt in roi["polygon_norm"]]
            capacity = int(roi.get("capacity", default_capacity))
            if capacity <= 0:
                raise ValueError(
                    f"ROI '{roi['approach_id']}' capacity must be positive, got {capacity}."
                )
            rois.append(
                LaneROI(
                    approach_id=str(roi["approach_id"]),
                    direction=Direction(roi["direction"]),
                    polygon_norm=polygon,
                    capacity=capacity,
                )
            )
        cfg = CameraROIConfig(
            source_id=str(cam["source_id"]),
            intersection_id=str(cam["intersection_id"]),
            rois=rois,
        )
        configs[cfg.source_id] = cfg

    return configs


def point_in_polygon(x: float, y: float, polygon: list[tuple[float, float]]) -> bool:
    """Return True if normalized point ``(x, y)`` lies inside ``polygon``."""
    if len(polygon) < 3:
        return False

    inside = False
    n = len(polygon)
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        # Check exact vertex/edge coincidence via ray casting
        intersects = ((yi > y) != (yj > y)) and (
            x <= (xj - xi) * (y - yi) / ((yj - yi) if (yj - yi) != 0.0 else 1e-12) + xi
        )
        if intersects:
            inside = not inside
        j = i
    return inside


def compute_density_percentage(vehicle_count: int, capacity: int) -> float:
    """Compute simplified occupancy/density proxy ``D_i = (N_i / C_i) * 100``.

    Note:
        This is a simplified occupancy/density proxy, not calibrated traffic
        flow or a scientifically validated measurement.
    """
    if capacity <= 0:
        raise ValueError(f"Configured road capacity C_i must be > 0, got {capacity}.")
    if vehicle_count < 0:
        raise ValueError(f"Vehicle count N_i cannot be negative, got {vehicle_count}.")
    return (vehicle_count / capacity) * 100.0


def classify_density(density_pct: float) -> CongestionLevel:
    """Classify density percentage ``D_i`` into Low, Moderate, or High."""
    if density_pct < 35.0:
        return CongestionLevel.LOW
    if density_pct < 70.0:
        return CongestionLevel.MODERATE
    return CongestionLevel.HIGH


class DensityEstimator:
    """Assigns detections to configured ROIs and computes per-approach density."""

    def __init__(
        self,
        camera_configs: dict[str, CameraROIConfig] | None = None,
        default_capacity: int = DEFAULT_APPROACH_CAPACITY,
    ) -> None:
        self.camera_configs = camera_configs or {}
        self.default_capacity = default_capacity
        self._unique_tracks_by_approach: dict[str, set[int]] = {}
        self._unique_tracks_by_intersection: dict[str, set[int]] = {}
        self._unique_tracks_by_class: dict[VehicleClass, set[int]] = {}

    @classmethod
    def from_config_file(
        cls,
        config_path: str | Path,
        default_capacity: int = DEFAULT_APPROACH_CAPACITY,
    ) -> DensityEstimator:
        configs = load_camera_rois(config_path, default_capacity=default_capacity)
        return cls(camera_configs=configs, default_capacity=default_capacity)

    def resolve_camera_config(
        self,
        source_id: str,
        intersection_id: str,
    ) -> CameraROIConfig | None:
        if source_id in self.camera_configs:
            return self.camera_configs[source_id]
        for cfg in self.camera_configs.values():
            if cfg.intersection_id == intersection_id:
                return cfg
        return None

    def assign_lanes(
        self,
        detections: list[VehicleDetection],
        rois: list[LaneROI],
    ) -> list[VehicleDetection]:
        """Assign ``approach_id`` to each detection based on bbox center in ROI polygons."""
        if not rois:
            return list(detections)

        assigned: list[VehicleDetection] = []
        for det in detections:
            if det.bbox is None:
                assigned.append(det)
                continue
            cx = (det.bbox.x1 + det.bbox.x2) * 0.5
            cy = (det.bbox.y1 + det.bbox.y2) * 0.5

            matched_approach = "unassigned"
            for roi in rois:
                if point_in_polygon(cx, cy, roi.polygon_norm):
                    matched_approach = roi.approach_id
                    break

            assigned.append(det.model_copy(update={"approach_id": matched_approach}))
        return assigned

    def aggregate(
        self,
        source_id: str,
        intersection_id: str,
        detections: list[VehicleDetection],
        frame_id: int = 0,
        fps: float = 1.0,
        timestamp: datetime | None = None,
    ) -> TrafficDensity:
        """Convert detections + configured ROIs into a ``TrafficDensity`` payload."""
        cam_cfg = self.resolve_camera_config(source_id=source_id, intersection_id=intersection_id)
        rois = cam_cfg.rois if cam_cfg is not None else []
        assigned_detections = self.assign_lanes(detections, rois)

        # Record cumulative unique vehicle IDs without double-counting across frames.
        for det in assigned_detections:
            if det.track_id is not None:
                self._unique_tracks_by_intersection.setdefault(intersection_id, set()).add(
                    det.track_id
                )
                self._unique_tracks_by_class.setdefault(det.vehicle_class, set()).add(det.track_id)
                if det.approach_id != "unassigned":
                    self._unique_tracks_by_approach.setdefault(det.approach_id, set()).add(
                        det.track_id
                    )

        approaches: list[ApproachDensity] = []
        for roi in rois:
            lane_dets = [d for d in assigned_detections if d.approach_id == roi.approach_id]
            vehicle_counts: dict[VehicleClass, int] = {}
            pcu_load = 0.0
            for det in lane_dets:
                vehicle_counts[det.vehicle_class] = vehicle_counts.get(det.vehicle_class, 0) + 1
                pcu_load += PCU_WEIGHTS.get(det.vehicle_class, 1.0)

            n_i = len(lane_dets)
            density_pct = compute_density_percentage(n_i, roi.capacity)
            density_score = round(min(1.0, max(0.0, density_pct / 100.0)), 4)
            congestion = classify_density(density_pct)

            approaches.append(
                ApproachDensity(
                    approach_id=roi.approach_id,
                    direction=roi.direction,
                    vehicle_counts=vehicle_counts,
                    total_vehicles=n_i,
                    pcu_load=round(pcu_load, 2),
                    density_score=density_score,
                    congestion_level=congestion,
                    emergency_detected=any(d.is_emergency for d in lane_dets),
                )
            )

        emergency_sightings = [d for d in assigned_detections if d.is_emergency]
        ts = timestamp or datetime.now(timezone.utc)

        return TrafficDensity(
            source_id=source_id,
            intersection_id=intersection_id,
            timestamp=ts,
            frame_id=frame_id,
            fps=max(0.01, float(fps)),
            approaches=approaches,
            detections=assigned_detections,
            emergency_sightings=emergency_sightings,
        )

    def get_unique_counts(self) -> dict[str, Any]:
        """Return cumulative unique tracked vehicle totals (no frame double-counting)."""
        return {
            "by_approach": {k: len(v) for k, v in self._unique_tracks_by_approach.items()},
            "by_intersection": {k: len(v) for k, v in self._unique_tracks_by_intersection.items()},
            "by_class": {k.value: len(v) for k, v in self._unique_tracks_by_class.items()},
        }


class DensityEstimatorStub:
    """Legacy Phase 1 interface stub retained for backward compatibility."""

    def aggregate(
        self,
        source_id: str,
        intersection_id: str,
        detections: list[VehicleDetection],
        frame_id: int = 0,
        fps: float = 1.0,
    ) -> TrafficDensity:
        raise NotImplementedError("Use DensityEstimator for ROI density estimation.")
