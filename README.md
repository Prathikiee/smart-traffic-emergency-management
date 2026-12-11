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

### 4. Module-Specific Setup (Independent Workspaces)
- **Pooja (`cv_module/`)**:
  ```powershell
  pip install -r .\cv_module\requirements.txt
  python -m cv_module.src.runner --source 0 --intersection INT-01
  ```
- **Medha (`emergency_module/`)**:
  ```powershell
  pip install -r .\emergency_module\requirements.txt
  python -m emergency_module.src.runner --backend-url http://127.0.0.1:8000
  ```
- **Manvitha (`frontend/`)**:
  ```powershell
  cd frontend
  npm install
  npm run dev
  ```
- **SUMO Simulation (`simulation/`, Optional)**:
  Install Eclipse SUMO for Windows, set `$env:SUMO_HOME`, and build the `.net.xml` network:
  ```powershell
  cd simulation
  netconvert --node-files=city_grid.nod.xml --edge-files=city_grid.edg.xml --output-file=city_grid.net.xml --tls.guess=true
  ```

---

## Running Tests
```powershell
python -m pytest -v
```
