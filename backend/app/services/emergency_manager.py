"""Backend emergency sighting, routing, and V2V services integrating emergency_module."""

from emergency_module.src.detector import (
    EMERGENCY_VEHICLE_CLASSES,
    EmergencyDetector,
    SightingValidationResult,
    V2VTargetContext,
    normalize_utc,
    status_to_lifecycle,
)
from emergency_module.src.graph_router import (
    DynamicGraphRouter,
    InvalidRouteLocationError,
    RecalculationDecision,
    RoutePlanResult,
    RoutePlanningError,
    UnreachableRouteError,
)
from emergency_module.src.v2v_engine import (
    V2VAffectedTargets,
    V2VEngine,
    prepare_v2v_target_context,
)

__all__ = [
    "DynamicGraphRouter",
    "EMERGENCY_VEHICLE_CLASSES",
    "EmergencyDetector",
    "InvalidRouteLocationError",
    "RecalculationDecision",
    "RoutePlanResult",
    "RoutePlanningError",
    "SightingValidationResult",
    "UnreachableRouteError",
    "V2VAffectedTargets",
    "V2VEngine",
    "V2VTargetContext",
    "normalize_utc",
    "prepare_v2v_target_context",
    "status_to_lifecycle",
]
