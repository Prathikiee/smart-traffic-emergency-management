# API & WebSocket Contracts

Base URL (local development): `http://localhost:8000`
Interactive OpenAPI docs: `http://localhost:8000/docs`

All schemas are enforced in Python by `shared/traffic_contracts` (Pydantic v2) and mirrored in `frontend/src/types/contracts.ts`.

---

## 1. System & Health Endpoints

### `GET /api/health`
Primary health check for readiness, uptime, and connected dashboard count.

**Response `200 OK`**
```json
{
  "status": "ok",
  "service": "smart-traffic-backend",
  "version": "0.1.0",
  "mode": "mock",
  "sim_running": false,
  "ws_clients": 1,
  "intersections_loaded": 6,
  "uptime_sec": 12.45,
  "timestamp": "2026-12-11T06:30:00Z"
}
```

### `GET /api/v1/topology`
Returns the canonical `CityTopology` loaded from `config/city_grid.json`.

### `GET /api/v1/state`
Returns the full `DashboardSnapshot` (intersections, signal states, edge weights, active emergencies, routes, recent V2V messages, and KPIs) for initial frontend hydration.

### `GET /api/v1/network/weights`
Returns live congestion-adjusted `EdgeWeight` map consumed by `emergency_module` (NetworkX).

### `PATCH /api/v1/network/edges/{edge_id}`
Updates congestion (`density_score`, `effective_speed_mps`) or road closure (`blocked`) on a canonical topology edge (`EdgeWeightUpdateRequest`), automatically re-evaluating active emergency routes and broadcasting `ROUTE_UPDATE`, `V2V_NOTIFICATION`, and `SIGNAL_UPDATE` events when rerouting occurs.

**Response `200 OK`**
```json
{
  "EDGE_01_02": {
    "edge_id": "EDGE_01_02",
    "from_intersection": "INT-01",
    "to_intersection": "INT-02",
    "density_score": 0.68,
    "congestion_level": "high",
    "effective_speed_mps": 6.81,
    "travel_time_sec": 58.74,
    "blocked": false
  }
}
```

---

## 2. Computer Vision Telemetry Endpoints (`cv_module` -> Backend)

### `POST /api/v1/telemetry/cv`
Accepts a `TrafficDensity` payload containing per-approach density metrics and optional `VehicleDetection` records.

**Request Body (`TrafficDensity`)**
```json
{
  "source_id": "cam-int02",
  "intersection_id": "INT-02",
  "timestamp": "2026-12-11T06:31:00Z",
  "frame_id": 124,
  "fps": 2.0,
  "approaches": [
    {
      "approach_id": "INT-02_S",
      "direction": "S",
      "vehicle_counts": { "car": 18, "bus": 2 },
      "total_vehicles": 20,
      "pcu_load": 23.0,
      "density_score": 0.82,
      "queue_length_m": 95.0,
      "avg_speed_mps": 4.5,
      "congestion_level": "high",
      "emergency_detected": false
    },
    {
      "approach_id": "INT-02_E",
      "direction": "E",
      "vehicle_counts": { "car": 3 },
      "total_vehicles": 3,
      "pcu_load": 3.0,
      "density_score": 0.15,
      "queue_length_m": 15.0,
      "avg_speed_mps": 11.2,
      "congestion_level": "low",
      "emergency_detected": false
    }
  ],
  "detections": [
    {
      "track_id": 7,
      "vehicle_class": "car",
      "confidence": 0.94,
      "approach_id": "INT-02_S",
      "bbox": { "x1": 0.12, "y1": 0.34, "x2": 0.25, "y2": 0.49 },
      "is_emergency": false
    }
  ],
  "emergency_sightings": []
}
```

**Response `200 OK`**
```json
{
  "accepted": true,
  "intersection_id": "INT-02",
  "recommendation": {
    "intersection_id": "INT-02",
    "computed_at": "2026-12-11T06:31:00.012Z",
    "ns_demand_pcu": 23.0,
    "ew_demand_pcu": 3.0,
    "recommended_ns_green_sec": 45,
    "recommended_ew_green_sec": 15,
    "estimated_wait_reduction_pct": 26.9,
    "applied": true
  },
  "emergency_triggered": false
}
```

### `GET /api/v1/intersections` and `GET /api/v1/intersections/{intersection_id}`
Returns live `IntersectionLiveState` including current `SignalTiming`.

---

## 3. Adaptive Signal Control Endpoints

### `GET /api/v1/signals/recommendations`
Returns the latest `AdaptiveTimingRecommendation` keyed by `intersection_id`.

### `POST /api/v1/signals/preempt`
Requests safe signal priority (`EmergencyPriorityRequest`) for an active emergency at a specific `intersection_id` and `approach_id`, enforcing minimum green, pedestrian clearance, yellow, and all-red clearance transitions.

### `POST /api/v1/signals/advance` and `GET /api/v1/signals/preemptions`
Advances safety transition timers deterministically (`SignalAdvanceRequest`) or inspects active preemptions, queued competing emergencies, and preemption audit history.

### `POST /api/v1/signals/{intersection_id}/override`
Overrides an intersection's `SignalTiming` mode or active green phase.

**Request Body (`SignalOverrideRequest`)**
```json
{
  "mode": "manual",
  "force_green_direction": "N",
  "duration_sec": 35,
  "reason": "operator_manual_clear"
}
```

**Response `200 OK` (`SignalTiming`)**
```json
{
  "intersection_id": "INT-02",
  "control_mode": "manual",
  "current_phase_id": "NS",
  "phase_colors": {
    "N": "green",
    "S": "green",
    "E": "red",
    "W": "red"
  },
  "remaining_sec": 35.0,
  "cycle_length_sec": 70,
  "recommended_phases": [
    {
      "phase_id": "NS",
      "green_directions": ["N", "S"],
      "recommended_green_sec": 45,
      "baseline_green_sec": 30,
      "min_green_sec": 15,
      "max_green_sec": 45
    },
    {
      "phase_id": "EW",
      "green_directions": ["E", "W"],
      "recommended_green_sec": 15,
      "baseline_green_sec": 30,
      "min_green_sec": 15,
      "max_green_sec": 45
    }
  ],
  "preempted_for_vehicle_id": null,
  "reason": "operator_manual_clear",
  "updated_at": "2026-12-11T06:31:10Z"
}
```

---

## 4. Emergency, Routing & V2V Endpoints (`emergency_module` / Frontend <-> Backend)

### `POST /api/v1/emergency/dispatch`
Dispatches a new emergency run from the UI or demo trigger (`EmergencyTriggerRequest`), computes initial congestion-aware route guidance, generates simulated targeted V2V warnings/yields, requests safe corridor preemption, and broadcasts `EMERGENCY_ALERT`, `SIGNAL_UPDATE`, `ROUTE_UPDATE`, and `V2V_NOTIFICATION`.

### `GET /api/v1/emergency/{identifier}/route` and `POST /api/v1/emergency/{identifier}/route`
Retrieves the active `EmergencyRoute` and reachability metadata (`reachable`, `total_cost_sec`, `avoided_blocked_edges`) or computes/recalculates congestion-aware route guidance (`EmergencyRouteRequest`), handling invalid locations (`422`) and blocked unreachable destinations gracefully.

**Request Body**
```json
{
  "vehicle_id": "AMB-101",
  "vehicle_type": "ambulance",
  "origin_node": "INT-04",
  "destination_node": "INT-03",
  "speed_mps": 16.0
}
```

### `POST /api/v1/emergency/telemetry`
Accepts a bundled `EmergencyDispatchPayload` (`EmergencyAlert`, `EmergencyRoute`, and `V2VMessage[]`) from `emergency_module`.

**Request Body**
```json
{
  "alert": {
    "alert_id": "EMG-001",
    "vehicle_id": "AMB-101",
    "vehicle_type": "ambulance",
    "status": "en_route",
    "position": { "x": 200.0, "y": 0.0 },
    "current_edge_id": "EDGE_04_05",
    "heading_deg": 90.0,
    "speed_mps": 17.5,
    "origin_node": "INT-04",
    "destination_node": "INT-03",
    "priority_level": 1,
    "detected_by": "gps_beacon",
    "timestamp": "2026-12-11T06:32:00Z"
  },
  "route": {
    "vehicle_id": "AMB-101",
    "route_id": "RT-001",
    "node_sequence": ["INT-04", "INT-05", "INT-06", "INT-03"],
    "edge_sequence": ["EDGE_04_05", "EDGE_05_06", "EDGE_06_03"],
    "total_distance_m": 1200.0,
    "estimated_travel_time_sec": 70.0,
    "baseline_travel_time_sec": 105.0,
    "time_saved_sec": 35.0,
    "upcoming_intersections": [
      {
        "intersection_id": "INT-05",
        "approach_direction": "W",
        "eta_sec": 12.0,
        "distance_m": 200.0,
        "preemption_required": true
      }
    ],
    "computed_at": "2026-12-11T06:32:00Z"
  },
  "v2v_messages": [
    {
      "message_id": "V2V-001",
      "sender_vehicle_id": "AMB-101",
      "target_edge_ids": ["EDGE_04_05", "EDGE_05_06"],
      "target_vehicle_ids": ["veh_14", "veh_22"],
      "broadcast_center": { "x": 200.0, "y": 0.0 },
      "radius_m": 350.0,
      "action": "yield_right",
      "severity": "critical",
      "message": "Code-3 ambulance approaching from West. Yield right lane.",
      "eta_sec": 12.0,
      "timestamp": "2026-12-11T06:32:00Z",
      "expires_at": "2026-12-11T06:32:15Z"
    }
  ]
}
```

**Response `200 OK`**
```json
{
  "accepted": true,
  "preempted_intersections": ["INT-05"],
  "alerts_broadcast": 1
}
```

### `GET /api/v1/emergency/active`
Returns active `EmergencyAlert` list and `EmergencyRoute` map.

### `POST /api/v1/emergency/sightings`
Accepts CV emergency vehicle sightings (`CVEmergencySightingRequest`), validates intersection/approach, confidence (`>= 0.65`), and freshness (`<= 30s`), suppresses duplicates per tracked vehicle, creates/updates `EmergencyAlert` in `detected` state, and broadcasts `EMERGENCY_ALERT`.

### `GET /api/v1/emergency/history` and `GET /api/v1/emergency/{identifier}`
Retrieves resolved emergency history or a single alert (by `vehicle_id` or `alert_id`) along with its `v2v_target_context` (`target_edge_ids`, `target_intersection_ids`).

### `POST /api/v1/emergency/{identifier}/activate` and `POST /api/v1/emergency/{identifier}/resolve`
Manages emergency lifecycle transitions (`detected` -> `active` (`en_route`) -> `resolved` (`cleared`)): activation accepts optional `origin_node` / `destination_node` / `speed_mps`, initiates route guidance (when destination known) and simulated V2V corridor warnings/yields, and requests safe signal preemption while suppressing unchanged duplicate calls; resolution cancels active V2V yield instructions, publishes a `corridor_cleared` cancellation message, releases preempted intersections back to `adaptive` mode, and broadcasts over `/ws/dashboard`.

### `POST /api/v1/emergency/{vehicle_id}/clear`
Clears the active emergency, cancels active simulated V2V yield instructions, and restores preempted intersections back to `adaptive` mode.

### `POST /api/v1/v2v/alerts`, `GET /api/v1/v2v/alerts`, and `GET /api/v1/v2v/status`
Ingests standalone `V2VMessage` batches, retrieves filtered simulated V2V broadcasts (`active_only`, `vehicle_id`, `emergency_id`), or returns simulated V2V status (`simulation_only: true`, `hardware_radio: false`, active per-vehicle targets).

---

## 5. WebSocket Contract (`ws://localhost:8000/ws/dashboard`)

Optional topic filter query string: `?topics=density,signal,emergency,v2v,tick`

**Message Envelope (`WsMessage`)**
```json
{
  "event": "V2V_NOTIFICATION",
  "timestamp": "2026-12-11T06:32:00.050Z",
  "seq": 14,
  "payload": {
    "alerts": [
      {
        "message_id": "V2V-001",
        "sender_vehicle_id": "AMB-101",
        "target_edge_ids": ["EDGE_04_05"],
        "action": "yield_right",
        "severity": "critical",
        "message": "Code-3 ambulance approaching from West. Yield right lane."
      }
    ]
  }
}
```

### Supported `WsEventType` Values
- `STATE_SNAPSHOT`: Sent immediately on WebSocket connection (`DashboardSnapshot`).
- `DENSITY_UPDATE`: Broadcast when CV or simulation telemetry updates an intersection.
- `SIGNAL_UPDATE`: Broadcast when adaptive recommendations change or preemption locks/clears.
- `EMERGENCY_ALERT`: Broadcast when an emergency vehicle is detected, updated, or dispatched.
- `ROUTE_UPDATE`: Broadcast when `emergency_module` publishes a new or updated `EmergencyRoute`.
- `V2V_NOTIFICATION`: Broadcast when `V2VMessage` items are received.
- `SIMULATION_TICK`: Periodic simulation heartbeat & KPI metrics.
- `SYSTEM_STATUS`: Backend mode switches and module health changes.

---

## 6. Live Annotated Camera Streaming (`cv_module` -> Backend -> React)

### `POST /api/v1/camera/frames/{intersection_id}`
Accepts raw annotated JPEG image bytes from the CV module and keeps only the latest frame in memory per `(intersection_id, source_id)`.

**Required Metadata** (supplied via query parameters or HTTP headers; query parameters take precedence):
- `source_id` (query `?source_id=cam-int01`) **or** header `X-Source-Id: cam-int01`
- `frame_id` (query `?frame_id=42`, integer `>= 0`) **or** header `X-Frame-Id: 42`

**Headers & Body**
- `Content-Type: image/jpeg` (also accepts `image/jpg` or `application/octet-stream`)
- Body: raw JPEG bytes (must contain JPEG SOI `FF D8 FF` and EOI `FF D9`, max 10 MiB)

**Response `200 OK`**
```json
{
  "accepted": true,
  "intersection_id": "INT-01",
  "source_id": "cam-int01",
  "frame_id": 42,
  "seq": 42,
  "bytes_received": 18432,
  "stream_url": "/api/v1/camera/stream/INT-01",
  "received_at": "2026-12-11T10:06:00.123456Z"
}
```

**Error Responses**
- `400 Bad Request`: Empty body.
- `404 Not Found`: Unknown `intersection_id`.
- `413 Content Too Large`: Frame exceeds 10 MiB.
- `415 Unsupported Media Type`: Non-image `Content-Type` (e.g. `application/json`).
- `422 Unprocessable Content`: Missing/blank `source_id`, missing/negative/non-integer `frame_id`, or invalid JPEG bytes.

### `GET /api/v1/camera/stream/{intersection_id}`
Exposes a live MJPEG stream (`multipart/x-mixed-replace; boundary=frame`) for direct consumption in React via `<img src="/api/v1/camera/stream/INT-01" />`.

- Optional query parameter: `?source_id=cam-int01` (filters to a specific camera source; defaults to the latest active source at that intersection).
- Optional query parameter: `?max_frames=1` (caps emitted frames for bounded test clients; omit for continuous live streaming).
- Each multipart chunk has the form:
  ```text
  --frame\r\n
  Content-Type: image/jpeg\r\n
  Content-Length: <bytes>\r\n\r\n
  <raw JPEG bytes>\r\n
  ```

### `GET /api/v1/camera/status`
Returns camera availability, source IDs, latest frame IDs, byte sizes, and active stream viewer counts for every canonical intersection.

**Response `200 OK`**
```json
{
  "total_intersections": 6,
  "active_cameras": 1,
  "cameras": [
    {
      "intersection_id": "INT-01",
      "intersection_name": "Central Ave & 1st St",
      "has_frame": true,
      "latest_source_id": "cam-int01",
      "latest_frame_id": 42,
      "stream_url": "/api/v1/camera/stream/INT-01",
      "ingest_url": "/api/v1/camera/frames/INT-01",
      "last_updated": "2026-12-11T10:06:00.123456Z",
      "frame_bytes_len": 18432,
      "active_viewers": 1,
      "sources": [
        {
          "source_id": "cam-int01",
          "has_frame": true,
          "latest_frame_id": 42,
          "last_updated": "2026-12-11T10:06:00.123456Z",
          "frame_bytes_len": 18432,
          "active_viewers": 1
        }
      ]
    }
  ]
}
```

### How the CV Module Publishes Annotated Frames
After drawing bounding boxes and lane ROIs (`annotated = draw_detections(...)`), encode the frame as JPEG (`cv2.imencode(".jpg", annotated)`) and publish the raw bytes alongside structured telemetry:
```python
ok, encoded = cv2.imencode(".jpg", annotated, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
if ok:
    httpx.post(
        f"{backend_url}/api/v1/camera/frames/{intersection_id}",
        params={"source_id": source_id, "frame_id": frame_id},
        headers={"Content-Type": "image/jpeg"},
        content=encoded.tobytes(),
        timeout=2.0,
        trust_env=False,
    )
```
