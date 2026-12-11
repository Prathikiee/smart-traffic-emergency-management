"""Emergency vehicle (ambulance) recognition and duplicate-sighting suppression.

Note on available model assets:
    The repository currently ships standard COCO ``yolo11n.pt`` weights, which
    do not include an ``ambulance`` class. To avoid fabricating detections or
    misclassifying every white van as an ambulance, ``EmergencyVehicleDetector``
    uses a strict multi-cue visual heuristic (emergency lightbar/beacon +
    high-visibility emergency livery contrast) and optionally supports a
    dedicated fine-tuned YOLO weights file via ``emergency_weights_path``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from traffic_contracts import VehicleClass, VehicleDetection

EMERGENCY_VEHICLE_CLASSES: frozenset[VehicleClass] = frozenset(
    {
        VehicleClass.AMBULANCE,
        VehicleClass.FIRE_TRUCK,
        VehicleClass.POLICE,
    }
)


@dataclass(frozen=True)
class EmergencySighting:
    """Structured metadata for a confirmed emergency vehicle sighting."""

    track_id: int | None
    intersection_id: str
    approach_id: str | None
    source_id: str
    frame_id: int
    confidence: float
    timestamp: datetime
    vehicle_type: VehicleClass
    is_emergency: bool = True


def _extract_crop(frame: np.ndarray, det: VehicleDetection) -> np.ndarray | None:
    if det.bbox is None or frame is None or frame.size == 0:
        return None
    h, w = frame.shape[:2]
    x1 = max(0, min(w - 1, int(det.bbox.x1 * w)))
    y1 = max(0, min(h - 1, int(det.bbox.y1 * h)))
    x2 = max(0, min(w, int(det.bbox.x2 * w)))
    y2 = max(0, min(h, int(det.bbox.y2 * h)))
    if x2 - x1 < 12 or y2 - y1 < 12:
        return None
    return frame[y1:y2, x1:x2]


def score_ambulance_visual_cues(crop_bgr: np.ndarray) -> tuple[float, dict[str, float]]:
    """Evaluate multi-cue visual evidence for an ambulance on a BGR vehicle crop.

    Requires corroborating cues (emergency lightbar/beacon colors in the upper
    region AND emergency livery contrast on a light/white body) so plain white
    vans or ordinary cars do not pass the emergency confidence threshold.
    """
    if crop_bgr is None or crop_bgr.size == 0 or crop_bgr.ndim < 3:
        return 0.0, {"beacon": 0.0, "livery": 0.0, "white_body": 0.0}

    hsv = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2HSV)
    ch, cw = hsv.shape[:2]
    top_band = hsv[: max(1, int(ch * 0.30)), :]
    body_band = hsv[max(0, int(ch * 0.20)) : max(1, int(ch * 0.85)), :]

    # Cue 1: Emergency beacon / lightbar (saturated bright blue or red in roof band)
    blue_beacon = (
        (top_band[:, :, 0] >= 95)
        & (top_band[:, :, 0] <= 130)
        & (top_band[:, :, 1] >= 140)
        & (top_band[:, :, 2] >= 180)
    )
    red_beacon = (
        ((top_band[:, :, 0] <= 10) | (top_band[:, :, 0] >= 170))
        & (top_band[:, :, 1] >= 150)
        & (top_band[:, :, 2] >= 180)
    )
    beacon_ratio = float(np.mean(blue_beacon | red_beacon))
    beacon_score = min(1.0, beacon_ratio / 0.015) if beacon_ratio >= 0.003 else 0.0

    # Cue 2: High-visibility emergency livery (red/orange/fluorescent yellow-green markings)
    red_livery = (
        ((body_band[:, :, 0] <= 12) | (body_band[:, :, 0] >= 168))
        & (body_band[:, :, 1] >= 135)
        & (body_band[:, :, 2] >= 110)
    )
    battenburg_yellow = (
        (body_band[:, :, 0] >= 22)
        & (body_band[:, :, 0] <= 42)
        & (body_band[:, :, 1] >= 135)
        & (body_band[:, :, 2] >= 140)
    )
    livery_ratio = float(np.mean(red_livery | battenburg_yellow))
    livery_score = min(1.0, livery_ratio / 0.05) if livery_ratio >= 0.012 else 0.0

    # Cue 3: Light/white vehicle body (low saturation, high brightness)
    white_mask = (body_band[:, :, 1] <= 55) & (body_band[:, :, 2] >= 165)
    white_ratio = float(np.mean(white_mask))
    white_score = min(1.0, white_ratio / 0.35) if white_ratio >= 0.15 else 0.0

    # Gate: at least two independent cues must be active; plain white vehicles score <= 0.25.
    active_cues = sum(1 for s in (beacon_score, livery_score, white_score) if s > 0.0)
    if active_cues < 2 or (beacon_score == 0.0 and livery_score == 0.0):
        combined = 0.25 * white_score
    else:
        combined = 0.45 * beacon_score + 0.35 * livery_score + 0.20 * white_score

    return round(min(1.0, max(0.0, combined)), 4), {
        "beacon": round(beacon_score, 4),
        "livery": round(livery_score, 4),
        "white_body": round(white_score, 4),
    }


class EmergencyVehicleDetector:
    """Identifies emergency vehicles and suppresses duplicate sightings per track."""

    def __init__(
        self,
        conf_threshold: float = 0.65,
        emergency_weights_path: str | None = None,
        cooldown_frames: int | None = None,
        device: str = "cpu",
        yolo_cls: Any | None = None,
    ) -> None:
        self.conf_threshold = max(0.0, min(1.0, float(conf_threshold)))
        self.emergency_weights_path = emergency_weights_path
        self.cooldown_frames = cooldown_frames
        self.device = device
        self._classifier_model: Any | None = None
        self.classifier_available: bool = False
        self._reported_tracks: dict[int, int] = {}

        if emergency_weights_path:
            self._load_classifier(emergency_weights_path, yolo_cls=yolo_cls)

    def _load_classifier(self, weights_path: str, yolo_cls: Any | None = None) -> None:
        path = Path(weights_path)
        if not path.is_file():
            self.classifier_available = False
            return
        if yolo_cls is None:
            try:
                from ultralytics import YOLO  # type: ignore[import-not-found]

                yolo_cls = YOLO
            except Exception:  # noqa: BLE001
                self.classifier_available = False
                return
        try:
            self._classifier_model = yolo_cls(str(path))
            self.classifier_available = True
        except Exception:  # noqa: BLE001
            self._classifier_model = None
            self.classifier_available = False

    def _should_emit_sighting(self, track_id: int | None, frame_id: int) -> bool:
        if track_id is None:
            return True
        last_frame = self._reported_tracks.get(track_id)
        if last_frame is None:
            return True
        if self.cooldown_frames is not None and (frame_id - last_frame) >= self.cooldown_frames:
            return True
        return False

    def _mark_reported(self, track_id: int | None, frame_id: int) -> None:
        if track_id is not None:
            self._reported_tracks[track_id] = frame_id

    def evaluate_detections(
        self,
        frame: np.ndarray,
        detections: list[VehicleDetection],
        source_id: str,
        intersection_id: str,
        frame_id: int,
        timestamp: datetime | None = None,
    ) -> tuple[list[VehicleDetection], list[VehicleDetection], list[EmergencySighting]]:
        """Evaluate tracked detections for emergency vehicles.

        Returns:
            ``(updated_detections, new_emergency_detections, new_sightings)``
            where ``new_emergency_detections`` and ``new_sightings`` suppress
            repeated events for already-reported ``track_id`` values.
        """
        ts = timestamp or datetime.now(timezone.utc)
        updated: list[VehicleDetection] = []
        new_emergency_detections: list[VehicleDetection] = []
        new_sightings: list[EmergencySighting] = []

        for det in detections:
            is_emergency = det.is_emergency or (det.vehicle_class in EMERGENCY_VEHICLE_CLASSES)
            emergency_conf = det.confidence if is_emergency else 0.0
            vehicle_cls = det.vehicle_class

            if not is_emergency:
                crop = _extract_crop(frame, det)
                if crop is not None:
                    cue_score, _ = score_ambulance_visual_cues(crop)
                    if cue_score >= self.conf_threshold:
                        is_emergency = True
                        emergency_conf = cue_score
                        vehicle_cls = VehicleClass.AMBULANCE

            if is_emergency and emergency_conf >= self.conf_threshold:
                updated_det = det.model_copy(
                    update={
                        "vehicle_class": vehicle_cls
                        if vehicle_cls in EMERGENCY_VEHICLE_CLASSES
                        else VehicleClass.AMBULANCE,
                        "confidence": round(emergency_conf, 4),
                        "is_emergency": True,
                    }
                )
                updated.append(updated_det)

                if self._should_emit_sighting(updated_det.track_id, frame_id):
                    self._mark_reported(updated_det.track_id, frame_id)
                    new_emergency_detections.append(updated_det)
                    approach = (
                        updated_det.approach_id
                        if updated_det.approach_id and updated_det.approach_id != "unassigned"
                        else None
                    )
                    new_sightings.append(
                        EmergencySighting(
                            track_id=updated_det.track_id,
                            intersection_id=intersection_id,
                            approach_id=approach,
                            source_id=source_id,
                            frame_id=frame_id,
                            confidence=updated_det.confidence,
                            timestamp=ts,
                            vehicle_type=updated_det.vehicle_class,
                            is_emergency=True,
                        )
                    )
            else:
                updated.append(det)

        return updated, new_emergency_detections, new_sightings
