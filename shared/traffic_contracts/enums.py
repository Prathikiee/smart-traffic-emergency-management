"""Shared enumerations for the Adaptive Traffic & Emergency System."""

from enum import Enum


class Direction(str, Enum):
    """Cardinal compass direction for intersection legs and road edge headings."""

    N = "N"
    S = "S"
    E = "E"
    W = "W"


class VehicleClass(str, Enum):
    """Supported vehicle classifications from CV detectors and simulation."""

    CAR = "car"
    MOTORCYCLE = "motorcycle"
    BUS = "bus"
    TRUCK = "truck"
    AMBULANCE = "ambulance"
    FIRE_TRUCK = "fire_truck"
    POLICE = "police"


class CongestionLevel(str, Enum):
    """Normalized road/approach congestion tiers."""

    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"
    CRITICAL = "critical"


class SignalColor(str, Enum):
    """Traffic signal aspect colors."""

    RED = "red"
    YELLOW = "yellow"
    GREEN = "green"


class SignalControlMode(str, Enum):
    """Operating mode for an intersection signal controller."""

    ADAPTIVE = "adaptive"
    FIXED = "fixed"
    PREEMPTED = "preempted"
    RECOVERY = "recovery"
    MANUAL = "manual"


class EmergencyStatus(str, Enum):
    """Lifecycle states of an active emergency vehicle incident."""

    DETECTED = "detected"
    DISPATCHED = "dispatched"
    EN_ROUTE = "en_route"
    ARRIVED = "arrived"
    CLEARED = "cleared"


class V2VAction(str, Enum):
    """Actionable instructions broadcast to nearby connected vehicles."""

    YIELD_RIGHT = "yield_right"
    CLEAR_CENTER_LANE = "clear_center_lane"
    HOLD_BEFORE_INTERSECTION = "hold_before_intersection"
    CORRIDOR_CLEARING = "corridor_clearing"
    CORRIDOR_CLEARED = "corridor_cleared"


class AlertSeverity(str, Enum):
    """Severity levels for V2V and emergency alerts."""

    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class DataSourceMode(str, Enum):
    """Active telemetry source mode driving the backend state store."""

    MOCK = "mock"
    CV_LIVE = "cv_live"
    SUMO = "sumo"
    HYBRID = "hybrid"


class WsEventType(str, Enum):
    """Typed WebSocket event names broadcast to dashboard and module subscribers."""

    STATE_SNAPSHOT = "STATE_SNAPSHOT"
    DENSITY_UPDATE = "DENSITY_UPDATE"
    SIGNAL_UPDATE = "SIGNAL_UPDATE"
    EMERGENCY_ALERT = "EMERGENCY_ALERT"
    ROUTE_UPDATE = "ROUTE_UPDATE"
    V2V_NOTIFICATION = "V2V_NOTIFICATION"
    SIMULATION_TICK = "SIMULATION_TICK"
    SYSTEM_STATUS = "SYSTEM_STATUS"
