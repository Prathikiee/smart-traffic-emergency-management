# AI-Powered Adaptive Traffic Management & Emergency Vehicle Priority System

A modular, contract-first 24-hour hackathon platform integrating **FastAPI**, **React + Vite**, **OpenCV + YOLO**, **NetworkX**, **WebSockets**, and **SUMO** to optimize intersection green times dynamically and establish V2V-assisted emergency green-wave corridors.

---

## Team Module Ownership

| Developer | Directory | Scope |
| :--- | :--- | :--- |
| **Prathik** | `backend/`, `simulation/`, `config/` | FastAPI server, adaptive signal calculator, WebSockets, SUMO TraCI bridge |
| **Pooja** | `cv_module/` | OpenCV + YOLO vehicle detection and lane density telemetry |
| **Medha** | `emergency_module/` | Emergency trigger fusion, NetworkX dynamic routing, V2V alert broadcasting |
| **Manvitha** | `frontend/` | React + Vite + TypeScript command dashboard |
| **Shared** | `shared/` | Frozen Pydantic v2 contracts (`VehicleDetection`, `TrafficDensity`, `SignalTiming`, `EmergencyAlert`, `EmergencyRoute`, `V2VMessage`) |

---

## Documentation
- [System Architecture](docs/architecture.md)
- [REST & WebSocket API Contracts](docs/api_contracts.md)

---

## Windows Setup Instructions (PowerShell)

### Prerequisites
- **Python 3.11 or 3.12** (`python --version`)
- **Node.js 20+** (`node --version`) — needed only for `frontend/`
- **Eclipse SUMO** (optional, for closed-loop traffic simulation)

### 1. Clone & Create Virtual Environment
```powershell
git clone <your-repo-url>
cd smart-traffic-emergency-management
Copy-Item .env.example .env

python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
```

### 2. Install Core Backend & Shared Dependencies
```powershell
pip install -r requirements.txt
# Optional editable install of shared contracts if setuptools is present:
# pip install -e .\shared --no-build-isolation --no-deps
```

### 3. Run the FastAPI Backend (Prathik)
```powershell
$env:PYTHONPATH = ".;shared;backend"
python -m uvicorn app.main:app --app-dir backend --reload --host 0.0.0.0 --port 8000
```
Verify health endpoint in another PowerShell window:
```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/health
```
Interactive API documentation is available at `http://127.0.0.1:8000/docs`.

### 4. Start the CV Telemetry & Annotated Video Publisher (Pooja)
```powershell
pip install -r .\cv_module\requirements.txt
python -m cv_module.src.runner `
  --source "traffic video/Surveillance Camera Footage.mp4" `
  --intersection INT-01 `
  --source-id cam-int01 `
  --weights cv_module/models/yolo11n.pt `
  --device cpu `
  --backend-url http://127.0.0.1:8000 `
  --publish-video `
  --video-frame-every 2 `
  --jpeg-quality 80
```
- `--publish-video` encodes YOLO-annotated frames (bounding boxes, class labels, tracking IDs, and confidence scores) and publishes them to `POST /api/v1/camera/frames/{intersection_id}` alongside `TrafficDensity` telemetry.

### 5. Start the React Live Dashboard (Manvitha)
```powershell
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173` in your browser (Vite proxies `/api` and `/ws` to `http://localhost:8000`; set `VITE_PROXY_TARGET=http://127.0.0.1:<port>` if running the backend on a non-default port).

#### Selecting a Live Camera Feed on the Dashboard
1. Open the **LIVE CAMERA FEED** panel (visible on the Operations Center home view or via **Live Camera Feed** in the sidebar).
2. Click an intersection pill (`INT-01` through `INT-06`) or select an intersection from the **Intersection** dropdown. Intersections actively receiving frames display a green indicator.
3. Optionally pick a specific **Source** ID (or keep `Auto`) to stream `/api/v1/camera/stream/{intersection_id}` as live MJPEG video.
4. Status badges reflect real stream availability (`LIVE`, `WAITING FOR CAMERA`, `DISCONNECTED`, or `ERROR`), along with the latest frame ID, byte size, and timestamp from `GET /api/v1/camera/status`. Use **Reconnect** / **Retry Stream** to re-establish an interrupted feed.

#### Emergency Route, Simulated V2V & Signal Preemption Panels
- **Emergency Overview & Route Guidance**: Hydrates from `GET /api/v1/state`, `GET /api/v1/emergency/{identifier}/route`, `GET /api/v1/emergency/history`, and live `EMERGENCY_ALERT` / `ROUTE_UPDATE` WebSocket events to display active vs resolved emergencies, confidence, origin/approach, route cost, ETA per corridor intersection, avoided blocked edges, and canonical topology route highlights on **Traffic Visualization & Network Map**.
- **Simulated V2V Priority Coordination**: Connects `GET /api/v1/v2v/status` and `V2V_NOTIFICATION` events to render software-simulated warning (`HOLD_BEFORE_INTERSECTION`), yield (`YIELD_RIGHT` / `CLEAR_CENTER_LANE`), and cancellation (`CORRIDOR_CLEARED`) broadcasts explicitly labeled **SOFTWARE SIMULATION ONLY** (no physical radio hardware).
- **Signal Preemption Stage Monitor**: Distinguishes safety transition phases (`min_green_hold`, `pedestrian_clearance`, `yellow_clearance`, `all_red_clearance`) from confirmed **Priority Green** and post-resolution **Restored Adaptive** state across **Adaptive Signal Management** and intersection cards.

### 6. Additional Module Setup
- **Medha (`emergency_module/` — Dynamic Route Guidance & Simulated V2V)**:
  ```powershell
  pip install -r .\emergency_module\requirements.txt
  python -m emergency_module.src.runner --backend-url http://127.0.0.1:8000
  ```
  - All V2V warnings, yield instructions, and cancellation alerts in this repository are **software simulations** (`simulated: true`, `hardware_radio: false`) scoped to the canonical `CityTopology`; no real DSRC/C-V2X hardware radios or physical traffic signals are controlled.
- **SUMO Simulation (`simulation/`, Optional)**:
  Install Eclipse SUMO for Windows, set `$env:SUMO_HOME`, and build the `.net.xml` network:
  ```powershell
  cd simulation
  netconvert --node-files=city_grid.nod.xml --edge-files=city_grid.edg.xml --output-file=city_grid.net.xml --tls.guess=true
  ```

---

## Running Tests
```powershell
# Shared contracts, backend, and emergency routing/V2V tests
python -m pytest shared/tests backend/tests emergency_module/tests -v

# Frontend camera feed & contract tests + production build
cd frontend
npm test
npm run build
```
