"""FastAPI REST router package."""

from .routes_camera import router as camera_router
from .routes_emergency import router as emergency_router
from .routes_health import router as health_router
from .routes_signals import router as signals_router
from .routes_sim import router as sim_router
from .routes_telemetry import router as telemetry_router

__all__ = [
    "camera_router",
    "emergency_router",
    "health_router",
    "signals_router",
    "sim_router",
    "telemetry_router",
]
