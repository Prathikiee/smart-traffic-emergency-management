# Computer Vision Traffic Detection Engine (`cv_module`)

This module implements CPU-friendly vehicle detection, persistent multi-object tracking, ROI-based lane counting, simplified traffic-density estimation, and backend telemetry publishing for the Smart Traffic & Emergency Management System.

## Features
- **Vehicle Detection (`src/detector.py`)**: Ultralytics YOLO + OpenCV inference for `car`, `bus`, `truck`, and `motorcycle`, with bounding-box/label/confidence rendering and graceful handling of missing model weights.
- **Emergency Vehicle Detection (`src/emergency.py`)**: Multi-cue ambulance visual detector (emergency roof beacon/lightbar + high-visibility livery contrast, rejecting plain white vans) with configurable `--emergency-conf`, optional fine-tuned `--emergency-weights`, and per-`track_id` duplicate suppression. Note: standard COCO `yolo11n.pt` does not include an `ambulance` class; for production-grade accuracy across diverse lighting/angles, provide fine-tuned emergency weights via `--emergency-weights`.
- **Vehicle Tracking (`src/tracker.py`)**: Persistent `track_id` assignment across frames using IoU + centroid matching to prevent double-counting the same vehicle across frames.
- **Lane-Wise Monitoring & Density Estimation (`src/density.py`)**: Polygon ROI assignment driven by `config/camera_rois.json` (no hardcoded camera geometry), per-lane/per-intersection/per-class totals, and timestamped `TrafficDensity` payloads.
- **Backend Integration (`src/client.py`)**: Publishes `TrafficDensity` to `POST /api/v1/telemetry/cv` using shared Pydantic contracts (`shared/traffic_contracts`) with safe retries and connection-failure handling.

## Simplified Density Proxy Disclaimer
Lane congestion is estimated using the simplified occupancy/density proxy:

```text
D_i = (N_i / C_i) * 100
```

Where `N_i` is the detected vehicle count in approach `i` and `C_i` is the configured estimated road capacity (configurable per ROI in `config/camera_rois.json` or via `--capacity`). Density is classified as:
- **Low**: `D_i < 35%`
- **Moderate**: `35% <= D_i < 70%`
- **High**: `D_i >= 70%`

> **Note:** This is a simplified occupancy/density proxy intended for real-time adaptive signal demonstration, **not** calibrated traffic flow or a scientifically validated traffic engineering measurement.

## Setup
1. Install dependencies from the repository root:
   ```bash
   pip install -r cv_module/requirements.txt
   ```
2. Place your YOLO weights file (e.g., `yolov8n.pt`) locally without committing it to Git (`.pt` files are gitignored).
3. Configure lane/approach ROI polygons and capacities in `cv_module/config/camera_rois.json`.

## Running the Pipeline

### Sample command with a video file (CPU)
```bash
python -m cv_module.src.runner \
  --source "traffic video/Surveillance Camera Footage.mp4" \
  --intersection INT-01 \
  --source-id cam-int01 \
  --weights cv_module/models/yolo11n.pt \
  --device cpu \
  --backend-url http://127.0.0.1:8000 \
  --display
```

### Publish live annotated JPEG frames to the backend stream
```bash
python -m cv_module.src.runner \
  --source "traffic video/Surveillance Camera Footage.mp4" \
  --intersection INT-01 \
  --source-id cam-int01 \
  --weights cv_module/models/yolo11n.pt \
  --backend-url http://127.0.0.1:8000 \
  --publish-video \
  --video-frame-every 2 \
  --jpeg-quality 80
```

### Dry-run without a running backend (save annotated video)
```bash
python -m cv_module.src.runner \
  --source cv_module/sample_videos/traffic.mp4 \
  --weights yolov8n.pt \
  --dry-run \
  --output-video annotated_out.mp4
```

### Webcam input
```bash
python -m cv_module.src.runner --source 0 --weights cv_module/models/yolo11n.pt --display
```

### Six-camera simultaneous pipeline (`INT-01` .. `INT-06`)
Launch all six configured traffic videos concurrently (each in an isolated worker process with its own tracker, frame counter, telemetry sender, and JPEG frame publisher):

```powershell
.\cv_module\run_six_cameras.ps1
```

Or run the multi-camera launcher directly:
```powershell
python -m cv_module.src.multi_runner --backend-url http://127.0.0.1:8000 --sample-every 3 --video-frame-every 2 --jpeg-quality 80
```

## Running Tests
Tests run on CPU without requiring a GPU, camera, or downloaded weights:
```bash
pytest cv_module/tests -v
```
