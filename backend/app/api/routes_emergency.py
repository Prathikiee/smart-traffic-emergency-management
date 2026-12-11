"""Emergency alert, NetworkX route ingestion, preemption, and V2V feed routes."""

import uuid

from fastapi import APIRouter, HTTPException, Query, Request, status

from traffic_contracts import (
    EmergencyAlert,
    EmergencyDispatchPayload,
    EmergencyStatus,
    EmergencyTriggerRequest,
    V2VMessage,
    WsEventType,
)

router = APIRouter(prefix="/api/v1", tags=["Emergency & V2V"])


@router.post(
    "/emergency/dispatch",
    response_model=EmergencyDispatchPayload,
    status_code=status.HTTP_201_CREATED,
)
async def dispatch_emergency(payload: EmergencyTriggerRequest, request: Request) -> EmergencyDispatchPayload:
    """Register an emergency dispatch trigger from the UI or demo controller."""
    store = request.app.state.store
    ws_manager = request.app.state.ws_manager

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
    )
    await store.upsert_emergency(alert=alert)
    await ws_manager.broadcast(WsEventType.EMERGENCY_ALERT, alert.model_dump(mode="json"))

    return EmergencyDispatchPayload(alert=alert, route=None, v2v_messages=[])


@router.post("/emergency/telemetry")
async def ingest_emergency_telemetry(payload: EmergencyDispatchPayload, request: Request) -> dict:
    """Ingest emergency vehicle state, NetworkX route, and V2V alerts from emergency_module."""
    store = request.app.state.store
    ws_manager = request.app.state.ws_manager

    preempted, released = await store.upsert_emergency(
        alert=payload.alert,
        route=payload.route,
        v2v_messages=payload.v2v_messages,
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


@router.post("/emergency/{vehicle_id}/clear")
async def clear_emergency(vehicle_id: str, request: Request) -> dict:
    """Clear an emergency vehicle and restore preempted intersections."""
    store = request.app.state.store
    ws_manager = request.app.state.ws_manager

    released = await store.clear_emergency(vehicle_id)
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
