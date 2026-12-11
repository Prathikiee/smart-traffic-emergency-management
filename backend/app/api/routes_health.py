"""Health-check, city topology, full snapshot, and edge weight routes."""

from fastapi import APIRouter, HTTPException, Request, status

from traffic_contracts import (
    CityTopology,
    DashboardSnapshot,
    EdgeWeight,
    EdgeWeightUpdateRequest,
    HealthStatus,
    WsEventType,
)

from ..config import get_settings

router = APIRouter(tags=["System & Health"])


@router.get("/api/health", response_model=HealthStatus)
async def get_health(request: Request) -> HealthStatus:
    """Primary service health check endpoint."""
    store = request.app.state.store
    ws_manager = request.app.state.ws_manager
    settings = get_settings()
    return HealthStatus(
        status="ok",
        service="smart-traffic-backend",
        version=settings.app_version,
        mode=store.mode,
        sim_running=store.sim_running,
        ws_clients=ws_manager.client_count,
        intersections_loaded=len(store.intersections),
        uptime_sec=store.uptime_sec,
    )


@router.get("/api/v1/topology", response_model=CityTopology)
async def get_topology(request: Request) -> CityTopology:
    """Return canonical city grid topology shared across all modules."""
    return request.app.state.store.topology


@router.get("/api/v1/state", response_model=DashboardSnapshot)
async def get_state_snapshot(request: Request) -> DashboardSnapshot:
    """Return complete current traffic, signal, emergency, and V2V state."""
    return await request.app.state.store.get_snapshot()


@router.get("/api/v1/network/weights", response_model=dict[str, EdgeWeight])
async def get_network_weights(request: Request) -> dict[str, EdgeWeight]:
    """Return congestion-adjusted road edge weights for NetworkX routing."""
    store = request.app.state.store
    return {k: v.model_copy(deep=True) for k, v in store.edge_weights.items()}


@router.patch("/api/v1/network/edges/{edge_id}")
async def update_network_edge(
    edge_id: str,
    payload: EdgeWeightUpdateRequest,
    request: Request,
) -> dict:
    """Update congestion or blockage status of a road edge and recalculate active routes."""
    store = request.app.state.store
    ws_manager = request.app.state.ws_manager
    graph_router = request.app.state.graph_router
    v2v_engine = request.app.state.v2v_engine
    signal_engine = request.app.state.signal_engine

    try:
        updated_edge = await store.update_edge_weight(edge_id, payload)
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown edge_id '{edge_id}'",
        ) from exc

    recalc = await store.recalculate_active_routes(
        graph_router=graph_router,
        v2v_engine=v2v_engine,
        signal_engine=signal_engine,
        reason=payload.reason or f"edge_update:{edge_id}",
    )

    for route in recalc["updated_routes"]:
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

    return {
        "edge_weight": updated_edge.model_dump(mode="json"),
        "rerouted_vehicles": [r.vehicle_id for r in recalc["updated_routes"]],
        "updated_routes": [r.model_dump(mode="json") for r in recalc["updated_routes"]],
        "v2v_alerts_emitted": len(recalc["v2v_messages"]),
        "unreachable_alerts": recalc["unreachable_alerts"],
    }
