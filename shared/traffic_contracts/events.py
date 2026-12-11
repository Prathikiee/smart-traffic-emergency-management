"""WebSocket event envelopes, dashboard snapshot, and system status models."""

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field

from .emergency import EdgeWeight, EmergencyAlert, EmergencyRoute, V2VMessage
from .enums import CongestionLevel, DataSourceMode, Direction, WsEventType
from .signal import AdaptiveTimingRecommendation, SignalTiming
from .telemetry import ApproachDensity, VehicleDetection
from .topology import CityTopology, IntersectionConfig


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class SystemMetrics(BaseModel):
    """Real-time aggregate network KPIs displayed on the dashboard."""

    avg_network_density: float = Field(default=0.0, ge=0.0, le=1.0)
    avg_wait_time_sec: float = Field(default=0.0, ge=0.0)
    active_emergency_count: int = Field(default=0, ge=0)
    preempted_intersections: int = Field(default=0, ge=0)
    total_v2v_alerts_sent: int = Field(default=0, ge=0)


class IntersectionLiveState(BaseModel):
    """Combined density and signal timing state for a single intersection."""

    config: IntersectionConfig
    approaches: dict[Direction, ApproachDensity] = Field(default_factory=dict)
    avg_density: float = Field(default=0.0, ge=0.0, le=1.0)
    congestion_level: CongestionLevel = CongestionLevel.LOW
    signal: SignalTiming
    latest_recommendation: AdaptiveTimingRecommendation | None = None
    telemetry_source: str = "none"
    last_source_id: str | None = None
    last_frame_id: int | None = None
    last_telemetry_at: datetime | None = None
    total_detected_vehicles: int = Field(default=0, ge=0)
    latest_detections: list[VehicleDetection] = Field(default_factory=list)
    latest_emergency_sightings: list[VehicleDetection] = Field(default_factory=list)


class DashboardSnapshot(BaseModel):
    """Full system state returned by GET /api/v1/state and WS STATE_SNAPSHOT."""

    mode: DataSourceMode = DataSourceMode.MOCK
    sim_running: bool = False
    sim_step: int = 0
    topology: CityTopology
    intersections: dict[str, IntersectionLiveState]
    edge_weights: dict[str, EdgeWeight]
    active_emergencies: list[EmergencyAlert] = Field(default_factory=list)
    active_routes: dict[str, EmergencyRoute] = Field(default_factory=dict)
    recent_v2v_messages: list[V2VMessage] = Field(default_factory=list)
    metrics: SystemMetrics = Field(default_factory=SystemMetrics)


class WsMessage(BaseModel):
    """Envelope for all WebSocket messages emitted by the backend."""

    event: WsEventType
    timestamp: datetime = Field(default_factory=_utc_now)
    seq: int = Field(ge=0)
    payload: dict[str, Any]


class HealthStatus(BaseModel):
    """Response contract for GET /api/health."""

    status: str = "ok"
    service: str = "smart-traffic-backend"
    version: str = "0.1.0"
    mode: DataSourceMode = DataSourceMode.MOCK
    sim_running: bool = False
    ws_clients: int = Field(default=0, ge=0)
    intersections_loaded: int = Field(default=0, ge=0)
    uptime_sec: float = Field(default=0.0, ge=0.0)
    timestamp: datetime = Field(default_factory=_utc_now)
