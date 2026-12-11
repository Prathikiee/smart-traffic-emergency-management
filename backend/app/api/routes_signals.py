"""Adaptive signal recommendation, safe preemption, transition advance, and override routes."""

from fastapi import APIRouter, HTTPException, Request, status

from traffic_contracts import (
    AdaptiveTimingRecommendation,
    EmergencyPriorityRequest,
    SignalAdvanceRequest,
    SignalOverrideRequest,
    SignalTiming,
    WsEventType,
)

router = APIRouter(prefix="/api/v1/signals", tags=["Adaptive Signals"])
HTTP_422_STATUS = getattr(status, "HTTP_422_UNPROCESSABLE_CONTENT", 422)


@router.get("/recommendations", response_model=dict[str, AdaptiveTimingRecommendation])
async def list_recommendations(request: Request) -> dict[str, AdaptiveTimingRecommendation]:
    """Return latest computed adaptive green splits per intersection."""
    store = request.app.state.store
    return {
        int_id: state.latest_recommendation.model_copy(deep=True)
        for int_id, state in store.intersections.items()
        if state.latest_recommendation is not None
    }


@router.get("/preemptions")
async def get_preemption_state(request: Request) -> dict:
    """Return active signal preemptions, queued emergency requests, and audit history."""
    store = request.app.state.store
    return await store.get_preemption_status()


@router.post("/preempt")
async def request_signal_preemption(
    payload: EmergencyPriorityRequest,
    request: Request,
) -> dict:
    """Request safe signal priority for an emergency vehicle approach."""
    store = request.app.state.store
    signal_engine = request.app.state.signal_engine
    ws_manager = request.app.state.ws_manager

    if payload.intersection_id not in store.intersections:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Intersection '{payload.intersection_id}' not found",
        )

    result = await store.request_signal_priority(payload, signal_engine=signal_engine)
    if not result["accepted"]:
        raise HTTPException(
            status_code=HTTP_422_STATUS,
            detail=result["reason"],
        )

    signal: SignalTiming | None = result["signal"]
    if result.get("signal_changed") and signal is not None:
        state = store.intersections[payload.intersection_id]
        await ws_manager.broadcast(
            WsEventType.SIGNAL_UPDATE,
            {
                "signal": signal.model_dump(mode="json"),
                "recommendation": (
                    state.latest_recommendation.model_dump(mode="json")
                    if state.latest_recommendation
                    else None
                ),
            },
        )

    return {
        "accepted": result["accepted"],
        "status": result["status"],
        "reason": result["reason"],
        "intersection_id": result["intersection_id"],
        "vehicle_id": result["vehicle_id"],
        "target_approach_id": result.get("target_approach_id"),
        "target_phase_id": result.get("target_phase_id"),
        "signal": signal.model_dump(mode="json") if signal is not None else None,
    }


@router.post("/advance")
async def advance_signal_timers(
    payload: SignalAdvanceRequest,
    request: Request,
) -> dict:
    """Advance signal safety transitions and phase timers by ``elapsed_sec``."""
    store = request.app.state.store
    signal_engine = request.app.state.signal_engine
    ws_manager = request.app.state.ws_manager

    changed_signals = await store.advance_signal_transitions(
        elapsed_sec=payload.elapsed_sec,
        signal_engine=signal_engine,
    )
    for sig in changed_signals:
        state = store.intersections.get(sig.intersection_id)
        await ws_manager.broadcast(
            WsEventType.SIGNAL_UPDATE,
            {
                "signal": sig.model_dump(mode="json"),
                "recommendation": (
                    state.latest_recommendation.model_dump(mode="json")
                    if state and state.latest_recommendation
                    else None
                ),
            },
        )

    return {
        "elapsed_sec": payload.elapsed_sec,
        "updated_intersections": [s.intersection_id for s in changed_signals],
        "signals": [s.model_dump(mode="json") for s in changed_signals],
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
