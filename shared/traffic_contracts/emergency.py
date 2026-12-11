"""Emergency vehicle alert, dynamic NetworkX routing, and V2V contracts."""

from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, ConfigDict, Field

from .enums import (
    AlertSeverity,
    CongestionLevel,
    Direction,
    EmergencyStatus,
    V2VAction,
    VehicleClass,
)
from .topology import GeoPoint
from .telemetry import VehicleDetection


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _default_expiry() -> datetime:
    return datetime.now(timezone.utc) + timedelta(seconds=15)


class EdgeWeight(BaseModel):
    """Dynamic road segment travel cost derived from live traffic density."""

    edge_id: str
    from_intersection: str
    to_intersection: str
    density_score: float = Field(ge=0.0, le=1.0)
    congestion_level: CongestionLevel
    effective_speed_mps: float = Field(gt=0.0)
    travel_time_sec: float = Field(gt=0.0)
    blocked: bool = False


class EmergencyAlert(BaseModel):
    """Emergency vehicle state and incident alert payload."""

    model_config = ConfigDict(extra="forbid")

    alert_id: str
    vehicle_id: str
    vehicle_type: VehicleClass = VehicleClass.AMBULANCE
    status: EmergencyStatus = EmergencyStatus.DETECTED
    position: GeoPoint
    current_edge_id: str | None = None
    heading_deg: float = Field(default=0.0, ge=0.0, lt=360.0)
    speed_mps: float = Field(default=15.0, ge=0.0)
    origin_node: str
    destination_node: str
    priority_level: int = Field(default=1, ge=1, le=5)
    detected_by: str = "manual"
    timestamp: datetime = Field(default_factory=_utc_now)
    track_id: int | None = None
    intersection_id: str | None = None
    approach_id: str | None = None
    source_id: str | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    frame_id: int | None = Field(default=None, ge=0)
    lifecycle_state: str | None = None
    target_edge_ids: list[str] = Field(default_factory=list)


class CVEmergencySightingRequest(BaseModel):
    """Direct CV emergency sighting ingestion payload for emergency APIs."""

    model_config = ConfigDict(extra="forbid")

    source_id: str
    intersection_id: str
    frame_id: int = Field(default=0, ge=0)
    timestamp: datetime = Field(default_factory=_utc_now)
    sightings: list[VehicleDetection] = Field(min_length=1)


class EdgeWeightUpdateRequest(BaseModel):
    """Simulation/operator update for road edge congestion or closure status."""

    model_config = ConfigDict(extra="forbid")

    blocked: bool | None = None
    density_score: float | None = Field(default=None, ge=0.0, le=1.0)
    effective_speed_mps: float | None = Field(default=None, gt=0.0)
    reason: str | None = None


class EmergencyLifecycleUpdate(BaseModel):
    """Lifecycle transition request (activate or resolve) for an emergency event."""

    model_config = ConfigDict(extra="forbid")

    reason: str | None = None
    origin_node: str | None = None
    destination_node: str | None = None
    speed_mps: float | None = Field(default=None, gt=0.0)


class EmergencyRouteRequest(BaseModel):
    """Request to compute or refresh congestion-aware emergency route guidance."""

    model_config = ConfigDict(extra="forbid")

    origin_node: str | None = None
    destination_node: str | None = None
    speed_mps: float | None = Field(default=None, gt=0.0)
    force_recalculate: bool = False
    reason: str | None = None


class CorridorIntersectionETA(BaseModel):
    """Upcoming junction along an emergency route and green-wave preemption flag."""

    intersection_id: str
    approach_direction: Direction
    eta_sec: float = Field(ge=0.0)
    distance_m: float = Field(ge=0.0)
    preemption_required: bool = False


class EmergencyRoute(BaseModel):
    """Dynamic shortest-time emergency route and preemption corridor."""

    model_config = ConfigDict(extra="forbid")

    vehicle_id: str
    route_id: str
    node_sequence: list[str]
    edge_sequence: list[str]
    total_distance_m: float = Field(ge=0.0)
    estimated_travel_time_sec: float = Field(ge=0.0)
    baseline_travel_time_sec: float = Field(ge=0.0)
    time_saved_sec: float = Field(default=0.0, ge=0.0)
    upcoming_intersections: list[CorridorIntersectionETA] = Field(default_factory=list)
    origin_node: str | None = None
    destination_node: str | None = None
    total_cost_sec: float | None = Field(default=None, ge=0.0)
    avoided_blocked_edges: list[str] = Field(default_factory=list)
    recalculation_reason: str | None = None
    recalculation_count: int = Field(default=0, ge=0)
    congestion_signature: str | None = None
    computed_at: datetime = Field(default_factory=_utc_now)


class V2VMessage(BaseModel):
    """Vehicle-to-vehicle cooperative alert broadcast around an emergency corridor."""

    model_config = ConfigDict(extra="forbid")

    message_id: str
    alert_id: str | None = None
    emergency_id: str | None = None
    sender_vehicle_id: str
    target_edge_ids: list[str]
    target_intersection_ids: list[str] = Field(default_factory=list)
    target_vehicle_ids: list[str] = Field(default_factory=list)
    broadcast_center: GeoPoint
    radius_m: float = Field(default=350.0, gt=0.0)
    action: V2VAction
    severity: AlertSeverity = AlertSeverity.CRITICAL
    message_type: str = "warning"
    status: str = "active"
    simulated: bool = True
    message: str
    eta_sec: float | None = Field(default=None, ge=0.0)
    timestamp: datetime = Field(default_factory=_utc_now)
    expires_at: datetime = Field(default_factory=_default_expiry)


class EmergencyDispatchPayload(BaseModel):
    """Bundled update posted by the emergency module to the backend."""

    model_config = ConfigDict(extra="forbid")

    alert: EmergencyAlert
    route: EmergencyRoute | None = None
    v2v_messages: list[V2VMessage] = Field(default_factory=list)


class EmergencyTriggerRequest(BaseModel):
    """Operator/UI trigger request to dispatch an emergency vehicle."""

    model_config = ConfigDict(extra="forbid")

    vehicle_id: str | None = None
    vehicle_type: VehicleClass = VehicleClass.AMBULANCE
    origin_node: str
    destination_node: str
    speed_mps: float = Field(default=16.0, gt=0.0)
