"""Computer vision telemetry ingestion and intersection query routes."""

from fastapi import APIRouter, HTTPException, Request, status

from traffic_contracts import (
    AdaptiveTimingRecommendation,
    IntersectionLiveState,
    TrafficDensity,
    WsEventType,
)

router = APIRouter(prefix="/api/v1", tags=["Telemetry & Intersections"])


@router.post("/telemetry/cv")
async def ingest_cv_telemetry(payload: TrafficDensity, request: Request) -> dict:
    """Ingest structured vehicle detection & density data from the CV module."""
    store = request.app.state.store
    signal_engine = request.app.state.signal_engine
    ws_manager = request.app.state.ws_manager

    if payload.intersection_id not in store.intersections:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown intersection_id '{payload.intersection_id}'",
        )

    recommendation: AdaptiveTimingRecommendation = signal_engine.recommend(payload)
    live_state = await store.apply_cv_telemetry(payload, recommendation=recommendation)

    await ws_manager.broadcast(
        WsEventType.DENSITY_UPDATE,
        {
            "intersection_id": live_state.config.intersection_id,
            "approaches": {k.value: v.model_dump(mode="json") for k, v in live_state.approaches.items()},
            "avg_density": live_state.avg_density,
            "congestion_level": live_state.congestion_level.value,
        },
    )
    await ws_manager.broadcast(
        WsEventType.SIGNAL_UPDATE,
        {
            "signal": live_state.signal.model_dump(mode="json"),
            "recommendation": recommendation.model_dump(mode="json"),
        },
    )

    return {
        "accepted": True,
        "intersection_id": payload.intersection_id,
        "recommendation": recommendation.model_dump(mode="json"),
        "emergency_triggered": len(payload.emergency_sightings) > 0,
    }


@router.get("/intersections", response_model=list[IntersectionLiveState])
async def list_intersections(request: Request) -> list[IntersectionLiveState]:
    """List live density and signal state for all intersections."""
    store = request.app.state.store
    return [state.model_copy(deep=True) for state in store.intersections.values()]


@router.get("/intersections/{intersection_id}", response_model=IntersectionLiveState)
async def get_intersection(intersection_id: str, request: Request) -> IntersectionLiveState:
    """Retrieve live state for a specific intersection."""
    state = request.app.state.store.intersections.get(intersection_id)
    if state is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Intersection '{intersection_id}' not found",
        )
    return state.model_copy(deep=True)
