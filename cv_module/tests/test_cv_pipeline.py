"""Unit tests for the cv_module detection, tracking, density, and client pipeline."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path

import cv2
import httpx
import numpy as np
import pytest

from cv_module.src.client import BackendTelemetryClient
from cv_module.src.density import (
    CameraROIConfig,
    DensityEstimator,
    LaneROI,
    classify_density,
    compute_density_percentage,
    load_camera_rois,
)
from cv_module.src.detector import (
    DetectorUnavailableError,
    YOLOVehicleDetector,
    draw_detections,
    encode_frame_jpeg,
    map_yolo_class,
)
from cv_module.src.emergency import EmergencyVehicleDetector, score_ambulance_visual_cues
from cv_module.src.multi_runner import (
    DEFAULT_MULTI_CAMERA_CONFIG,
    CameraFeedConfig,
    build_worker_command,
    load_camera_feeds,
)
from cv_module.src.runner import process_frame, run_pipeline
from cv_module.src.tracker import VehicleTracker
from traffic_contracts import (
    BoundingBox,
    CongestionLevel,
    Direction,
    TrafficDensity,
    VehicleClass,
    VehicleDetection,
)


@dataclass
class _FakeBoxes:
    xyxy: np.ndarray
    conf: np.ndarray
    cls: np.ndarray

    def __len__(self) -> int:
        return len(self.cls)


@dataclass
class _FakeResult:
    boxes: _FakeBoxes
    names: dict[int, str]


class _FakeYOLO:
    names = {0: "person", 2: "car", 3: "motorcycle", 5: "bus", 7: "truck"}

    def __init__(self, weights_path: str) -> None:
        self.weights_path = weights_path

    def predict(self, source: np.ndarray, conf: float, device: str, verbose: bool) -> list[_FakeResult]:
        # Frame is 200x100 (w=200, h=100). Include one 'person' (class 0) that must be filtered out.
        boxes = _FakeBoxes(
            xyxy=np.array(
                [
                    [20.0, 10.0, 60.0, 40.0],   # car
                    [110.0, 40.0, 170.0, 60.0], # bus
                    [5.0, 5.0, 15.0, 25.0],     # person -> ignored
                ]
            ),
            conf=np.array([0.92, 0.85, 0.99]),
            cls=np.array([2, 5, 0]),
        )
        return [_FakeResult(boxes=boxes, names=self.names)]


def test_vehicle_class_mapping() -> None:
    assert map_yolo_class(class_id=2) == VehicleClass.CAR
    assert map_yolo_class(class_id=3) == VehicleClass.MOTORCYCLE
    assert map_yolo_class(class_id=5) == VehicleClass.BUS
    assert map_yolo_class(class_id=7) == VehicleClass.TRUCK
    assert map_yolo_class(class_id=0, class_name="person") is None
    assert map_yolo_class(class_name="Motorbike") == VehicleClass.MOTORCYCLE
    assert map_yolo_class(class_name="TRUCK") == VehicleClass.TRUCK


def test_detector_default_and_custom_weights_path(tmp_path: Path) -> None:
    default_detector = YOLOVehicleDetector(yolo_cls=_FakeYOLO)
    assert default_detector.weights_path == "cv_module/models/yolo11n.pt"
    if Path("cv_module/models/yolo11n.pt").is_file():
        assert default_detector.available is True
    else:
        assert default_detector.available is False
        assert default_detector.unavailable_reason is not None
        assert "cv_module/models/yolo11n.pt" in default_detector.unavailable_reason

    custom_weights = tmp_path / "custom_yolo.pt"
    custom_weights.write_bytes(b"fake-weights")
    custom_detector = YOLOVehicleDetector(
        weights_path=str(custom_weights),
        yolo_cls=_FakeYOLO,
    )
    assert custom_detector.weights_path == str(custom_weights)
    assert custom_detector.available is True


def test_detector_output_structure_with_mock_yolo(tmp_path: Path) -> None:
    weights = tmp_path / "yolov8n.pt"
    weights.write_bytes(b"fake-weights")

    detector = YOLOVehicleDetector(
        weights_path=str(weights),
        conf_threshold=0.35,
        device="cpu",
        yolo_cls=_FakeYOLO,
    )
    assert detector.available is True

    frame = np.zeros((100, 200, 3), dtype=np.uint8)
    detections = detector.detect_frame(frame)

    assert len(detections) == 2
    car_det, bus_det = detections
    assert car_det.vehicle_class == VehicleClass.CAR
    assert car_det.confidence == pytest.approx(0.92, abs=1e-4)
    assert car_det.bbox is not None
    assert car_det.bbox.x1 == pytest.approx(0.10)
    assert car_det.bbox.y1 == pytest.approx(0.10)
    assert car_det.bbox.x2 == pytest.approx(0.30)
    assert car_det.bbox.y2 == pytest.approx(0.40)
    assert bus_det.vehicle_class == VehicleClass.BUS


def test_missing_model_weights_handled_gracefully(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.pt"
    detector = YOLOVehicleDetector(weights_path=str(missing))

    assert detector.available is False
    assert detector.unavailable_reason is not None
    assert "not found" in detector.unavailable_reason.lower()

    frame = np.zeros((64, 64, 3), dtype=np.uint8)
    with pytest.raises(DetectorUnavailableError):
        detector.detect_frame(frame)

    exit_code = run_pipeline(source="0", weights_path=str(missing), dry_run=True)
    assert exit_code == 1


def test_tracking_id_consistency_and_no_double_counting() -> None:
    tracker = VehicleTracker(iou_threshold=0.25, max_missed_frames=3)

    frame1 = [
        VehicleDetection(
            vehicle_class=VehicleClass.CAR,
            confidence=0.9,
            approach_id="unassigned",
            bbox=BoundingBox(x1=0.60, y1=0.40, x2=0.70, y2=0.50),
        ),
        VehicleDetection(
            vehicle_class=VehicleClass.TRUCK,
            confidence=0.88,
            approach_id="unassigned",
            bbox=BoundingBox(x1=0.40, y1=0.60, x2=0.52, y2=0.75),
        ),
    ]
    frame2 = [
        # Slightly shifted boxes for the same two vehicles
        VehicleDetection(
            vehicle_class=VehicleClass.CAR,
            confidence=0.91,
            approach_id="unassigned",
            bbox=BoundingBox(x1=0.62, y1=0.41, x2=0.72, y2=0.51),
        ),
        VehicleDetection(
            vehicle_class=VehicleClass.TRUCK,
            confidence=0.86,
            approach_id="unassigned",
            bbox=BoundingBox(x1=0.41, y1=0.62, x2=0.53, y2=0.77),
        ),
    ]

    tracked_1 = tracker.update(frame1)
    tracked_2 = tracker.update(frame2)

    assert tracked_1[0].track_id == tracked_2[0].track_id
    assert tracked_1[1].track_id == tracked_2[1].track_id
    assert tracked_1[0].track_id != tracked_1[1].track_id
    assert tracker.total_unique_vehicles == 2
    assert tracker.unique_counts_by_class() == {
        VehicleClass.CAR: 1,
        VehicleClass.TRUCK: 1,
    }


def test_lane_assignment_and_roi_config_loading() -> None:
    roi_path = Path(__file__).resolve().parents[1] / "config" / "camera_rois.json"
    configs = load_camera_rois(roi_path)
    assert "cam-int01" in configs

    estimator = DensityEstimator(camera_configs=configs)
    detections = [
        VehicleDetection(
            track_id=1,
            vehicle_class=VehicleClass.CAR,
            confidence=0.9,
            approach_id="unassigned",
            bbox=BoundingBox(x1=0.84, y1=0.56, x2=0.96, y2=0.66),  # inside calibrated INT-01_E
        ),
        VehicleDetection(
            track_id=2,
            vehicle_class=VehicleClass.MOTORCYCLE,
            confidence=0.85,
            approach_id="unassigned",
            bbox=BoundingBox(x1=0.54, y1=0.10, x2=0.64, y2=0.20),  # inside calibrated INT-01_S
        ),
        VehicleDetection(
            track_id=3,
            vehicle_class=VehicleClass.BUS,
            confidence=0.80,
            approach_id="unassigned",
            bbox=BoundingBox(x1=0.12, y1=0.18, x2=0.18, y2=0.28),  # sidewalk / pedestrian area
        ),
        VehicleDetection(
            track_id=4,
            vehicle_class=VehicleClass.CAR,
            confidence=0.88,
            approach_id="unassigned",
            bbox=BoundingBox(x1=0.45, y1=0.75, x2=0.60, y2=0.90),  # rooftop / outside approach lanes
        ),
    ]

    assigned = estimator.assign_lanes(detections, configs["cam-int01"].rois)
    assert [d.approach_id for d in assigned] == [
        "INT-01_E",
        "INT-01_S",
        "unassigned",
        "unassigned",
    ]

    payload = estimator.aggregate(
        source_id="cam-int01",
        intersection_id="INT-01",
        detections=detections,
        frame_id=10,
        fps=30.0,
    )
    counts = {app.approach_id: app.total_vehicles for app in payload.approaches}
    assert counts == {"INT-01_E": 1, "INT-01_S": 1}


def test_density_calculation_and_classification() -> None:
    assert compute_density_percentage(3, 10) == pytest.approx(30.0)
    assert compute_density_percentage(5, 10) == pytest.approx(50.0)
    assert compute_density_percentage(9, 10) == pytest.approx(90.0)

    assert classify_density(20.0) == CongestionLevel.LOW
    assert classify_density(35.0) == CongestionLevel.MODERATE
    assert classify_density(69.9) == CongestionLevel.MODERATE
    assert classify_density(70.0) == CongestionLevel.HIGH

    cam_cfg = CameraROIConfig(
        source_id="cam-test",
        intersection_id="INT-01",
        rois=[
            LaneROI(
                approach_id="INT-01_E",
                direction=Direction.E,
                polygon_norm=[(0.5, 0.0), (1.0, 0.0), (1.0, 1.0), (0.5, 1.0)],
                capacity=4,
            ),
        ],
    )
    estimator = DensityEstimator(camera_configs={"cam-test": cam_cfg})
    detections = [
        VehicleDetection(
            track_id=i + 1,
            vehicle_class=VehicleClass.CAR if i < 2 else VehicleClass.BUS,
            confidence=0.9,
            approach_id="unassigned",
            bbox=BoundingBox(x1=0.60, y1=0.20, x2=0.70, y2=0.30),
        )
        for i in range(3)
    ]

    payload = estimator.aggregate(
        source_id="cam-test",
        intersection_id="INT-01",
        detections=detections,
        frame_id=5,
        fps=10.0,
    )
    assert payload.intersection_id == "INT-01"
    assert len(payload.approaches) == 1
    app = payload.approaches[0]
    # N_i = 3, C_i = 4 -> D_i = 75.0% -> HIGH, density_score = 0.75
    assert app.total_vehicles == 3
    assert app.density_score == pytest.approx(0.75)
    assert app.congestion_level == CongestionLevel.HIGH
    assert app.pcu_load == pytest.approx(4.5)  # 2 * 1.0 + 1 * 2.5
    assert app.vehicle_counts == {VehicleClass.CAR: 2, VehicleClass.BUS: 1}


def test_backend_client_payload_compatibility_and_retries() -> None:
    attempts = 0
    captured_payload: dict | None = None

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts, captured_payload
        attempts += 1
        if attempts == 1:
            raise httpx.ConnectError("transient failure", request=request)
        captured_payload = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json={"accepted": True, "intersection_id": "INT-01"})

    client = BackendTelemetryClient(
        backend_url="http://localhost:8000",
        max_retries=2,
        retry_backoff_sec=0.0,
        transport=httpx.MockTransport(handler),
    )

    payload = TrafficDensity(
        source_id="cam-int01",
        intersection_id="INT-01",
        frame_id=1,
        fps=2.0,
        approaches=[],
        detections=[],
    )
    resp = client.send_density(payload)
    assert attempts == 2
    assert resp["accepted"] is True
    assert captured_payload is not None
    assert captured_payload["intersection_id"] == "INT-01"
    assert "timestamp" in captured_payload

    # Safe send should return None instead of raising when backend is unreachable
    def failing_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("backend down", request=request)

    failing_client = BackendTelemetryClient(
        max_retries=1,
        retry_backoff_sec=0.0,
        transport=httpx.MockTransport(failing_handler),
    )
    assert failing_client.send_density_safe(payload) is None


def test_draw_detections_returns_annotated_copy() -> None:
    frame = np.zeros((100, 100, 3), dtype=np.uint8)
    dets = [
        VehicleDetection(
            track_id=4,
            vehicle_class=VehicleClass.CAR,
            confidence=0.95,
            approach_id="INT-01_E",
            bbox=BoundingBox(x1=0.2, y1=0.2, x2=0.6, y2=0.6),
        )
    ]
    annotated = draw_detections(frame, dets)
    assert annotated.shape == frame.shape
    assert np.any(annotated != frame)
    assert np.all(frame == 0)


def test_process_frame_and_telemetry_sender_mocked_http(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    weights = tmp_path / "yolo11n.pt"
    weights.write_bytes(b"fake-weights")

    # Detection inside calibrated INT-01_E: frame is 200x100, FakeYOLO puts car at [20..60, 10..40]
    # and bus at [110..170, 40..60] -> centers (0.20, 0.25) and (0.70, 0.50).
    # Use a custom ROI covering (0.70, 0.50) to verify nonzero approach telemetry transmission.
    cam_cfg = CameraROIConfig(
        source_id="cam-int01",
        intersection_id="INT-01",
        rois=[
            LaneROI(
                approach_id="INT-01_E",
                direction=Direction.E,
                polygon_norm=[(0.50, 0.30), (0.95, 0.30), (0.95, 0.70), (0.50, 0.70)],
                capacity=10,
            )
        ],
    )
    detector = YOLOVehicleDetector(weights_path=str(weights), yolo_cls=_FakeYOLO)
    tracker = VehicleTracker()
    estimator = DensityEstimator(camera_configs={"cam-int01": cam_cfg})

    sent_bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "http://127.0.0.1:8000/api/v1/telemetry/cv"
        body = json.loads(request.content.decode("utf-8"))
        sent_bodies.append(body)
        return httpx.Response(
            200,
            json={"accepted": True, "intersection_id": body["intersection_id"]},
        )

    client = BackendTelemetryClient(
        max_retries=2,
        retry_backoff_sec=0.0,
        transport=httpx.MockTransport(handler),
    )
    assert client.endpoint == "http://127.0.0.1:8000/api/v1/telemetry/cv"

    frame = np.zeros((100, 200, 3), dtype=np.uint8)
    payload = process_frame(
        frame=frame,
        detector=detector,
        tracker=tracker,
        estimator=estimator,
        source_id="cam-int01",
        intersection_id="INT-01",
        frame_id=1,
        fps=10.0,
    )

    with caplog.at_level("INFO"):
        resp = client.send_density_safe(payload)

    assert resp is not None
    assert resp["accepted"] is True
    assert len(sent_bodies) == 1
    body = sent_bodies[0]
    assert body["source_id"] == "cam-int01"
    assert body["intersection_id"] == "INT-01"
    assert body["frame_id"] == 1
    assert body["approaches"][0]["approach_id"] == "INT-01_E"
    assert body["approaches"][0]["total_vehicles"] == 1
    assert body["approaches"][0]["density_score"] == pytest.approx(0.1)
    assert body["approaches"][0]["congestion_level"] == "low"
    assert "Telemetry sent to http://127.0.0.1:8000/api/v1/telemetry/cv" in caplog.text


def test_backend_client_4xx_no_retry_and_5xx_retry() -> None:
    calls = 0

    def handler_404(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(404, json={"detail": "Unknown intersection_id"})

    client_404 = BackendTelemetryClient(
        max_retries=3,
        retry_backoff_sec=0.0,
        transport=httpx.MockTransport(handler_404),
    )
    payload = TrafficDensity(
        source_id="cam-int01",
        intersection_id="UNKNOWN",
        frame_id=1,
        fps=1.0,
        approaches=[],
        detections=[],
    )
    with pytest.raises(httpx.HTTPStatusError):
        client_404.send_density(payload)
    assert calls == 1

    calls_500 = 0

    def handler_500_then_200(request: httpx.Request) -> httpx.Response:
        nonlocal calls_500
        calls_500 += 1
        if calls_500 == 1:
            return httpx.Response(503, text="Service Unavailable")
        return httpx.Response(200, json={"accepted": True, "intersection_id": "INT-01"})

    client_500 = BackendTelemetryClient(
        max_retries=2,
        retry_backoff_sec=0.0,
        transport=httpx.MockTransport(handler_500_then_200),
    )
    resp = client_500.send_density(payload)
    assert calls_500 == 2
    assert resp["accepted"] is True


def test_encode_frame_jpeg_and_downscaling() -> None:
    wide_frame = np.zeros((720, 1920, 3), dtype=np.uint8)
    jpeg_bytes = encode_frame_jpeg(wide_frame, jpeg_quality=75, max_width=1280)
    assert jpeg_bytes[:3] == b"\xff\xd8\xff"
    assert jpeg_bytes[-2:] == b"\xff\xd9"

    decoded = cv2.imdecode(np.frombuffer(jpeg_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
    assert decoded is not None
    assert decoded.shape[1] == 1280

    with pytest.raises(ValueError):
        encode_frame_jpeg(np.array([], dtype=np.uint8))


def test_send_camera_frame_headers_endpoint_and_retries() -> None:
    attempts = 0
    captured_headers: dict[str, str] = {}
    captured_body = b""

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts, captured_headers, captured_body
        attempts += 1
        assert str(request.url) == "http://127.0.0.1:8000/api/v1/camera/frames/INT-01"
        if attempts == 1:
            return httpx.Response(503, text="temporary overload")
        captured_headers = dict(request.headers)
        captured_body = request.content
        return httpx.Response(200, json={"accepted": True, "frame_id": 7})

    client = BackendTelemetryClient(
        backend_url="http://127.0.0.1:8000",
        frame_max_retries=2,
        retry_backoff_sec=0.0,
        transport=httpx.MockTransport(handler),
    )
    jpeg_bytes = encode_frame_jpeg(np.zeros((100, 160, 3), dtype=np.uint8))
    resp = client.send_camera_frame(
        intersection_id="INT-01",
        source_id="cam-int01",
        frame_id=7,
        jpeg_bytes=jpeg_bytes,
    )
    assert attempts == 2
    assert resp["accepted"] is True
    assert captured_headers.get("content-type") == "image/jpeg"
    assert captured_headers.get("x-source-id") == "cam-int01"
    assert captured_headers.get("x-frame-id") == "7"
    assert captured_body == jpeg_bytes

    def fail_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    failing_client = BackendTelemetryClient(
        frame_max_retries=1,
        retry_backoff_sec=0.0,
        transport=httpx.MockTransport(fail_handler),
    )
    assert (
        failing_client.send_camera_frame_safe(
            intersection_id="INT-01",
            source_id="cam-int01",
            frame_id=1,
            jpeg_bytes=jpeg_bytes,
        )
        is None
    )


def test_runner_publish_interval_and_telemetry_resilience(tmp_path: Path) -> None:
    video_path = tmp_path / "synthetic.mp4"
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(video_path), fourcc, 10.0, (200, 100))
    for _ in range(4):
        writer.write(np.zeros((100, 200, 3), dtype=np.uint8))
    writer.release()

    weights = tmp_path / "yolo11n.pt"
    weights.write_bytes(b"fake-weights")
    detector = YOLOVehicleDetector(weights_path=str(weights), yolo_cls=_FakeYOLO)

    telemetry_frames: list[int] = []
    published_frame_ids: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/telemetry/cv":
            body = json.loads(request.content.decode("utf-8"))
            telemetry_frames.append(body["frame_id"])
            return httpx.Response(200, json={"accepted": True})
        if request.url.path == "/api/v1/camera/frames/INT-01":
            published_frame_ids.append(request.headers["x-frame-id"])
            # Simulate camera endpoint failure on every request to verify telemetry keeps running
            return httpx.Response(500, text="camera store error")
        return httpx.Response(404)

    client = BackendTelemetryClient(
        backend_url="http://127.0.0.1:8000",
        max_retries=1,
        frame_max_retries=1,
        retry_backoff_sec=0.0,
        transport=httpx.MockTransport(handler),
    )

    exit_code = run_pipeline(
        source=str(video_path),
        intersection_id="INT-01",
        source_id="cam-int01",
        publish_video=True,
        video_frame_every=2,
        jpeg_quality=70,
        client=client,
        detector=detector,
    )
    assert exit_code == 0
    assert telemetry_frames == [1, 2, 3, 4]
    assert published_frame_ids == ["1", "3"]


def test_six_camera_config_and_roi_alignment() -> None:
    feeds = load_camera_feeds(DEFAULT_MULTI_CAMERA_CONFIG, check_exists=True)
    assert len(feeds) == 6
    assert [f.intersection_id for f in feeds] == [
        "INT-01",
        "INT-02",
        "INT-03",
        "INT-04",
        "INT-05",
        "INT-06",
    ]
    assert [f.source_id for f in feeds] == [
        "cam-int01",
        "cam-int02",
        "cam-int03",
        "cam-int04",
        "cam-int05",
        "cam-int06",
    ]
    assert len({f.video_path for f in feeds}) == 6

    roi_path = Path(__file__).resolve().parents[1] / "config" / "camera_rois.json"
    roi_configs = load_camera_rois(roi_path)
    for feed in feeds:
        assert feed.source_id in roi_configs
        assert roi_configs[feed.source_id].intersection_id == feed.intersection_id
        assert len(roi_configs[feed.source_id].rois) >= 2


def test_multi_runner_rejects_duplicates_and_builds_isolated_commands(tmp_path: Path) -> None:
    dup_cfg = tmp_path / "dup.json"
    dup_cfg.write_text(
        json.dumps(
            {
                "cameras": [
                    {"source_id": "cam-int01", "intersection_id": "INT-01", "video_path": "a.mp4"},
                    {"source_id": "cam-int01", "intersection_id": "INT-02", "video_path": "b.mp4"},
                ]
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Duplicate source_id"):
        load_camera_feeds(dup_cfg)

    feed = CameraFeedConfig(
        source_id="cam-int03",
        intersection_id="INT-03",
        video_path="traffic video/FASTEST AMBULANCE EVER!.mp4",
    )
    cmd = build_worker_command(
        feed=feed,
        backend_url="http://127.0.0.1:8000",
        sample_every=3,
        max_frames=10,
        publish_video=True,
    )
    assert "--intersection" in cmd and "INT-03" in cmd
    assert "--source-id" in cmd and "cam-int03" in cmd
    assert "--publish-video" in cmd
    assert "--max-frames" in cmd and "10" in cmd


def _make_synthetic_ambulance_frame() -> np.ndarray:
    """Create a 100x200 BGR frame with a white-bodied vehicle + blue beacon + red/yellow livery."""
    frame = np.zeros((100, 200, 3), dtype=np.uint8)
    # Vehicle box at [100..180, 20..80] (normalized x1=0.50, y1=0.20, x2=0.90, y2=0.80)
    frame[20:80, 100:180] = (235, 235, 235)  # white body (BGR)
    # Bright blue emergency lightbar in top 25% of vehicle crop (y=22..32)
    frame[22:32, 120:160] = (255, 60, 0)  # saturated bright blue (BGR)
    # High-visibility red livery stripe in body band (y=45..60)
    frame[45:60, 110:170] = (20, 20, 235)  # saturated red (BGR)
    return frame


def test_emergency_positive_and_negative_white_van_rejection() -> None:
    emg_detector = EmergencyVehicleDetector(conf_threshold=0.65)

    # Positive: ambulance with beacon + livery + white body
    amb_frame = _make_synthetic_ambulance_frame()
    amb_det = VehicleDetection(
        track_id=10,
        vehicle_class=VehicleClass.CAR,
        confidence=0.88,
        approach_id="INT-03_S",
        bbox=BoundingBox(x1=0.50, y1=0.20, x2=0.90, y2=0.80),
    )
    updated, new_emg, sightings = emg_detector.evaluate_detections(
        frame=amb_frame,
        detections=[amb_det],
        source_id="cam-int03",
        intersection_id="INT-03",
        frame_id=1,
    )
    assert updated[0].is_emergency is True
    assert updated[0].vehicle_class == VehicleClass.AMBULANCE
    assert len(new_emg) == 1
    assert len(sightings) == 1
    s = sightings[0]
    assert s.track_id == 10
    assert s.intersection_id == "INT-03"
    assert s.approach_id == "INT-03_S"
    assert s.source_id == "cam-int03"
    assert s.frame_id == 1
    assert s.confidence >= 0.65
    assert s.vehicle_type == VehicleClass.AMBULANCE
    assert s.is_emergency is True

    # Negative: plain white van/car must NOT be classified as an ambulance
    white_van_frame = np.zeros((100, 200, 3), dtype=np.uint8)
    white_van_frame[20:80, 100:180] = (240, 240, 240)
    score, cues = score_ambulance_visual_cues(white_van_frame[20:80, 100:180])
    assert cues["beacon"] == 0.0
    assert cues["livery"] == 0.0
    assert score < 0.65

    van_det = VehicleDetection(
        track_id=11,
        vehicle_class=VehicleClass.TRUCK,
        confidence=0.90,
        approach_id="INT-03_S",
        bbox=BoundingBox(x1=0.50, y1=0.20, x2=0.90, y2=0.80),
    )
    updated_van, new_emg_van, sightings_van = emg_detector.evaluate_detections(
        frame=white_van_frame,
        detections=[van_det],
        source_id="cam-int03",
        intersection_id="INT-03",
        frame_id=2,
    )
    assert updated_van[0].is_emergency is False
    assert updated_van[0].vehicle_class == VehicleClass.TRUCK
    assert new_emg_van == []
    assert sightings_van == []


def test_emergency_confidence_threshold_and_duplicate_suppression() -> None:
    # Partial-cue ambulance frame: white body + small blue beacon + small red stripe (< 0.95 score)
    partial_frame = np.zeros((100, 200, 3), dtype=np.uint8)
    partial_frame[20:80, 100:180] = (235, 235, 235)
    partial_frame[22:26, 130:140] = (255, 60, 0)  # small blue beacon
    partial_frame[45:49, 120:150] = (20, 20, 235)  # thin red livery stripe

    det = VehicleDetection(
        track_id=42,
        vehicle_class=VehicleClass.CAR,
        confidence=0.85,
        approach_id="INT-04_E",
        bbox=BoundingBox(x1=0.50, y1=0.20, x2=0.90, y2=0.80),
    )

    # High threshold (0.95) suppresses partial visual cue detection
    strict_detector = EmergencyVehicleDetector(conf_threshold=0.95)
    upd_strict, emg_strict, _ = strict_detector.evaluate_detections(
        frame=partial_frame,
        detections=[det],
        source_id="cam-int04",
        intersection_id="INT-04",
        frame_id=1,
    )
    assert upd_strict[0].is_emergency is False
    assert emg_strict == []

    # Lower threshold emits once for track_id=42, then suppresses duplicates on frame 2
    amb_frame = _make_synthetic_ambulance_frame()
    normal_detector = EmergencyVehicleDetector(conf_threshold=0.65)
    _, emg_1, sightings_1 = normal_detector.evaluate_detections(
        frame=amb_frame,
        detections=[det],
        source_id="cam-int04",
        intersection_id="INT-04",
        frame_id=1,
    )
    upd_2, emg_2, sightings_2 = normal_detector.evaluate_detections(
        frame=amb_frame,
        detections=[det],
        source_id="cam-int04",
        intersection_id="INT-04",
        frame_id=2,
    )
    assert len(emg_1) == 1 and len(sightings_1) == 1
    assert upd_2[0].is_emergency is True
    assert emg_2 == [] and sightings_2 == []


def test_emergency_missing_approach_handled_safely() -> None:
    amb_frame = _make_synthetic_ambulance_frame()
    det = VehicleDetection(
        track_id=77,
        vehicle_class=VehicleClass.CAR,
        confidence=0.85,
        approach_id="unassigned",
        bbox=BoundingBox(x1=0.50, y1=0.20, x2=0.90, y2=0.80),
    )
    emg_detector = EmergencyVehicleDetector(conf_threshold=0.65)
    updated, new_emg, sightings = emg_detector.evaluate_detections(
        frame=amb_frame,
        detections=[det],
        source_id="cam-int04",
        intersection_id="INT-04",
        frame_id=5,
    )
    assert updated[0].approach_id == "unassigned"
    assert len(new_emg) == 1
    assert sightings[0].approach_id is None
    assert sightings[0].intersection_id == "INT-04"
    assert sightings[0].source_id == "cam-int04"
