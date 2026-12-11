"""Emergency vehicle sighting validation, deduplication, lifecycle, and V2V context."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import uuid

from traffic_contracts import (
    CityTopology,
    EmergencyAlert,
    EmergencyStatus,
    GeoPoint,
    IntersectionConfig,
    RoadEdgeConfig,
    VehicleClass,
    VehicleDetection,
)

EMERGENCY_VEHICLE_CLASSES: frozenset[VehicleClass] = frozenset(
    {
        VehicleClass.AMBULANCE,
        VehicleClass.FIRE_TRUCK,
        VehicleClass.POLICE,
    }
)


def normalize_utc(ts: datetime) -> datetime:
    """Normalize naive datetimes to UTC for safe age comparisons."""
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def status_to_lifecycle(status: EmergencyStatus) -> str:
    """Map canonical EmergencyStatus into high-level lifecycle state."""
    if status == EmergencyStatus.DETECTED:
        return "detected"
    if status in (EmergencyStatus.ARRIVED, EmergencyStatus.CLEARED):
        return "resolved"
    return "active"


@dataclass(frozen=True)
class SightingValidationResult:
    """Outcome of validating a single CV emergency sighting."""

    valid: bool
    reason: str | None = None
    intersection: IntersectionConfig | None = None
    approach_id: str | None = None
    incoming_edge_id: str | None = None
    target_edge_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class V2VTargetContext:
    """Target intersection and road segment metadata prepared for future V2V broadcasts."""

    alert_id: str
    vehicle_id: str
    intersection_id: str | None
    approach_id: str | None
    target_edge_ids: tuple[str, ...]
    target_intersection_ids: tuple[str, ...]


class EmergencyDetector:
    """Validates CV emergency sightings, builds alerts, and prepares V2V targeting context."""

    def __init__(
        self,
        topology: CityTopology,
        min_confidence: float = 0.65,
        max_sighting_age_sec: float = 30.0,
        max_future_skew_sec: float = 60.0,
        untracked_cooldown_sec: float = 10.0,
    ) -> None:
        self.topology = topology
        self.min_confidence = min_confidence
        self.max_sighting_age_sec = max_sighting_age_sec
        self.max_future_skew_sec = max_future_skew_sec
        self.untracked_cooldown_sec = untracked_cooldown_sec

        self._intersections: dict[str, IntersectionConfig] = {
            item.intersection_id: item for item in topology.intersections
        }
        self._edges: list[RoadEdgeConfig] = list(topology.edges)

    def resolve_target_edges(
        self,
        intersection_id: str,
        incoming_edge_id: str | None = None,
    ) -> tuple[str, ...]:
        """Collect affected road edges around an intersection for targeted V2V alerts."""
        ordered: list[str] = []
        if incoming_edge_id:
            ordered.append(incoming_edge_id)
        for edge in self._edges:
            if edge.to_intersection == intersection_id or edge.from_intersection == intersection_id:
                if edge.edge_id not in ordered:
                    ordered.append(edge.edge_id)
        return tuple(ordered)

    def validate_sighting(
        self,
        *,
        intersection_id: str,
        source_id: str,
        detection: VehicleDetection,
        timestamp: datetime,
        now: datetime | None = None,
    ) -> SightingValidationResult:
        """Validate a CV emergency sighting against topology, confidence, and freshness rules."""
        if not source_id or not source_id.strip():
            return SightingValidationResult(valid=False, reason="missing_source_id")

        intersection = self._intersections.get(intersection_id)
        if intersection is None:
            return SightingValidationResult(valid=False, reason="unknown_intersection")

        ref_now = normalize_utc(now or datetime.now(timezone.utc))
        sighting_ts = normalize_utc(timestamp)
        age_sec = (ref_now - sighting_ts).total_seconds()
        if age_sec > self.max_sighting_age_sec:
            return SightingValidationResult(valid=False, reason="stale_sighting")
        if age_sec < -self.max_future_skew_sec:
            return SightingValidationResult(valid=False, reason="future_timestamp")

        if not detection.is_emergency:
            return SightingValidationResult(valid=False, reason="not_marked_emergency")

        if detection.vehicle_class not in EMERGENCY_VEHICLE_CLASSES:
            return SightingValidationResult(valid=False, reason="non_emergency_vehicle_class")

        if detection.confidence < self.min_confidence:
            return SightingValidationResult(valid=False, reason="confidence_below_threshold")

        if detection.bbox is not None and (
            detection.bbox.x2 < detection.bbox.x1 or detection.bbox.y2 < detection.bbox.y1
        ):
            return SightingValidationResult(valid=False, reason="invalid_bounding_box")

        raw_approach = detection.approach_id.strip() if detection.approach_id else ""
        resolved_approach: str | None = None
        incoming_edge_id: str | None = None

        if raw_approach and raw_approach != "unassigned":
            approach_cfg = next(
                (a for a in intersection.approaches if a.approach_id == raw_approach),
                None,
            )
            if approach_cfg is None:
                return SightingValidationResult(valid=False, reason="invalid_approach_id")
            resolved_approach = approach_cfg.approach_id
            incoming_edge_id = approach_cfg.incoming_edge_id

        target_edges = self.resolve_target_edges(intersection_id, incoming_edge_id=incoming_edge_id)
        return SightingValidationResult(
            valid=True,
            intersection=intersection,
            approach_id=resolved_approach,
            incoming_edge_id=incoming_edge_id,
            target_edge_ids=target_edges,
        )

    def build_dedup_key(
        self,
        *,
        source_id: str,
        intersection_id: str,
        detection: VehicleDetection,
        resolved_approach_id: str | None,
    ) -> str:
        """Build a stable deduplication key for tracked or untracked CV sightings."""
        clean_source = source_id.strip()
        if detection.track_id is not None:
            return f"track:{clean_source}:{intersection_id}:{detection.track_id}"
        app_key = resolved_approach_id or "unassigned"
        return f"untracked:{clean_source}:{intersection_id}:{app_key}:{detection.vehicle_class.value}"

    def build_alert_from_sighting(
        self,
        *,
        intersection_id: str,
        source_id: str,
        frame_id: int,
        timestamp: datetime,
        detection: VehicleDetection,
        validation: SightingValidationResult,
    ) -> EmergencyAlert:
        """Construct a canonical EmergencyAlert in ``detected`` lifecycle state."""
        assert validation.valid and validation.intersection is not None
        ts = normalize_utc(timestamp)
        track_suffix = (
            f"T{detection.track_id}" if detection.track_id is not None else uuid.uuid4().hex[:4].upper()
        )
        clean_int = intersection_id.replace("-", "")
        vehicle_id = f"CV-{clean_int}-{track_suffix}"
        alert_id = f"EMG-{uuid.uuid4().hex[:8].upper()}"

        return EmergencyAlert(
            alert_id=alert_id,
            vehicle_id=vehicle_id,
            vehicle_type=detection.vehicle_class,
            status=EmergencyStatus.DETECTED,
            position=GeoPoint.model_validate(validation.intersection.position.model_dump()),
            current_edge_id=validation.incoming_edge_id,
            heading_deg=0.0,
            speed_mps=15.0,
            origin_node=intersection_id,
            destination_node="PENDING",
            priority_level=1,
            detected_by="cv",
            timestamp=ts,
            track_id=detection.track_id,
            intersection_id=intersection_id,
            approach_id=validation.approach_id,
            source_id=source_id.strip(),
            confidence=round(float(detection.confidence), 4),
            frame_id=frame_id,
            lifecycle_state="detected",
            target_edge_ids=list(validation.target_edge_ids),
        )

    def build_v2v_target_context(self, alert: EmergencyAlert) -> V2VTargetContext:
        """Identify target edges and intersections for future software V2V notifications."""
        target_edges = list(alert.target_edge_ids)
        if not target_edges and alert.intersection_id:
            target_edges = list(
                self.resolve_target_edges(alert.intersection_id, incoming_edge_id=alert.current_edge_id)
            )

        target_intersections: list[str] = []
        if alert.intersection_id:
            target_intersections.append(alert.intersection_id)

        edge_set = set(target_edges)
        for edge in self._edges:
            if edge.edge_id in edge_set:
                for node_id in (edge.from_intersection, edge.to_intersection):
                    if node_id not in target_intersections:
                        target_intersections.append(node_id)

        return V2VTargetContext(
            alert_id=alert.alert_id,
            vehicle_id=alert.vehicle_id,
            intersection_id=alert.intersection_id,
            approach_id=alert.approach_id,
            target_edge_ids=tuple(target_edges),
            target_intersection_ids=tuple(target_intersections),
        )


# Preserve backwards compatibility with Phase 1 stub name
EmergencyDetectorStub = EmergencyDetector
