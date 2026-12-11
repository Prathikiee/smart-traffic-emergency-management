"""YOLO vehicle detector interface stub (no inference implementation yet)."""

from typing import Any

from traffic_contracts import VehicleDetection


class VehicleDetectorStub:
    """Interface boundary for OpenCV + YOLO detection pipeline."""

    def __init__(self, weights_path: str = "yolov8n.pt", conf_threshold: float = 0.35) -> None:
        self.weights_path = weights_path
        self.conf_threshold = conf_threshold

    def detect_frame(self, frame: Any) -> list[VehicleDetection]:
        """Run object detection on a single BGR frame and return shared VehicleDetection models."""
        raise NotImplementedError("YOLO detection will be implemented in cv_module Phase 2.")
