"""YOLO + OpenCV vehicle detection and frame annotation utilities."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import cv2
import numpy as np

from traffic_contracts import BoundingBox, VehicleClass, VehicleDetection

# Standard COCO class IDs for the four supported road vehicle categories.
COCO_VEHICLE_CLASS_MAP: dict[int, VehicleClass] = {
    2: VehicleClass.CAR,
    3: VehicleClass.MOTORCYCLE,
    5: VehicleClass.BUS,
    7: VehicleClass.TRUCK,
}

# Name-based fallback for custom-trained YOLO weights.
NAME_VEHICLE_CLASS_MAP: dict[str, VehicleClass] = {
    "car": VehicleClass.CAR,
    "motorcycle": VehicleClass.MOTORCYCLE,
    "motorbike": VehicleClass.MOTORCYCLE,
    "bus": VehicleClass.BUS,
    "truck": VehicleClass.TRUCK,
    "ambulance": VehicleClass.AMBULANCE,
    "fire_truck": VehicleClass.FIRE_TRUCK,
    "police": VehicleClass.POLICE,
}

# Distinct BGR colors per vehicle class for OpenCV visualization.
CLASS_COLORS_BGR: dict[VehicleClass, tuple[int, int, int]] = {
    VehicleClass.CAR: (64, 200, 90),
    VehicleClass.MOTORCYCLE: (255, 190, 40),
    VehicleClass.BUS: (40, 140, 255),
    VehicleClass.TRUCK: (60, 80, 235),
    VehicleClass.AMBULANCE: (0, 0, 255),
    VehicleClass.FIRE_TRUCK: (0, 40, 255),
    VehicleClass.POLICE: (255, 80, 40),
}


DEFAULT_WEIGHTS_PATH = "cv_module/models/yolo11n.pt"
_PROJECT_ROOT = Path(__file__).resolve().parents[2]


class DetectorUnavailableError(RuntimeError):
    """Raised when inference is requested without a loaded model or valid weights."""


def map_yolo_class(
    class_id: int | None = None,
    class_name: str | None = None,
) -> VehicleClass | None:
    """Map a YOLO class ID or label name to a supported ``VehicleClass``.

    Returns ``None`` for non-vehicle classes (e.g. person, traffic light).
    """
    if class_name is not None:
        normalized = class_name.strip().lower().replace("-", "_").replace(" ", "_")
        if normalized in NAME_VEHICLE_CLASS_MAP:
            return NAME_VEHICLE_CLASS_MAP[normalized]

    if class_id is not None and class_id in COCO_VEHICLE_CLASS_MAP:
        return COCO_VEHICLE_CLASS_MAP[class_id]

    return None


def _clamp_unit(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


class YOLOVehicleDetector:
    """OpenCV + Ultralytics YOLO vehicle detector running on CPU or GPU.

    Missing weights or unavailable Ultralytics dependencies are recorded on the
    instance (``available = False``) rather than fabricating detections.
    """

    def __init__(
        self,
        weights_path: str = DEFAULT_WEIGHTS_PATH,
        conf_threshold: float = 0.35,
        device: str = "cpu",
        default_approach_id: str = "unassigned",
        yolo_cls: Any | None = None,
    ) -> None:
        self.weights_path = weights_path
        self.conf_threshold = conf_threshold
        self.device = device
        self.default_approach_id = default_approach_id
        self._model: Any | None = None
        self.available: bool = False
        self.unavailable_reason: str | None = None

        self._load_model(yolo_cls=yolo_cls)

    @staticmethod
    def _resolve_weights_path(weights_path: str) -> Path:
        candidate = Path(weights_path)
        if candidate.is_absolute() or candidate.is_file():
            return candidate
        root_candidate = _PROJECT_ROOT / candidate
        if root_candidate.is_file():
            return root_candidate
        return candidate

    def _load_model(self, yolo_cls: Any | None = None) -> None:
        weights_file = self._resolve_weights_path(self.weights_path)
        if not weights_file.is_file():
            self.available = False
            self.unavailable_reason = f"Model weights not found: {self.weights_path}"
            return

        if yolo_cls is None:
            try:
                from ultralytics import YOLO  # type: ignore[import-not-found]

                yolo_cls = YOLO
            except Exception as exc:  # noqa: BLE001 - catch ImportError/PermissionError/env issues
                self.available = False
                self.unavailable_reason = f"Ultralytics YOLO unavailable: {exc}"
                return

        try:
            self._model = yolo_cls(str(weights_file))
            self.available = True
            self.unavailable_reason = None
        except Exception as exc:  # noqa: BLE001
            self._model = None
            self.available = False
            self.unavailable_reason = f"Failed to load YOLO weights '{self.weights_path}': {exc}"

    def detect_frame(self, frame: Any) -> list[VehicleDetection]:
        """Run object detection on a single BGR frame and return shared ``VehicleDetection`` models."""
        if not self.available or self._model is None:
            raise DetectorUnavailableError(
                self.unavailable_reason or "Vehicle detector is not available."
            )

        if frame is None or not isinstance(frame, np.ndarray) or frame.size == 0 or frame.ndim < 2:
            raise ValueError("Invalid or empty image frame provided to detect_frame.")

        height, width = frame.shape[:2]
        if width <= 0 or height <= 0:
            raise ValueError(f"Frame has non-positive dimensions: {width}x{height}")

        results = self._model.predict(
            source=frame,
            conf=self.conf_threshold,
            device=self.device,
            verbose=False,
        )
        if not results:
            return []

        result = results[0]
        boxes = getattr(result, "boxes", None)
        if boxes is None or len(boxes) == 0:
            return []

        names = getattr(result, "names", None) or getattr(self._model, "names", {}) or {}
        detections: list[VehicleDetection] = []

        xyxy_list = boxes.xyxy.tolist() if hasattr(boxes.xyxy, "tolist") else list(boxes.xyxy)
        conf_list = boxes.conf.tolist() if hasattr(boxes.conf, "tolist") else list(boxes.conf)
        cls_list = boxes.cls.tolist() if hasattr(boxes.cls, "tolist") else list(boxes.cls)

        for coords, conf, cls_val in zip(xyxy_list, conf_list, cls_list):
            cls_id = int(cls_val)
            cls_name = names.get(cls_id) if isinstance(names, dict) else None
            vehicle_class = map_yolo_class(class_id=cls_id, class_name=cls_name)
            if vehicle_class is None:
                continue

            x1, y1, x2, y2 = (float(coords[0]), float(coords[1]), float(coords[2]), float(coords[3]))
            bbox = BoundingBox(
                x1=_clamp_unit(x1 / width),
                y1=_clamp_unit(y1 / height),
                x2=_clamp_unit(x2 / width),
                y2=_clamp_unit(y2 / height),
            )
            detections.append(
                VehicleDetection(
                    track_id=None,
                    vehicle_class=vehicle_class,
                    confidence=round(_clamp_unit(float(conf)), 4),
                    approach_id=self.default_approach_id,
                    bbox=bbox,
                    is_emergency=False,
                )
            )

        return detections


def draw_detections(
    frame: np.ndarray,
    detections: list[VehicleDetection],
    rois: list[dict[str, Any]] | None = None,
) -> np.ndarray:
    """Draw ROI polygons, bounding boxes, track IDs, class labels, and confidence scores."""
    annotated = frame.copy()
    height, width = annotated.shape[:2]

    if rois:
        for roi in rois:
            poly_norm = roi.get("polygon_norm", [])
            if len(poly_norm) < 3:
                continue
            pts = np.array(
                [[int(pt[0] * width), int(pt[1] * height)] for pt in poly_norm],
                dtype=np.int32,
            )
            cv2.polylines(annotated, [pts], isClosed=True, color=(0, 220, 220), thickness=2)
            label = roi.get("approach_id", "")
            if label:
                cv2.putText(
                    annotated,
                    label,
                    (int(pts[0][0]), max(18, int(pts[0][1]) - 6)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.55,
                    (0, 220, 220),
                    2,
                )

    for det in detections:
        if det.bbox is None:
            continue
        x1 = int(det.bbox.x1 * width)
        y1 = int(det.bbox.y1 * height)
        x2 = int(det.bbox.x2 * width)
        y2 = int(det.bbox.y2 * height)
        color = (0, 0, 255) if det.is_emergency else CLASS_COLORS_BGR.get(det.vehicle_class, (200, 200, 200))

        cv2.rectangle(annotated, (x1, y1), (x2, y2), color, 3 if det.is_emergency else 2)
        id_part = f" #{det.track_id}" if det.track_id is not None else ""
        emg_tag = " [EMERGENCY]" if det.is_emergency else ""
        label = f"{det.vehicle_class.value}{id_part} {det.confidence:.2f}{emg_tag}"
        cv2.putText(
            annotated,
            label,
            (x1, max(16, y1 - 6)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            color,
            2,
        )

    return annotated


def encode_frame_jpeg(
    frame: np.ndarray,
    jpeg_quality: int = 80,
    max_width: int | None = 1280,
) -> bytes:
    """Encode a BGR OpenCV frame as JPEG bytes with optional max-width downscaling."""
    if frame is None or not isinstance(frame, np.ndarray) or frame.size == 0 or frame.ndim < 2:
        raise ValueError("Invalid or empty image frame provided for JPEG encoding.")

    quality = max(1, min(100, int(jpeg_quality)))
    image = frame
    height, width = image.shape[:2]
    if max_width is not None and max_width > 0 and width > max_width:
        scale = max_width / float(width)
        new_height = max(1, int(round(height * scale)))
        image = cv2.resize(image, (max_width, new_height), interpolation=cv2.INTER_AREA)

    ok, encoded = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok or encoded is None:
        raise ValueError("OpenCV failed to encode frame as JPEG.")
    return encoded.tobytes()


class VehicleDetectorStub:
    """Legacy Phase 1 interface stub retained for backward compatibility."""

    def __init__(
        self,
        weights_path: str = DEFAULT_WEIGHTS_PATH,
        conf_threshold: float = 0.35,
    ) -> None:
        self.weights_path = weights_path
        self.conf_threshold = conf_threshold

    def detect_frame(self, frame: Any) -> list[VehicleDetection]:
        """Run object detection on a single BGR frame and return shared VehicleDetection models."""
        raise NotImplementedError("Use YOLOVehicleDetector for live inference.")
