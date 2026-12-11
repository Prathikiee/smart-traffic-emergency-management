"""Emergency alert, CV sighting ingestion, lifecycle, preemption, and V2V feed routes."""

import uuid

from fastapi import APIRouter, HTTPException, Query, Request, status

from traffic_contracts import (
    CVEmergencySightingRequest,
    EmergencyAlert,
    EmergencyDispatchPayload,
    EmergencyLifecycleUpdate,
    EmergencyStatus,
    EmergencyTriggerRequest,
    V2VMessage,
    WsEventType,
)

router = APIRouter(prefix="/api/v1", tags=["Emergency & V2V"])
HTTP_422_STATUS = getattr(status, "HTTP_422_UNPROCESSABLE_CONTENT", 422)


@router.post(
    "/emergency/dispatch",
    response_model=EmergencyDispatchPayload,
    status_code=status.HTTP_201_CREATED,
)
async def dispatch_emergency(payload: EmergencyTriggerRequest, request: Request) -> EmergencyDispatchPayload:
    """Register an emergency dispatch trigger from the UI or demo controller."""
    store = request.app.state.store
    ws_manager = request.app.state.ws_manager
    emergency_detector = request.app.state.emergency_detector

    origin = store.intersections.get(payload.origin_node)
    destination = store.intersections.get(payload.destination_node)
    if origin is None or destination is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="origin_node or destination_node does not exist in city topology",
        )

    vehicle_id = payload.vehicle_id or f"AMB-{uuid.uuid4().hex[:6].upper()}"
    alert = EmergencyAlert(
        alert_id=f"EMG-{uuid.uuid4().hex[:6].upper()}",
        vehicle_id=vehicle_id,
        vehicle_type=payload.vehicle_type,
        status=EmergencyStatus.DISPATCHED,
        position=origin.config.position,
        origin_node=payload.origin_node,
        destination_node=payload.destination_node,
        speed_mps=payload.speed_mps,
        detected_by="manual",
        intersection_id=payload.origin_node,
        lifecycle_state="active",
        target_edge_ids=list(emergency_detector.resolve_target_edges(payload.origin_node)),
    )
    await store.upsert_emergency(alert=alert)
    await ws_manager.broadcast(WsEventType.EMERGENCY_ALERT, alert.model_dump(mode="json"))

    return EmergencyDispatchPayload(alert=alert, route=None, v2v_messages=[])


@router.post("/emergency/sightings")
async def ingest_cv_emergency_sightings(
    payload: CVEmergencySightingRequest,
    request: Request,
) -> dict:
    """Ingest and validate CV emergency sightings directly, suppressing duplicates."""
    store = request.app.state.store
    ws_manager = request.app.state.ws_manager
    emergency_detector = request.app.state.emergency_detector

    if payload.intersection_id not in store.intersections:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown intersection_id '{payload.intersection_id}'",
        )

    result = await store.ingest_cv_emergency_sightings(
        intersection_id=payload.intersection_id,
        source_id=payload.source_id,
        frame_id=payload.frame_id,
        timestamp=payload.timestamp,
        sightings=payload.sightings,
        emergency_detector=emergency_detector,
    )

    if not result["created_alerts"] and not result["updated_alerts"] and result["ignored_sightings"]:
        raise HTTPException(
            status_code=HTTP_422_STATUS,
            detail={
                "message": "No valid emergency sightings accepted.",
                "ignored_sightings": result["ignored_sightings"],
            },
        )

    for alert in result["broadcast_alerts"]:
        await ws_manager.broadcast(WsEventType.EMERGENCY_ALERT, alert.model_dump(mode="json"))

    return {
        "accepted": True,
        "created_alerts": [a.model_dump(mode="json") for a in result["created_alerts"]],
        "updated_alerts": [a.model_dump(mode="json") for a in result["updated_alerts"]],
        "duplicates_suppressed": result["duplicates_suppressed"],
        "ignored_sightings": result["ignored_sightings"],
        "active_emergency_ids": result["active_emergency_ids"],
    }


@router.post("/emergency/telemetry")
async def ingest_emergency_telemetry(payload: EmergencyDispatchPayload, request: Request) -> dict:
    """Ingest emergency vehicle state, NetworkX route, and V2V alerts from emergency_module."""
    store = request.app.state.store
    ws_manager = request.app.state.ws_manager
    signal_engine = request.app.state.signal_engine

    preempted, released, preemption_results = await store.upsert_emergency(
        alert=payload.alert,
        route=payload.route,
        v2v_messages=payload.v2v_messages,
        signal_engine=signal_engine,
    )

    await ws_manager.broadcast(WsEventType.EMERGENCY_ALERT, payload.alert.model_dump(mode="json"))
    if payload.route is not None:
        await ws_manager.broadcast(WsEventType.ROUTE_UPDATE, payload.route.model_dump(mode="json"))
    if payload.v2v_messages:
        await ws_manager.broadcast(
            WsEventType.V2V_NOTIFICATION,
            {"alerts": [m.model_dump(mode="json") for m in payload.v2v_messages]},
        )
    for int_id in (*preempted, *released):
        state = store.intersections.get(int_id)
        if state is not None:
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

    return {
        "accepted": True,
        "preempted_intersections": preempted,
        "released_intersections": released,
        "preemption_results": preemption_results,
        "alerts_broadcast": len(payload.v2v_messages),
    }


@router.get("/emergency/active")
async def get_active_emergencies(request: Request) -> dict:
    """Return active emergency vehicles and their computed routes."""
    store = request.app.state.store
    return {
        "vehicles": [v.model_copy(deep=True) for v in store.active_emergencies.values()],
        "routes": {k: r.model_copy(deep=True) for k, r in store.active_routes.items()},
    }


@router.get("/emergency/history")
async def get_emergency_history(
    request: Request,
    limit: int = Query(default=50, ge=1, le=50),
) -> list[EmergencyAlert]:
    """Return recently resolved emergency events."""
    store = request.app.state.store
    return await store.get_resolved_emergencies(limit=limit)


@router.get("/emergency/{identifier}")
async def get_emergency_detail(identifier: str, request: Request) -> dict:
    """Return a single active or resolved emergency alert plus V2V target context."""
    store = request.app.state.store
    emergency_detector = request.app.state.emergency_detector

    alert = await store.get_emergency(identifier)
    if alert is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Emergency '{identifier}' not found",
        )

    v2v_ctx = emergency_detector.build_v2v_target_context(alert)
    return {
        "alert": alert.model_dump(mode="json"),
        "v2v_target_context": {
            "alert_id": v2v_ctx.alert_id,
            "vehicle_id": v2v_ctx.vehicle_id,
            "intersection_id": v2v_ctx.intersection_id,
            "approach_id": v2v_ctx.approach_id,
            "target_edge_ids": list(v2v_ctx.target_edge_ids),
            "target_intersection_ids": list(v2v_ctx.target_intersection_ids),
        },
    }


@router.post("/emergency/{identifier}/activate")
async def activate_emergency(
    identifier: str,
    request: Request,
    body: EmergencyLifecycleUpdate | None = None,
) -> EmergencyAlert:
    """Transition an active emergency to ``active`` (en_route) and request signal priority."""
    store = request.app.state.store
    ws_manager = request.app.state.ws_manager
    signal_engine = request.app.state.signal_engine

    activated = await store.activate_emergency(
        identifier,
        reason=body.reason if body else None,
        signal_engine=signal_engine,
    )
    if activated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Active emergency '{identifier}' not found",
        )

    alert: EmergencyAlert = activated["alert"]
    preempted_signal = activated["preempted_signal"]

    await ws_manager.broadcast(WsEventType.EMERGENCY_ALERT, alert.model_dump(mode="json"))
    if preempted_signal is not None:
        state = store.intersections.get(preempted_signal.intersection_id)
        await ws_manager.broadcast(
            WsEventType.SIGNAL_UPDATE,
            {
                "signal": preempted_signal.model_dump(mode="json"),
                "recommendation": (
                    state.latest_recommendation.model_dump(mode="json")
                    if state and state.latest_recommendation
                    else None
                ),
            },
        )
    return alert


@router.post("/emergency/{identifier}/resolve")
async def resolve_emergency(
    identifier: str,
    request: Request,
    body: EmergencyLifecycleUpdate | None = None,
) -> dict:
    """Resolve an active emergency, release preempted signals, and notify dashboard clients."""
    store = request.app.state.store
    ws_manager = request.app.state.ws_manager
    signal_engine = request.app.state.signal_engine

    resolved_alert, released = await store.resolve_emergency(
        identifier,
        status_value=EmergencyStatus.CLEARED,
        reason=(body.reason if body and body.reason else "restored_adaptive_after_preemption"),
        signal_engine=signal_engine,
    )
    if resolved_alert is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Active emergency '{identifier}' not found",
        )

    await ws_manager.broadcast(WsEventType.EMERGENCY_ALERT, resolved_alert.model_dump(mode="json"))
    for int_id in released:
        state = store.intersections.get(int_id)
        if state is not None:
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

    return {
        "alert": resolved_alert.model_dump(mode="json"),
        "status": "resolved",
        "released_intersections": released,
    }


@router.post("/emergency/{vehicle_id}/clear")
async def clear_emergency(vehicle_id: str, request: Request) -> dict:
    """Clear an emergency vehicle and restore preempted intersections."""
    store = request.app.state.store
    ws_manager = request.app.state.ws_manager
    signal_engine = request.app.state.signal_engine

    resolved_alert, released = await store.resolve_emergency(
        vehicle_id,
        status_value=EmergencyStatus.CLEARED,
        reason="restored_adaptive_after_preemption",
        signal_engine=signal_engine,
    )
    if resolved_alert is not None:
        await ws_manager.broadcast(WsEventType.EMERGENCY_ALERT, resolved_alert.model_dump(mode="json"))

    for int_id in released:
        state = store.intersections.get(int_id)
        if state is not None:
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

    return {
        "vehicle_id": vehicle_id,
        "status": "cleared",
        "released_intersections": released,
    }


@router.post("/v2v/alerts", status_code=status.HTTP_202_ACCEPTED)
async def ingest_v2v_alerts(messages: list[V2VMessage], request: Request) -> dict:
    """Ingest standalone V2V notification batch from emergency_module."""
    store = request.app.state.store
    ws_manager = request.app.state.ws_manager
    count = await store.add_v2v_messages(messages)
    if messages:
        await ws_manager.broadcast(
            WsEventType.V2V_NOTIFICATION,
            {"alerts": [m.model_dump(mode="json") for m in messages]},
        )
    return {"count": count}


@router.get("/v2v/alerts", response_model=list[V2VMessage])
async def list_v2v_alerts(
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
) -> list[V2VMessage]:
    """Return recent V2V cooperative broadcast messages."""
    store = request.app.state.store
    return list(store.recent_v2v_messages)[:limit]
