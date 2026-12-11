"""Concurrent six-camera CV pipeline launcher (INT-01 through INT-06)."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import logging
from pathlib import Path
import signal
import subprocess
import sys
import time
from typing import Any

from cv_module.src.density import DEFAULT_APPROACH_CAPACITY
from cv_module.src.detector import DEFAULT_WEIGHTS_PATH
from cv_module.src.runner import DEFAULT_ROI_CONFIG

logger = logging.getLogger("cv_module.multi_runner")

DEFAULT_MULTI_CAMERA_CONFIG = Path(__file__).resolve().parents[1] / "config" / "cameras_6x.json"


@dataclass(frozen=True)
class CameraFeedConfig:
    """Single camera feed mapping a video source to an intersection and source ID."""

    source_id: str
    intersection_id: str
    video_path: str


def load_camera_feeds(
    config_path: str | Path = DEFAULT_MULTI_CAMERA_CONFIG,
    check_exists: bool = False,
) -> list[CameraFeedConfig]:
    """Load and validate unique camera-to-intersection mappings from JSON."""
    path = Path(config_path)
    raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    cameras_raw = raw.get("cameras", [])
    if not cameras_raw:
        raise ValueError(f"No camera feeds configured in {path}")

    seen_sources: set[str] = set()
    seen_intersections: set[str] = set()
    feeds: list[CameraFeedConfig] = []

    for entry in cameras_raw:
        source_id = str(entry["source_id"]).strip()
        intersection_id = str(entry["intersection_id"]).strip()
        video_path = str(entry["video_path"]).strip()

        if not source_id or not intersection_id or not video_path:
            raise ValueError(f"Invalid camera entry in {path}: {entry}")
        if source_id in seen_sources:
            raise ValueError(f"Duplicate source_id '{source_id}' in {path}")
        if intersection_id in seen_intersections:
            raise ValueError(f"Duplicate intersection_id '{intersection_id}' in {path}")

        if check_exists and "://" not in video_path and not Path(video_path).is_file():
            raise FileNotFoundError(
                f"Video file for {intersection_id} ({source_id}) not found: {video_path}"
            )

        seen_sources.add(source_id)
        seen_intersections.add(intersection_id)
        feeds.append(
            CameraFeedConfig(
                source_id=source_id,
                intersection_id=intersection_id,
                video_path=video_path,
            )
        )

    return feeds


def build_worker_command(
    feed: CameraFeedConfig,
    rois_path: str | Path = DEFAULT_ROI_CONFIG,
    weights_path: str = DEFAULT_WEIGHTS_PATH,
    conf_threshold: float = 0.35,
    device: str = "cpu",
    default_capacity: int = DEFAULT_APPROACH_CAPACITY,
    backend_url: str = "http://127.0.0.1:8000",
    sample_every: int = 3,
    max_frames: int | None = None,
    publish_video: bool = True,
    video_frame_every: int = 2,
    jpeg_quality: int = 80,
    dry_run: bool = False,
) -> list[str]:
    """Build an isolated ``cv_module.src.runner`` subprocess command for one camera."""
    cmd = [
        sys.executable,
        "-m",
        "cv_module.src.runner",
        "--source",
        feed.video_path,
        "--intersection",
        feed.intersection_id,
        "--source-id",
        feed.source_id,
        "--rois",
        str(rois_path),
        "--weights",
        weights_path,
        "--conf",
        str(conf_threshold),
        "--device",
        device,
        "--capacity",
        str(default_capacity),
        "--backend-url",
        backend_url,
        "--sample-every",
        str(sample_every),
        "--video-frame-every",
        str(video_frame_every),
        "--jpeg-quality",
        str(jpeg_quality),
    ]
    if max_frames is not None:
        cmd.extend(["--max-frames", str(max_frames)])
    if publish_video:
        cmd.append("--publish-video")
    if dry_run:
        cmd.append("--dry-run")
    return cmd


def _terminate_processes(processes: list[tuple[CameraFeedConfig, subprocess.Popen[Any]]]) -> None:
    for feed, proc in processes:
        if proc.poll() is None:
            logger.info("Stopping camera worker [%s|%s] (pid=%d)", feed.source_id, feed.intersection_id, proc.pid)
            proc.terminate()

    deadline = time.monotonic() + 5.0
    for feed, proc in processes:
        if proc.poll() is None:
            remaining = max(0.1, deadline - time.monotonic())
            try:
                proc.wait(timeout=remaining)
            except subprocess.TimeoutExpired:
                logger.warning("Killing unresponsive worker [%s|%s] (pid=%d)", feed.source_id, feed.intersection_id, proc.pid)
                proc.kill()
                proc.wait()


def run_multi_camera(
    config_path: str | Path = DEFAULT_MULTI_CAMERA_CONFIG,
    rois_path: str | Path = DEFAULT_ROI_CONFIG,
    weights_path: str = DEFAULT_WEIGHTS_PATH,
    conf_threshold: float = 0.35,
    device: str = "cpu",
    default_capacity: int = DEFAULT_APPROACH_CAPACITY,
    backend_url: str = "http://127.0.0.1:8000",
    sample_every: int = 3,
    max_frames: int | None = None,
    publish_video: bool = True,
    video_frame_every: int = 2,
    jpeg_quality: int = 80,
    dry_run: bool = False,
) -> int:
    """Launch all configured camera pipelines concurrently and manage clean shutdown."""
    feeds = load_camera_feeds(config_path, check_exists=True)
    processes: list[tuple[CameraFeedConfig, subprocess.Popen[Any]]] = []
    stop_requested = False

    def _handle_signal(signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True
        logger.info("Received signal %d; shutting down %d camera workers...", signum, len(processes))

    prev_sigint = signal.getsignal(signal.SIGINT)
    prev_sigterm = signal.getsignal(signal.SIGTERM)
    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    try:
        for feed in feeds:
            cmd = build_worker_command(
                feed=feed,
                rois_path=rois_path,
                weights_path=weights_path,
                conf_threshold=conf_threshold,
                device=device,
                default_capacity=default_capacity,
                backend_url=backend_url,
                sample_every=sample_every,
                max_frames=max_frames,
                publish_video=publish_video,
                video_frame_every=video_frame_every,
                jpeg_quality=jpeg_quality,
                dry_run=dry_run,
            )
            proc = subprocess.Popen(cmd)
            processes.append((feed, proc))
            logger.info(
                "Started worker [%s|%s] pid=%d source=%s",
                feed.source_id,
                feed.intersection_id,
                proc.pid,
                feed.video_path,
            )

        while not stop_requested:
            if all(proc.poll() is not None for _, proc in processes):
                break
            time.sleep(0.25)

        if stop_requested:
            _terminate_processes(processes)
            return 0

        exit_codes = {feed.intersection_id: proc.returncode for feed, proc in processes}
        failed = {k: v for k, v in exit_codes.items() if v not in (0, None)}
        if failed:
            logger.error("One or more camera workers exited with errors: %s", failed)
            return 1

        logger.info("All %d camera workers completed cleanly.", len(processes))
        return 0
    except KeyboardInterrupt:
        _terminate_processes(processes)
        return 0
    finally:
        _terminate_processes(processes)
        signal.signal(signal.SIGINT, prev_sigint)
        signal.signal(signal.SIGTERM, prev_sigterm)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Six-Camera Concurrent CV Pipeline Launcher")
    parser.add_argument("--config", default=str(DEFAULT_MULTI_CAMERA_CONFIG), help="Path to cameras_6x.json")
    parser.add_argument("--rois", default=str(DEFAULT_ROI_CONFIG), help="Path to camera_rois.json")
    parser.add_argument("--weights", default=DEFAULT_WEIGHTS_PATH, help="Path to YOLO model weights")
    parser.add_argument("--conf", type=float, default=0.35, help="Detection confidence threshold")
    parser.add_argument("--device", default="cpu", help="Inference device ('cpu' or CUDA device)")
    parser.add_argument("--capacity", type=int, default=DEFAULT_APPROACH_CAPACITY, help="Default road capacity C_i")
    parser.add_argument("--backend-url", default="http://127.0.0.1:8000", help="FastAPI base URL")
    parser.add_argument("--sample-every", type=int, default=3, help="Process every Nth frame per camera")
    parser.add_argument("--max-frames", type=int, default=None, help="Optional max processed frames per camera")
    parser.add_argument(
        "--no-publish-video",
        action="store_true",
        help="Disable JPEG frame publishing (telemetry only)",
    )
    parser.add_argument("--video-frame-every", type=int, default=2, help="Publish every Nth processed frame")
    parser.add_argument("--jpeg-quality", type=int, default=80, help="JPEG quality (1-100)")
    parser.add_argument("--dry-run", action="store_true", help="Run without posting to backend")
    return parser


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = build_arg_parser().parse_args()
    exit_code = run_multi_camera(
        config_path=args.config,
        rois_path=args.rois,
        weights_path=args.weights,
        conf_threshold=args.conf,
        device=args.device,
        default_capacity=args.capacity,
        backend_url=args.backend_url,
        sample_every=args.sample_every,
        max_frames=args.max_frames,
        publish_video=not args.no_publish_video,
        video_frame_every=args.video_frame_every,
        jpeg_quality=args.jpeg_quality,
        dry_run=args.dry_run,
    )
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
