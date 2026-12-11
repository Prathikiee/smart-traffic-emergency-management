"""CLI entrypoint and frame-processing pipeline for cv_module."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import logging
from pathlib import Path
import sys
from typing import Any

import cv2

from cv_module.src.client import BackendTelemetryClient
from cv_module.src.density import DEFAULT_APPROACH_CAPACITY, DensityEstimator
from cv_module.src.detector import (
    DEFAULT_WEIGHTS_PATH,
    YOLOVehicleDetector,
    draw_detections,
    encode_frame_jpeg,
)
from cv_module.src.emergency import EmergencyVehicleDetector
from cv_module.src.tracker import VehicleTracker
from traffic_contracts import TrafficDensity

logger = logging.getLogger("cv_module.runner")

DEFAULT_ROI_CONFIG = Path(__file__).resolve().parents[1] / "config" / "camera_rois.json"


def _parse_video_source(source: str) -> int | str:
    """Convert numeric strings (e.g. '0') to webcam index; keep file/URL strings as-is."""
    if source.isdigit():
        return int(source)
    return source


def process_frame(
    frame: Any,
    detector: YOLOVehicleDetector,
    tracker: VehicleTracker,
    estimator: DensityEstimator,
    source_id: str,
    intersection_id: str,
    frame_id: int,
    fps: float,
    emergency_detector: EmergencyVehicleDetector | None = None,
) -> TrafficDensity:
    """Run detect -> track -> ROI density aggregation -> emergency check on a single BGR frame."""
    ts = datetime.now(timezone.utc)
    raw_detections = detector.detect_frame(frame)
    tracked_detections = tracker.update(raw_detections)
    payload = estimator.aggregate(
        source_id=source_id,
        intersection_id=intersection_id,
        detections=tracked_detections,
        frame_id=frame_id,
        fps=fps,
        timestamp=ts,
    )
    if emergency_detector is None:
        return payload

    updated_dets, new_emg_dets, new_sightings = emergency_detector.evaluate_detections(
        frame=frame,
        detections=payload.detections,
        source_id=source_id,
        intersection_id=intersection_id,
        frame_id=frame_id,
        timestamp=payload.timestamp,
    )
    for sighting in new_sightings:
        logger.warning(
            "[%s|%s] EMERGENCY SIGHTING: type=%s track_id=%s approach=%s frame=%d conf=%.2f ts=%s",
            sighting.source_id,
            sighting.intersection_id,
            sighting.vehicle_type.value,
            sighting.track_id,
            sighting.approach_id or "unknown",
            sighting.frame_id,
            sighting.confidence,
            sighting.timestamp.isoformat(),
        )

    emg_approaches = {d.approach_id for d in updated_dets if d.is_emergency}
    updated_approaches = [
        app.model_copy(update={"emergency_detected": app.approach_id in emg_approaches})
        for app in payload.approaches
    ]
    return payload.model_copy(
        update={
            "detections": updated_dets,
            "approaches": updated_approaches,
            "emergency_sightings": new_emg_dets,
        }
    )


def run_pipeline(
    source: str,
    intersection_id: str = "INT-01",
    source_id: str = "cam-int01",
    rois_path: str | Path = DEFAULT_ROI_CONFIG,
    weights_path: str = DEFAULT_WEIGHTS_PATH,
    conf_threshold: float = 0.35,
    device: str = "cpu",
    default_capacity: int = DEFAULT_APPROACH_CAPACITY,
    backend_url: str = "http://127.0.0.1:8000",
    sample_every: int = 1,
    max_frames: int | None = None,
    display: bool = False,
    output_video: str | None = None,
    dry_run: bool = False,
    publish_video: bool = False,
    video_frame_every: int = 2,
    jpeg_quality: int = 80,
    emergency_conf_threshold: float = 0.65,
    emergency_weights_path: str | None = None,
    enable_emergency_detection: bool = True,
    client: BackendTelemetryClient | None = None,
    detector: YOLOVehicleDetector | None = None,
    emergency_detector: EmergencyVehicleDetector | None = None,
) -> int:
    """Execute the end-to-end CV detection, tracking, density, and telemetry pipeline."""
    if detector is None:
        detector = YOLOVehicleDetector(
            weights_path=weights_path,
            conf_threshold=conf_threshold,
            device=device,
        )
    if not detector.available:
        logger.error("Cannot start CV pipeline: %s", detector.unavailable_reason)
        return 1

    parsed_source = _parse_video_source(source)
    if isinstance(parsed_source, str) and "://" not in parsed_source and not Path(parsed_source).is_file():
        logger.error("Video source file not found: %s", parsed_source)
        return 1

    cap = cv2.VideoCapture(parsed_source)
    if not cap.isOpened():
        logger.error("Failed to open video/camera source: %s", source)
        return 1

    estimator = DensityEstimator.from_config_file(rois_path, default_capacity=default_capacity)
    tracker = VehicleTracker()
    if enable_emergency_detection and emergency_detector is None:
        emergency_detector = EmergencyVehicleDetector(
            conf_threshold=emergency_conf_threshold,
            emergency_weights_path=emergency_weights_path,
            device=device,
        )
    if not dry_run and client is None:
        client = BackendTelemetryClient(backend_url=backend_url)

    cam_cfg = estimator.resolve_camera_config(source_id=source_id, intersection_id=intersection_id)
    rois_raw = (
        [
            {"approach_id": r.approach_id, "polygon_norm": r.polygon_norm}
            for r in cam_cfg.rois
        ]
        if cam_cfg is not None
        else []
    )

    video_fps = cap.get(cv2.CAP_PROP_FPS)
    effective_fps = video_fps if video_fps and video_fps > 0 else 10.0

    writer: cv2.VideoWriter | None = None
    frame_idx = 0
    processed_count = 0
    telemetry_sent = 0
    telemetry_failed = 0
    frames_published = 0
    frames_failed = 0
    publish_interval = max(1, int(video_frame_every))

    try:
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                break

            frame_idx += 1
            if sample_every > 1 and (frame_idx - 1) % sample_every != 0:
                continue

            payload = process_frame(
                frame=frame,
                detector=detector,
                tracker=tracker,
                estimator=estimator,
                source_id=source_id,
                intersection_id=intersection_id,
                frame_id=frame_idx,
                fps=effective_fps / max(1, sample_every),
                emergency_detector=emergency_detector if enable_emergency_detection else None,
            )
            processed_count += 1

            summary_parts = [
                f"{app.approach_id}: {app.total_vehicles} ({app.congestion_level.value}, score={app.density_score:.2f})"
                for app in payload.approaches
            ]
            logger.info(
                "[%s|%s] frame=%d detections=%d unique_total=%d | %s",
                source_id,
                intersection_id,
                frame_idx,
                len(payload.detections),
                tracker.total_unique_vehicles,
                ", ".join(summary_parts) if summary_parts else "no ROIs configured",
            )

            if client is not None:
                resp = client.send_density_safe(payload)
                if resp is not None:
                    telemetry_sent += 1
                else:
                    telemetry_failed += 1

            should_publish_frame = (
                publish_video
                and client is not None
                and ((processed_count - 1) % publish_interval == 0)
            )

            if should_publish_frame or display or output_video:
                annotated = draw_detections(frame, payload.detections, rois=rois_raw)
                if should_publish_frame and client is not None:
                    try:
                        jpeg_bytes = encode_frame_jpeg(annotated, jpeg_quality=jpeg_quality)
                        frame_resp = client.send_camera_frame_safe(
                            intersection_id=intersection_id,
                            source_id=source_id,
                            frame_id=frame_idx,
                            jpeg_bytes=jpeg_bytes,
                        )
                        if frame_resp is not None:
                            frames_published += 1
                        else:
                            frames_failed += 1
                    except Exception as exc:  # noqa: BLE001
                        frames_failed += 1
                        logger.error("Failed to encode/publish frame %d: %s", frame_idx, exc)

                if output_video:
                    if writer is None:
                        h, w = annotated.shape[:2]
                        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
                        writer = cv2.VideoWriter(output_video, fourcc, effective_fps, (w, h))
                    writer.write(annotated)
                if display:
                    cv2.imshow(f"CV Traffic Monitor - {intersection_id}", annotated)
                    if cv2.waitKey(1) & 0xFF == ord("q"):
                        break

            if max_frames is not None and processed_count >= max_frames:
                break
    finally:
        cap.release()
        if writer is not None:
            writer.release()
        if display:
            cv2.destroyAllWindows()

    logger.info(
        "[%s|%s] Pipeline finished. processed_frames=%d unique_vehicles=%d unique_by_class=%s "
        "telemetry_sent=%d telemetry_failed=%d frames_published=%d frames_failed=%d",
        source_id,
        intersection_id,
        processed_count,
        tracker.total_unique_vehicles,
        estimator.get_unique_counts()["by_class"],
        telemetry_sent,
        telemetry_failed,
        frames_published,
        frames_failed,
    )
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="CV Vehicle Detection & Traffic Density Runner")
    parser.add_argument("--source", default="0", help="Video file path, RTSP URL, or webcam index")
    parser.add_argument("--intersection", default="INT-01", help="Target canonical intersection ID")
    parser.add_argument("--source-id", default="cam-int01", help="Camera source ID in ROI config")
    parser.add_argument("--rois", default=str(DEFAULT_ROI_CONFIG), help="Path to camera_rois.json")
    parser.add_argument("--weights", default=DEFAULT_WEIGHTS_PATH, help="Path to YOLO model weights")
    parser.add_argument("--conf", type=float, default=0.35, help="Detection confidence threshold")
    parser.add_argument("--device", default="cpu", help="Inference device ('cpu' or CUDA device)")
    parser.add_argument(
        "--capacity",
        type=int,
        default=DEFAULT_APPROACH_CAPACITY,
        help="Default road capacity C_i when not specified per ROI",
    )
    parser.add_argument("--backend-url", default="http://127.0.0.1:8000", help="FastAPI base URL")
    parser.add_argument("--sample-every", type=int, default=1, help="Process every Nth frame")
    parser.add_argument("--max-frames", type=int, default=None, help="Stop after N processed frames")
    parser.add_argument("--display", action="store_true", help="Display annotated OpenCV window")
    parser.add_argument("--output-video", default=None, help="Optional path to save annotated MP4")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run detection and density estimation without posting to backend",
    )
    parser.add_argument(
        "--publish-video",
        action="store_true",
        help="Publish annotated JPEG frames to /api/v1/camera/frames/{intersection_id}",
    )
    parser.add_argument(
        "--video-frame-every",
        type=int,
        default=2,
        help="Publish every Nth processed frame when --publish-video is enabled",
    )
    parser.add_argument(
        "--jpeg-quality",
        type=int,
        default=80,
        help="JPEG encoding quality (1-100) for published camera frames",
    )
    parser.add_argument(
        "--emergency-conf",
        type=float,
        default=0.65,
        help="Confidence threshold for emergency vehicle classification",
    )
    parser.add_argument(
        "--emergency-weights",
        default=None,
        help="Optional path to fine-tuned emergency classifier YOLO weights",
    )
    parser.add_argument(
        "--disable-emergency",
        action="store_true",
        help="Disable emergency vehicle detection",
    )
    return parser


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = build_arg_parser().parse_args()
    exit_code = run_pipeline(
        source=args.source,
        intersection_id=args.intersection,
        source_id=args.source_id,
        rois_path=args.rois,
        weights_path=args.weights,
        conf_threshold=args.conf,
        device=args.device,
        default_capacity=args.capacity,
        backend_url=args.backend_url,
        sample_every=args.sample_every,
        max_frames=args.max_frames,
        display=args.display,
        output_video=args.output_video,
        dry_run=args.dry_run,
        publish_video=args.publish_video,
        video_frame_every=args.video_frame_every,
        jpeg_quality=args.jpeg_quality,
        emergency_conf_threshold=args.emergency_conf,
        emergency_weights_path=args.emergency_weights,
        enable_emergency_detection=not args.disable_emergency,
    )
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
