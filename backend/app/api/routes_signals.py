"""Adaptive signal recommendation and manual override routes."""

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request, status

from traffic_contracts import (
    AdaptiveTimingRecommendation,
    Direction,
    SignalColor,
    SignalOverrideRequest,
    SignalTiming,
    WsEventType,
)

router = APIRouter(prefix="/api/v1/signals", tags=["Adaptive Signals"])


@router.get("/recommendations", response_model=dict[str, AdaptiveTimingRecommendation])
async def list_recommendations(request: Request) -> dict[str, AdaptiveTimingRecommendation]:
    """Return latest computed adaptive green splits per intersection."""
    store = request.app.state.store
    return {
        int_id: state.latest_recommendation.model_copy(deep=True)
        for int_id, state in store.intersections.items()
        if state.latest_recommendation is not None
    }


@router.post("/{intersection_id}/override", response_model=SignalTiming)
async def override_signal(
    intersection_id: str,
    override: SignalOverrideRequest,
    request: Request,
) -> SignalTiming:
    """Apply an operator or preemption override to a specific intersection signal."""
    store = request.app.state.store
    ws_manager = request.app.state.ws_manager

    state = store.intersections.get(intersection_id)
    if state is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Intersection '{intersection_id}' not found",
        )

    state.signal.control_mode = override.mode
    state.signal.reason = override.reason
    state.signal.updated_at = datetime.now(timezone.utc)

    if override.force_green_direction is not None:
        ns_green = override.force_green_direction in (Direction.N, Direction.S)
        state.signal.current_phase_id = "NS" if ns_green else "EW"
        state.signal.phase_colors = {
            Direction.N: SignalColor.GREEN if ns_green else SignalColor.RED,
            Direction.S: SignalColor.GREEN if ns_green else SignalColor.RED,
            Direction.E: SignalColor.RED if ns_green else SignalColor.GREEN,
            Direction.W: SignalColor.RED if ns_green else SignalColor.GREEN,
        }
    if override.duration_sec is not None:
        state.signal.remaining_sec = float(override.duration_sec)

    await ws_manager.broadcast(
        WsEventType.SIGNAL_UPDATE,
        {
            "signal": state.signal.model_dump(mode="json"),
            "recommendation": (
                state.latest_recommendation.model_dump(mode="json")
                if state.latest_recommendation
                else None
            ),
        },
    )
    return state.signal.model_copy(deep=True)
