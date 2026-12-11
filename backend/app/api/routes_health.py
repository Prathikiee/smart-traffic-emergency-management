"""Health-check, city topology, full snapshot, and edge weight routes."""

from fastapi import APIRouter, Request

from traffic_contracts import CityTopology, DashboardSnapshot, EdgeWeight, HealthStatus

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
