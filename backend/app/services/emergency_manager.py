"""Backend emergency sighting engine integrating emergency_module domain rules."""

from emergency_module.src.detector import (
    EMERGENCY_VEHICLE_CLASSES,
    EmergencyDetector,
    SightingValidationResult,
    V2VTargetContext,
    normalize_utc,
    status_to_lifecycle,
)

__all__ = [
    "EMERGENCY_VEHICLE_CLASSES",
    "EmergencyDetector",
    "SightingValidationResult",
    "V2VTargetContext",
    "normalize_utc",
    "status_to_lifecycle",
]
