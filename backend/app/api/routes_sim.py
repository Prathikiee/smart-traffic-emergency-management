"""Simulation mode and control routes."""

from fastapi import APIRouter, Request
from pydantic import BaseModel

from traffic_contracts import DataSourceMode, WsEventType

router = APIRouter(prefix="/api/v1/simulation", tags=["Simulation"])


class ModeChangeRequest(BaseModel):
    mode: DataSourceMode


class SimControlRequest(BaseModel):
    action: str


@router.post("/mode")
async def set_simulation_mode(payload: ModeChangeRequest, request: Request) -> dict:
    """Switch active telemetry source mode (mock, cv_live, sumo, hybrid)."""
    store = request.app.state.store
    ws_manager = request.app.state.ws_manager
    store.mode = payload.mode
    await ws_manager.broadcast(
        WsEventType.SYSTEM_STATUS,
        {"component": "backend", "status": "online", "detail": f"mode={payload.mode.value}"},
    )
    return {"mode": store.mode.value}


@router.post("/control")
async def control_simulation(payload: SimControlRequest, request: Request) -> dict:
    """Start, pause, step, or reset the simulation loop."""
    store = request.app.state.store
    if payload.action == "start":
        store.sim_running = True
    elif payload.action == "pause":
        store.sim_running = False
    elif payload.action == "step":
        store.sim_step += 1
    elif payload.action == "reset":
        store.sim_running = False
        store.sim_step = 0
    return {"sim_running": store.sim_running, "sim_step": store.sim_step}
