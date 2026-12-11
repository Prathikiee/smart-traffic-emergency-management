"""Computer vision telemetry ingestion and intersection query routes."""

from fastapi import APIRouter, Header, HTTPException, Request, status

from traffic_contracts import (
    IntersectionLiveState,
    TrafficDensity,
    WsEventType,
)

router = APIRouter(prefix="/api/v1", tags=["Telemetry & Intersections"])
HTTP_422_STATUS = getattr(status, "HTTP_422_UNPROCESSABLE_CONTENT", 422)


def _resolve_source_kind(source_id: str, header_source: str | None) -> str:
    """Distinguish real CV telemetry from mock or simulation feeds."""
    if header_source is not None:
        normalized = header_source.strip().lower()
        if normalized in {"mock", "cv_live", "sumo"}:
            return normalized
        raise HTTPException(
            status_code=HTTP_422_STATUS,
            detail=(
                f"Invalid X-Telemetry-Source '{header_source}'. "
                "Expected one of: mock, cv_live, sumo."
            ),
        )
    if source_id.strip().lower().startswith("mock"):
        return "mock"
    return "cv_live"


def _validate_cv_payload(payload: TrafficDensity, state: IntersectionLiveState) -> None:
    """Validate semantic consistency of incoming CV telemetry against canonical topology."""
    if not payload.source_id.strip():
        raise HTTPException(
            status_code=HTTP_422_STATUS,
            detail="source_id must not be empty.",
        )

    configured_approaches = {cfg.approach_id: cfg for cfg in state.config.approaches}
    seen_approach_ids: set[str] = set()
    seen_directions: set[str] = set()

    for approach in payload.approaches:
        if approach.approach_id in seen_approach_ids:
            raise HTTPException(
                status_code=HTTP_422_STATUS,
                detail=f"Duplicate approach_id '{approach.approach_id}' in telemetry payload.",
            )
        seen_approach_ids.add(approach.approach_id)

        if approach.direction.value in seen_directions:
            raise HTTPException(
                status_code=HTTP_422_STATUS,
                detail=f"Duplicate direction '{approach.direction.value}' in telemetry payload.",
            )
        seen_directions.add(approach.direction.value)

        cfg = configured_approaches.get(approach.approach_id)
        if cfg is None:
            valid_ids = sorted(configured_approaches.keys())
            raise HTTPException(
                status_code=HTTP_422_STATUS,
                detail=(
                    f"Approach '{approach.approach_id}' is not configured for intersection "
                    f"'{payload.intersection_id}'. Valid approaches: {valid_ids}"
                ),
            )
        if approach.direction != cfg.direction:
            raise HTTPException(
                status_code=HTTP_422_STATUS,
                detail=(
                    f"Approach '{approach.approach_id}' expects direction '{cfg.direction.value}', "
                    f"got '{approach.direction.value}'."
                ),
            )

        if approach.vehicle_counts:
            if any(count < 0 for count in approach.vehicle_counts.values()):
                raise HTTPException(
                    status_code=HTTP_422_STATUS,
                    detail=f"Negative vehicle count in approach '{approach.approach_id}'.",
                )
            counts_sum = sum(approach.vehicle_counts.values())
            if counts_sum > approach.total_vehicles:
                raise HTTPException(
                    status_code=HTTP_422_STATUS,
                    detail=(
                        f"Approach '{approach.approach_id}' vehicle_counts sum ({counts_sum}) "
                        f"exceeds total_vehicles ({approach.total_vehicles})."
                    ),
                )

    for det in (*payload.detections, *payload.emergency_sightings):
        if det.approach_id != "unassigned" and det.approach_id not in configured_approaches:
            raise HTTPException(
                status_code=HTTP_422_STATUS,
                detail=(
                    f"Detection approach_id '{det.approach_id}' does not belong to "
                    f"intersection '{payload.intersection_id}'."
                ),
            )
        if det.bbox is not None and (det.bbox.x2 < det.bbox.x1 or det.bbox.y2 < det.bbox.y1):
            raise HTTPException(
                status_code=HTTP_422_STATUS,
                detail="Invalid bounding box geometry: x2 must be >= x1 and y2 >= y1.",
            )


@router.post("/telemetry/cv")
async def ingest_cv_telemetry(
    payload: TrafficDensity,
    request: Request,
    x_telemetry_source: str | None = Header(default=None, alias="X-Telemetry-Source"),
) -> dict:
    """Ingest structured vehicle detection & density data from the CV module."""
    store = request.app.state.store
    signal_engine = request.app.state.signal_engine
    ws_manager = request.app.state.ws_manager

    if not payload.intersection_id.strip():
        raise HTTPException(
            status_code=HTTP_422_STATUS,
            detail="intersection_id must not be empty.",
        )

    existing_state = store.intersections.get(payload.intersection_id)
    if existing_state is None:
        valid_intersections = sorted(store.intersections.keys())
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"Unknown intersection_id '{payload.intersection_id}'. "
                f"Valid intersections: {valid_intersections}"
            ),
        )

    _validate_cv_payload(payload, existing_state)
    source_kind = _resolve_source_kind(payload.source_id, x_telemetry_source)

    result = await store.apply_cv_telemetry(
        payload,
        signal_engine=signal_engine,
        source_kind=source_kind,
        skip_if_live_cv=(source_kind == "mock"),
    )
    live_state = result["live_state"]
    recommendation = result["recommendation"]

    if result["skipped"]:
        return {
            "accepted": False,
            "skipped": True,
            "reason": "live_cv_active",
            "intersection_id": payload.intersection_id,
            "telemetry_source": live_state.telemetry_source,
            "mode": store.mode.value,
        }

    if result["mode_changed"] or (source_kind == "cv_live" and result["source_activated"]):
        await ws_manager.broadcast(
            WsEventType.SYSTEM_STATUS,
            {
                "component": "telemetry",
                "status": "online",
                "mode": store.mode.value,
                "intersection_id": payload.intersection_id,
                "source_id": payload.source_id,
                "detail": f"mode={store.mode.value}, source={payload.source_id}, intersection={payload.intersection_id}",
            },
        )

    await ws_manager.broadcast(
        WsEventType.DENSITY_UPDATE,
        {
            "intersection_id": live_state.config.intersection_id,
            "approaches": {
                k.value: v.model_dump(mode="json") for k, v in live_state.approaches.items()
            },
            "avg_density": live_state.avg_density,
            "congestion_level": live_state.congestion_level.value,
            "total_detected_vehicles": live_state.total_detected_vehicles,
            "telemetry_source": live_state.telemetry_source,
            "last_source_id": live_state.last_source_id,
            "last_frame_id": live_state.last_frame_id,
            "mode": store.mode.value,
            "edge_weights": {
                k: v.model_dump(mode="json")
                for k, v in result["updated_edge_weights"].items()
            },
        },
    )
    await ws_manager.broadcast(
        WsEventType.SIGNAL_UPDATE,
        {
            "signal": live_state.signal.model_dump(mode="json"),
            "recommendation": recommendation.model_dump(mode="json") if recommendation else None,
        },
    )

    recalculated_routes = []
    if result["updated_edge_weights"] and store.active_routes:
        graph_router = request.app.state.graph_router
        v2v_engine = request.app.state.v2v_engine
        recalc = await store.recalculate_active_routes(
            graph_router=graph_router,
            v2v_engine=v2v_engine,
            signal_engine=signal_engine,
            reason=f"cv_congestion:{payload.intersection_id}",
        )
        recalculated_routes = recalc["updated_routes"]
        for route in recalculated_routes:
            await ws_manager.broadcast(WsEventType.ROUTE_UPDATE, route.model_dump(mode="json"))
        if recalc["v2v_messages"]:
            await ws_manager.broadcast(
                WsEventType.V2V_NOTIFICATION,
                {"alerts": [m.model_dump(mode="json") for m in recalc["v2v_messages"]]},
            )
        for int_id in recalc["changed_intersections"]:
            int_state = store.intersections.get(int_id)
            if int_state is not None:
                await ws_manager.broadcast(
                    WsEventType.SIGNAL_UPDATE,
                    {
                        "signal": int_state.signal.model_dump(mode="json"),
                        "recommendation": (
                            int_state.latest_recommendation.model_dump(mode="json")
                            if int_state.latest_recommendation
                            else None
                        ),
                    },
                )

    emg_result = {
        "created_alerts": [],
        "updated_alerts": [],
        "broadcast_alerts": [],
        "ignored_sightings": [],
        "duplicates_suppressed": 0,
        "active_emergency_ids": [],
    }
    if payload.emergency_sightings:
        emergency_detector = request.app.state.emergency_detector
        emg_result = await store.ingest_cv_emergency_sightings(
            intersection_id=payload.intersection_id,
            source_id=payload.source_id,
            frame_id=payload.frame_id,
            timestamp=payload.timestamp,
            sightings=payload.emergency_sightings,
            emergency_detector=emergency_detector,
        )
        for alert in emg_result["broadcast_alerts"]:
            await ws_manager.broadcast(
                WsEventType.EMERGENCY_ALERT,
                alert.model_dump(mode="json"),
            )

    emergency_triggered = (
        len(emg_result["created_alerts"]) > 0 or len(emg_result["updated_alerts"]) > 0
    )

    return {
        "accepted": True,
        "intersection_id": payload.intersection_id,
        "telemetry_source": live_state.telemetry_source,
        "mode": store.mode.value,
        "total_vehicles": live_state.total_detected_vehicles,
        "avg_density": live_state.avg_density,
        "congestion_level": live_state.congestion_level.value,
        "recommendation": recommendation.model_dump(mode="json") if recommendation else None,
        "emergency_triggered": emergency_triggered,
        "emergency_alerts_created": len(emg_result["created_alerts"]),
        "emergency_duplicates_suppressed": emg_result["duplicates_suppressed"],
        "emergency_sightings_ignored": emg_result["ignored_sightings"],
        "active_emergency_ids": emg_result["active_emergency_ids"],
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
