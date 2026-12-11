"""Computer-vision detection and traffic density data contracts."""

from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, Field

from .enums import CongestionLevel, Direction, VehicleClass


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class BoundingBox(BaseModel):
    """Normalized [0, 1] bounding box coordinates in image space."""

    x1: float = Field(ge=0.0, le=1.0)
    y1: float = Field(ge=0.0, le=1.0)
    x2: float = Field(ge=0.0, le=1.0)
    y2: float = Field(ge=0.0, le=1.0)


class VehicleDetection(BaseModel):
    """Single vehicle detected in a camera frame or simulated sensor."""

    model_config = ConfigDict(extra="forbid")

    track_id: int | None = None
    vehicle_class: VehicleClass
    confidence: float = Field(ge=0.0, le=1.0)
    approach_id: str
    bbox: BoundingBox | None = None
    is_emergency: bool = False


class ApproachDensity(BaseModel):
    """Per-approach aggregated vehicle count and congestion metrics."""

    model_config = ConfigDict(extra="forbid")

    approach_id: str
    direction: Direction
    vehicle_counts: dict[VehicleClass, int] = Field(default_factory=dict)
    total_vehicles: int = Field(ge=0)
    pcu_load: float = Field(ge=0.0)
    density_score: float = Field(ge=0.0, le=1.0)
    queue_length_m: float = Field(default=0.0, ge=0.0)
    avg_speed_mps: float | None = Field(default=None, ge=0.0)
    congestion_level: CongestionLevel
    emergency_detected: bool = False


class TrafficDensity(BaseModel):
    """Structured CV telemetry payload sent from the CV module to the backend."""

    model_config = ConfigDict(extra="forbid")

    source_id: str
    intersection_id: str
    timestamp: datetime = Field(default_factory=_utc_now)
    frame_id: int = Field(default=0, ge=0)
    fps: float = Field(default=1.0, gt=0.0)
    approaches: list[ApproachDensity]
    detections: list[VehicleDetection] = Field(default_factory=list)
    emergency_sightings: list[VehicleDetection] = Field(default_factory=list)
