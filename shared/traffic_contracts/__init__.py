"""Public exports for shared traffic & emergency Pydantic contracts."""

from .emergency import (
    CorridorIntersectionETA,
    EdgeWeight,
    EmergencyAlert,
    EmergencyDispatchPayload,
    EmergencyRoute,
    EmergencyTriggerRequest,
    V2VMessage,
)
from .enums import (
    AlertSeverity,
    CongestionLevel,
    DataSourceMode,
    Direction,
    EmergencyStatus,
    SignalColor,
    SignalControlMode,
    V2VAction,
    VehicleClass,
    WsEventType,
)
from .events import (
    DashboardSnapshot,
    HealthStatus,
    IntersectionLiveState,
    SystemMetrics,
    WsMessage,
)
from .signal import (
    AdaptiveTimingRecommendation,
    PhaseTiming,
    SignalOverrideRequest,
    SignalTiming,
)
from .telemetry import (
    ApproachDensity,
    BoundingBox,
    TrafficDensity,
    VehicleDetection,
)
from .topology import (
    ApproachConfig,
    CityTopology,
    GeoPoint,
    IntersectionConfig,
    RoadEdgeConfig,
)

__all__ = [
    "AdaptiveTimingRecommendation",
    "AlertSeverity",
    "ApproachConfig",
    "ApproachDensity",
    "BoundingBox",
    "CityTopology",
    "CongestionLevel",
    "CorridorIntersectionETA",
    "DashboardSnapshot",
    "DataSourceMode",
    "Direction",
    "EdgeWeight",
    "EmergencyAlert",
    "EmergencyDispatchPayload",
    "EmergencyRoute",
    "EmergencyStatus",
    "EmergencyTriggerRequest",
    "GeoPoint",
    "HealthStatus",
    "IntersectionConfig",
    "IntersectionLiveState",
    "PhaseTiming",
    "RoadEdgeConfig",
    "SignalColor",
    "SignalControlMode",
    "SignalOverrideRequest",
    "SignalTiming",
    "SystemMetrics",
    "TrafficDensity",
    "V2VAction",
    "V2VMessage",
    "VehicleClass",
    "VehicleDetection",
    "WsEventType",
    "WsMessage",
]
