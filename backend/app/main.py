"""FastAPI application entrypoint for the Adaptive Traffic & Emergency Backend."""

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from traffic_contracts import WsEventType

from .api import (
    camera_router,
    emergency_router,
    health_router,
    signals_router,
    sim_router,
    telemetry_router,
)
from .config import Settings, get_settings, load_topology
from .services import AdaptiveSignalEngine, DynamicGraphRouter, EmergencyDetector, V2VEngine
from .services.signal_engine import SignalSafetyConfig
from .state import CameraFrameStore, TrafficStateStore
from .ws import ConnectionManager


def _init_state(app: FastAPI, settings: Settings) -> None:
    topology = load_topology(settings.topology_path)
    app.state.store = TrafficStateStore(topology=topology, mode=settings.data_source_mode)
    app.state.camera_store = CameraFrameStore(topology=topology)
    app.state.signal_engine = AdaptiveSignalEngine(
        cycle_sec=settings.default_cycle_sec,
        min_green_sec=settings.min_green_sec,
        max_green_sec=settings.max_green_sec,
        safety_config=SignalSafetyConfig(
            min_green_sec=float(settings.min_green_sec),
            yellow_sec=settings.yellow_sec,
            all_red_sec=settings.all_red_sec,
            pedestrian_clearance_sec=settings.pedestrian_clearance_sec,
            preemption_hold_sec=settings.preemption_hold_sec,
        ),
    )
    app.state.emergency_detector = EmergencyDetector(
        topology=topology,
        min_confidence=settings.emergency_min_confidence,
        max_sighting_age_sec=settings.emergency_max_sighting_age_sec,
        max_future_skew_sec=settings.emergency_max_future_skew_sec,
        untracked_cooldown_sec=settings.emergency_untracked_cooldown_sec,
    )
    app.state.graph_router = DynamicGraphRouter(topology=topology)
    app.state.v2v_engine = V2VEngine(topology=topology)
    app.state.ws_manager = ConnectionManager()


async def _signal_transition_loop(app: FastAPI, tick_interval_sec: float) -> None:
    """Advance signal safety clearances and broadcast changed signals."""
    while True:
        await asyncio.sleep(tick_interval_sec)
        store: TrafficStateStore = app.state.store
        signal_engine: AdaptiveSignalEngine = app.state.signal_engine
        ws_manager: ConnectionManager = app.state.ws_manager
        changed = await store.advance_signal_transitions(
            elapsed_sec=tick_interval_sec,
            signal_engine=signal_engine,
        )
        for sig in changed:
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


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    _init_state(app, settings)
    ticker_task = asyncio.create_task(
        _signal_transition_loop(app, settings.signal_tick_interval_sec)
    )
    try:
        yield
    finally:
        ticker_task.cancel()
        await asyncio.gather(ticker_task, return_exceptions=True)


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Pre-initialize state so direct TestClient(app) usage works even without lifespan context
    _init_state(app, settings)

    app.include_router(health_router)
    app.include_router(telemetry_router)
    app.include_router(camera_router)
    app.include_router(signals_router)
    app.include_router(emergency_router)
    app.include_router(sim_router)

    @app.websocket("/ws/dashboard")
    async def dashboard_websocket(
        websocket: WebSocket,
        topics: str | None = Query(default=None),
    ) -> None:
        topic_set = {t.strip() for t in topics.split(",") if t.strip()} if topics else None
        ws_manager: ConnectionManager = app.state.ws_manager
        store: TrafficStateStore = app.state.store

        await ws_manager.connect(websocket, topics=topic_set)
        try:
            snapshot = await store.get_snapshot()
            await ws_manager.send_personal(
                websocket,
                WsEventType.STATE_SNAPSHOT,
                snapshot.model_dump(mode="json"),
            )
            while True:
                # Keep socket open and allow ping/keepalive text frames from client
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            await ws_manager.disconnect(websocket)

    return app


app = create_app()
