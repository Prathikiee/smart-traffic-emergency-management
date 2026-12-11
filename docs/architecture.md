# System Architecture

## 1. Overview
The **AI-Powered Adaptive Traffic Management and Emergency Vehicle Priority System** uses a **contract-first, process-isolated monorepo** designed for parallel development across four team members:

| Developer | Module | Responsibilities |
| :--- | :--- | :--- |
| **Prathik** | `backend/`, `simulation/`, `config/` | FastAPI hub, in-memory `TrafficStateStore`, `AdaptiveSignalEngine`, WebSocket broadcasting, SUMO TraCI integration |
| **Pooja** | `cv_module/` | OpenCV + YOLO vehicle detection, lane ROI vehicle counting, PCU load & `TrafficDensity` emission |
| **Medha** | `emergency_module/` | Emergency trigger fusion, NetworkX congestion-aware dynamic routing, green-wave ETA lookahead, V2V radius alerts |
| **Manvitha** | `frontend/` | React + Vite + TypeScript command center consuming REST APIs and live WebSocket updates |

All modules share **zero internal runtime dependencies** and communicate solely through canonical Pydantic v2 models in `shared/traffic_contracts/` and the canonical city graph in `config/city_grid.json`.

---

## 2. Component Architecture

```mermaid
flowchart LR
    subgraph CV["cv_module (Pooja)"]
        CAM["Video / Camera Stream"] --> YOLO["OpenCV + YOLO"]
        YOLO --> DENS["ROI & PCU Density Scorer"]
    end

    subgraph EM["emergency_module (Medha)"]
        NX["NetworkX Dynamic Router"]
        PRE["Corridor Preemption Planner"]
        V2V["V2V Radius & Lane Alerts"]
    end

    subgraph BE["backend - FastAPI :8000 (Prathik)"]
        API["REST API (/api/health, /api/v1/*)"]
        STORE["TrafficStateStore"]
        SIG["AdaptiveSignalEngine"]
        WSM["WebSocket ConnectionManager"]
        SIM["Mock / SUMO TraCI Bridge"]
    end

    subgraph FE["frontend - React + Vite :5173 (Manvitha)"]
        UI["City Map, Signal Timings, Emergency & V2V Feed"]
    end

    DENS -- "POST /api/v1/telemetry/cv" --> API
    API --> STORE
    SIM <-- "TraCI Step & Phase Override" --> STORE
    STORE --> SIG --> STORE
    STORE -- "GET /api/v1/network/weights" --> NX
    NX --> PRE --> V2V
    V2V -- "POST /api/v1/emergency/telemetry" --> API
    STORE --> WSM
    WSM -- "WS /ws/dashboard" --> UI
    UI -- "REST Hydration & Controls" --> API
```

---

## 3. Data Flow

```mermaid
sequenceDiagram
    participant CV as cv_module
    participant BE as FastAPI Backend
    participant EM as emergency_module
    participant FE as React Frontend

    CV->>BE: POST /api/v1/telemetry/cv (TrafficDensity)
    BE->>BE: Update intersection density & edge weights
    BE->>BE: AdaptiveSignalEngine computes green split [15s..45s]
    BE-->>FE: WS DENSITY_UPDATE + SIGNAL_UPDATE

    EM->>BE: GET /api/v1/network/weights
    EM->>EM: NetworkX routes around high-density edges
    EM->>BE: POST /api/v1/emergency/telemetry (EmergencyAlert, EmergencyRoute, V2VMessage[])
    BE->>BE: Lock green wave on corridor intersections (preemption_required=true)
    BE-->>FE: WS EMERGENCY_ALERT + ROUTE_UPDATE + V2V_NOTIFICATION + SIGNAL_UPDATE
```

---

## 4. Canonical ID Alignment (`config/city_grid.json`)
- **Intersections**: `INT-01` .. `INT-06` (`3x2` urban grid, 400m block spacing).
- **Approaches**: `<INTERSECTION_ID>_<LEG_DIRECTION>` (e.g., `INT-01_E` represents traffic entering `INT-01` from its East leg along `EDGE_02_01`).
- **Edges**: `EDGE_<FROM>_<TO>` (e.g., `EDGE_04_05` connects `INT-04` to `INT-05`).
- SUMO node/edge/TLS IDs match `config/city_grid.json` 1-to-1 so `backend`, `cv_module`, `emergency_module`, `simulation`, and `frontend` share exact identifiers.

---

## 5. Adaptive Signal Engine Summary
- Uses Passenger Car Unit (PCU) demand per directional phase (`NS` vs `EW`).
- Allocates effective green budget (`cycle_sec - 2 * clearance_sec`) proportionally within `[min_green_sec=15, max_green_sec=45]`.
- Emergency green-wave overrides place intersections along `EmergencyRoute.upcoming_intersections` with `preemption_required=true` into `SignalControlMode.PREEMPTED` until cleared via `POST /api/v1/emergency/{vehicle_id}/clear`.
