"""Adaptive traffic signal timing and control contracts."""

from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, Field

from .enums import Direction, SignalColor, SignalControlMode


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class PhaseTiming(BaseModel):
    """Recommended vs. baseline green allocation for a directional phase."""

    phase_id: str
    green_directions: list[Direction]
    recommended_green_sec: int = Field(ge=5, le=120)
    baseline_green_sec: int = Field(default=30, ge=5, le=120)
    min_green_sec: int = Field(default=15, ge=5, le=60)
    max_green_sec: int = Field(default=45, ge=15, le=120)


class AdaptiveTimingRecommendation(BaseModel):
    """Calculated adaptive timing recommendation emitted by the backend signal engine."""

    intersection_id: str
    computed_at: datetime = Field(default_factory=_utc_now)
    ns_demand_pcu: float = Field(ge=0.0)
    ew_demand_pcu: float = Field(ge=0.0)
    recommended_ns_green_sec: int = Field(ge=5, le=120)
    recommended_ew_green_sec: int = Field(ge=5, le=120)
    estimated_wait_reduction_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    applied: bool = True


class SignalTiming(BaseModel):
    """Live signal state and adaptive timing plan for an intersection."""

    model_config = ConfigDict(extra="forbid")

    intersection_id: str
    control_mode: SignalControlMode = SignalControlMode.ADAPTIVE
    current_phase_id: str = "NS"
    phase_colors: dict[Direction, SignalColor]
    remaining_sec: float = Field(ge=0.0)
    cycle_length_sec: int = Field(default=70, ge=20, le=180)
    recommended_phases: list[PhaseTiming] = Field(default_factory=list)
    preempted_for_vehicle_id: str | None = None
    reason: str = "adaptive_cycle"
    updated_at: datetime = Field(default_factory=_utc_now)


class SignalOverrideRequest(BaseModel):
    """Manual or preemption signal override payload."""

    model_config = ConfigDict(extra="forbid")

    mode: SignalControlMode
    force_green_direction: Direction | None = None
    duration_sec: int | None = Field(default=None, ge=5, le=120)
    reason: str = "operator_override"
