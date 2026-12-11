"""Adaptive signal recommendation and manual override routes."""

from fastapi import APIRouter, HTTPException, Request, status

from traffic_contracts import (
    AdaptiveTimingRecommendation,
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

    try:
        updated_signal = await store.apply_signal_override(intersection_id, override)
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Intersection '{intersection_id}' not found",
        ) from exc

    state = store.intersections[intersection_id]
    await ws_manager.broadcast(
        WsEventType.SIGNAL_UPDATE,
        {
            "signal": updated_signal.model_dump(mode="json"),
            "recommendation": (
                state.latest_recommendation.model_dump(mode="json")
                if state.latest_recommendation
                else None
            ),
        },
    )
    return updated_signal
