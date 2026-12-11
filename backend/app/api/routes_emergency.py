"""Emergency alert, CV sighting ingestion, lifecycle, preemption, and V2V feed routes."""

import uuid

from fastapi import APIRouter, HTTPException, Query, Request, status

from traffic_contracts import (
    CVEmergencySightingRequest,
    EmergencyAlert,
    EmergencyDispatchPayload,
    EmergencyLifecycleUpdate,
    EmergencyRouteRequest,
    EmergencyStatus,
    EmergencyTriggerRequest,
    V2VMessage,
    WsEventType,
)

router = APIRouter(prefix="/api/v1", tags=["Emergency & V2V"])
HTTP_422_STATUS = getattr(status, "HTTP_422_UNPROCESSABLE_CONTENT", 422)


async def _broadcast_signal_updates(store, ws_manager, intersection_ids: list[str]) -> None:
    seen: set[str] = set()
    for int_id in intersection_ids:
        if int_id in seen:
            continue
        seen.add(int_id)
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


@router.post(
    "/emergency/dispatch",
    response_model=EmergencyDispatchPayload,
    status_code=status.HTTP_201_CREATED,
)
async def dispatch_emergency(payload: EmergencyTriggerRequest, request: Request) -> EmergencyDispatchPayload:
    """Register an emergency dispatch trigger and initiate congestion-aware routing and V2V."""
    store = request.app.state.store
    ws_manager = request.app.state.ws_manager
    emergency_detector = request.app.state.emergency_detector
    signal_engine = request.app.state.signal_engine
    graph_router = request.app.state.graph_router
    v2v_engine = request.app.state.v2v_engine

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
    dispatched = await store.dispatch_emergency_with_guidance(
        alert=alert,
        signal_engine=signal_engine,
        graph_router=graph_router,
        v2v_engine=v2v_engine,
    )
    stored_alert: EmergencyAlert = dispatched["alert"]
    route = dispatched["route"]
    v2v_messages: list[V2VMessage] = dispatched["v2v_messages"]
    preempted_ids: list[str] = dispatched["preempted_intersections"]

    await ws_manager.broadcast(WsEventType.EMERGENCY_ALERT, stored_alert.model_dump(mode="json"))
    await _broadcast_signal_updates(store, ws_manager, preempted_ids)
    if route is not None:
        await ws_manager.broadcast(WsEventType.ROUTE_UPDATE, route.model_dump(mode="json"))
    if v2v_messages:
        await ws_manager.broadcast(
            WsEventType.V2V_NOTIFICATION,
            {"alerts": [m.model_dump(mode="json") for m in v2v_messages]},
        )

    return EmergencyDispatchPayload(alert=stored_alert, route=route, v2v_messages=v2v_messages)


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
    graph_router = request.app.state.graph_router
    v2v_engine = request.app.state.v2v_engine

    preempted, released, preemption_results, effective_route, emitted_v2v = (
        await store.upsert_emergency(
            alert=payload.alert,
            route=payload.route,
            v2v_messages=payload.v2v_messages,
            signal_engine=signal_engine,
            graph_router=graph_router,
            v2v_engine=v2v_engine,
        )
    )

    await ws_manager.broadcast(WsEventType.EMERGENCY_ALERT, payload.alert.model_dump(mode="json"))
    if effective_route is not None:
        await ws_manager.broadcast(
            WsEventType.ROUTE_UPDATE, effective_route.model_dump(mode="json")
        )
    if emitted_v2v:
        await ws_manager.broadcast(
            WsEventType.V2V_NOTIFICATION,
            {"alerts": [m.model_dump(mode="json") for m in emitted_v2v]},
        )
    await _broadcast_signal_updates(store, ws_manager, [*preempted, *released])

    return {
        "accepted": True,
        "preempted_intersections": preempted,
        "released_intersections": released,
        "preemption_results": preemption_results,
        "route": effective_route.model_dump(mode="json") if effective_route else None,
        "alerts_broadcast": len(emitted_v2v),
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
    route_info = await store.get_emergency_route_info(identifier)
    return {
        "alert": alert.model_dump(mode="json"),
        "route": route_info["route"].model_dump(mode="json") if route_info and route_info["route"] else None,
        "route_status": route_info if route_info else None,
        "v2v_target_context": {
            "alert_id": v2v_ctx.alert_id,
            "vehicle_id": v2v_ctx.vehicle_id,
            "intersection_id": v2v_ctx.intersection_id,
            "approach_id": v2v_ctx.approach_id,
            "target_edge_ids": list(v2v_ctx.target_edge_ids),
            "target_intersection_ids": list(v2v_ctx.target_intersection_ids),
        },
    }


@router.get("/emergency/{identifier}/route")
async def get_emergency_route(identifier: str, request: Request) -> dict:
    """Return congestion-aware route guidance and metadata for an active emergency."""
    store = request.app.state.store
    info = await store.get_emergency_route_info(identifier)
    if info is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Active emergency '{identifier}' not found",
        )
    return {
        **info,
        "route": info["route"].model_dump(mode="json") if info["route"] is not None else None,
    }


@router.post("/emergency/{identifier}/route")
async def compute_emergency_route(
    identifier: str,
    payload: EmergencyRouteRequest,
    request: Request,
) -> dict:
    """Compute or recalculate congestion-aware route guidance and targeted V2V coordination."""
    store = request.app.state.store
    ws_manager = request.app.state.ws_manager
    signal_engine = request.app.state.signal_engine
    graph_router = request.app.state.graph_router
    v2v_engine = request.app.state.v2v_engine

    result = await store.compute_and_apply_route(
        identifier,
        graph_router=graph_router,
        v2v_engine=v2v_engine,
        signal_engine=signal_engine,
        origin_node=payload.origin_node,
        destination_node=payload.destination_node,
        speed_mps=payload.speed_mps,
        force=payload.force_recalculate,
        reason=payload.reason,
    )
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Active emergency '{identifier}' not found",
        )

    if result["reason"] in ("invalid_origin", "invalid_destination", "invalid_approach"):
        raise HTTPException(
            status_code=HTTP_422_STATUS,
            detail=result["detail"] or result["reason"],
        )

    route = result["route"]
    v2v_messages = result["v2v_messages"]
    if result["route_changed"] and route is not None:
        await ws_manager.broadcast(WsEventType.ROUTE_UPDATE, route.model_dump(mode="json"))
    if v2v_messages:
        await ws_manager.broadcast(
            WsEventType.V2V_NOTIFICATION,
            {"alerts": [m.model_dump(mode="json") for m in v2v_messages]},
        )
    if result["changed_intersections"]:
        await _broadcast_signal_updates(store, ws_manager, result["changed_intersections"])

    return {
        "vehicle_id": result["alert"].vehicle_id,
        "alert_id": result["alert"].alert_id,
        "reachable": result["reachable"],
        "route_changed": result["route_changed"],
        "reason": result["reason"],
        "detail": result["detail"],
        "route": route.model_dump(mode="json") if route is not None else None,
        "v2v_messages": [m.model_dump(mode="json") for m in v2v_messages],
    }


@router.post("/emergency/{identifier}/activate")
async def activate_emergency(
    identifier: str,
    request: Request,
    body: EmergencyLifecycleUpdate | None = None,
) -> EmergencyAlert:
    """Transition an active emergency to ``active`` (en_route), initiate route & V2V, and request signal priority."""
    store = request.app.state.store
    ws_manager = request.app.state.ws_manager
    signal_engine = request.app.state.signal_engine
    graph_router = request.app.state.graph_router
    v2v_engine = request.app.state.v2v_engine

    try:
        activated = await store.activate_emergency(
            identifier,
            reason=body.reason if body else None,
            origin_node=body.origin_node if body else None,
            destination_node=body.destination_node if body else None,
            speed_mps=body.speed_mps if body else None,
            signal_engine=signal_engine,
            graph_router=graph_router,
            v2v_engine=v2v_engine,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=HTTP_422_STATUS,
            detail=str(exc),
        ) from exc

    if activated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Active emergency '{identifier}' not found",
        )

    alert: EmergencyAlert = activated["alert"]
    preempted_signals = activated["preempted_signals"]
    route = activated["route"]
    v2v_messages = activated["v2v_messages"]
    duplicate_suppressed = activated["duplicate_suppressed"]

    if not duplicate_suppressed:
        await ws_manager.broadcast(WsEventType.EMERGENCY_ALERT, alert.model_dump(mode="json"))
        if preempted_signals:
            await _broadcast_signal_updates(
                store,
                ws_manager,
                [s.intersection_id for s in preempted_signals],
            )
    if route is not None and (activated["route_changed"] or not duplicate_suppressed):
        await ws_manager.broadcast(WsEventType.ROUTE_UPDATE, route.model_dump(mode="json"))
    if v2v_messages:
        await ws_manager.broadcast(
            WsEventType.V2V_NOTIFICATION,
            {"alerts": [m.model_dump(mode="json") for m in v2v_messages]},
        )
    return alert


@router.post("/emergency/{identifier}/resolve")
async def resolve_emergency(
    identifier: str,
    request: Request,
    body: EmergencyLifecycleUpdate | None = None,
) -> dict:
    """Resolve an active emergency, cancel active V2V yields, release signals, and notify clients."""
    store = request.app.state.store
    ws_manager = request.app.state.ws_manager
    signal_engine = request.app.state.signal_engine
    v2v_engine = request.app.state.v2v_engine

    resolved_alert, released, cancelled_v2v = await store.resolve_emergency(
        identifier,
        status_value=EmergencyStatus.CLEARED,
        reason=(body.reason if body and body.reason else "restored_adaptive_after_preemption"),
        signal_engine=signal_engine,
        v2v_engine=v2v_engine,
    )
    if resolved_alert is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Active emergency '{identifier}' not found",
        )

    await ws_manager.broadcast(WsEventType.EMERGENCY_ALERT, resolved_alert.model_dump(mode="json"))
    await _broadcast_signal_updates(store, ws_manager, released)
    if cancelled_v2v:
        await ws_manager.broadcast(
            WsEventType.V2V_NOTIFICATION,
            {"alerts": [m.model_dump(mode="json") for m in cancelled_v2v]},
        )

    return {
        "alert": resolved_alert.model_dump(mode="json"),
        "status": "resolved",
        "released_intersections": released,
        "cancelled_v2v_messages": [m.model_dump(mode="json") for m in cancelled_v2v],
    }


@router.post("/emergency/{vehicle_id}/clear")
async def clear_emergency(vehicle_id: str, request: Request) -> dict:
    """Clear an emergency vehicle, cancel active yields, and restore preempted intersections."""
    store = request.app.state.store
    ws_manager = request.app.state.ws_manager
    signal_engine = request.app.state.signal_engine
    v2v_engine = request.app.state.v2v_engine

    resolved_alert, released, cancelled_v2v = await store.resolve_emergency(
        vehicle_id,
        status_value=EmergencyStatus.CLEARED,
        reason="restored_adaptive_after_preemption",
        signal_engine=signal_engine,
        v2v_engine=v2v_engine,
    )
    if resolved_alert is not None:
        await ws_manager.broadcast(WsEventType.EMERGENCY_ALERT, resolved_alert.model_dump(mode="json"))

    await _broadcast_signal_updates(store, ws_manager, released)
    if cancelled_v2v:
        await ws_manager.broadcast(
            WsEventType.V2V_NOTIFICATION,
            {"alerts": [m.model_dump(mode="json") for m in cancelled_v2v]},
        )

    return {
        "vehicle_id": vehicle_id,
        "status": "cleared",
        "released_intersections": released,
        "cancelled_v2v_messages": [m.model_dump(mode="json") for m in cancelled_v2v],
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
    active_only: bool = Query(default=False),
    vehicle_id: str | None = Query(default=None),
    emergency_id: str | None = Query(default=None),
) -> list[V2VMessage]:
    """Return recent simulated V2V cooperative broadcast messages."""
    store = request.app.state.store
    msgs = list(store.recent_v2v_messages)
    if active_only:
        msgs = [m for m in msgs if m.status == "active"]
    if vehicle_id:
        msgs = [m for m in msgs if m.sender_vehicle_id == vehicle_id]
    if emergency_id:
        msgs = [
            m
            for m in msgs
            if m.emergency_id == emergency_id or m.alert_id == emergency_id
        ]
    return msgs[:limit]


@router.get("/v2v/status")
async def get_v2v_status(
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
) -> dict:
    """Return simulated V2V coordination summary and active target status."""
    store = request.app.state.store
    status_info = await store.get_v2v_status(limit=limit)
    return {
        "simulation_only": status_info["simulation_only"],
        "hardware_radio": status_info["hardware_radio"],
        "active_vehicle_count": status_info["active_vehicle_count"],
        "active_instruction_count": status_info["active_instruction_count"],
        "total_v2v_alerts_sent": status_info["total_v2v_alerts_sent"],
        "active_by_vehicle": {
            vid: {
                **entry,
                "messages": [m.model_dump(mode="json") for m in entry["messages"]],
            }
            for vid, entry in status_info["active_by_vehicle"].items()
        },
        "recent_messages": [m.model_dump(mode="json") for m in status_info["recent_messages"]],
    }
