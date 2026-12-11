"""Lightweight persistent multi-object tracker using IoU and centroid matching."""

from __future__ import annotations

from dataclasses import dataclass
import math

from traffic_contracts import BoundingBox, VehicleClass, VehicleDetection


def compute_iou(box_a: BoundingBox, box_b: BoundingBox) -> float:
    """Compute Intersection-over-Union (IoU) for two normalized bounding boxes."""
    inter_x1 = max(box_a.x1, box_b.x1)
    inter_y1 = max(box_a.y1, box_b.y1)
    inter_x2 = min(box_a.x2, box_b.x2)
    inter_y2 = min(box_a.y2, box_b.y2)

    inter_w = max(0.0, inter_x2 - inter_x1)
    inter_h = max(0.0, inter_y2 - inter_y1)
    inter_area = inter_w * inter_h
    if inter_area <= 0.0:
        return 0.0

    area_a = max(0.0, box_a.x2 - box_a.x1) * max(0.0, box_a.y2 - box_a.y1)
    area_b = max(0.0, box_b.x2 - box_b.x1) * max(0.0, box_b.y2 - box_b.y1)
    union = area_a + area_b - inter_area
    if union <= 0.0:
        return 0.0
    return inter_area / union


def _centroid(box: BoundingBox) -> tuple[float, float]:
    return ((box.x1 + box.x2) * 0.5, (box.y1 + box.y2) * 0.5)


def _centroid_distance(box_a: BoundingBox, box_b: BoundingBox) -> float:
    ax, ay = _centroid(box_a)
    bx, by = _centroid(box_b)
    return math.hypot(ax - bx, ay - by)


@dataclass
class _TrackState:
    track_id: int
    bbox: BoundingBox
    vehicle_class: VehicleClass
    missed_frames: int = 0


class VehicleTracker:
    """Assigns persistent ``track_id`` values across frames without double-counting."""

    def __init__(
        self,
        iou_threshold: float = 0.25,
        max_centroid_distance: float = 0.12,
        max_missed_frames: int = 5,
    ) -> None:
        self.iou_threshold = iou_threshold
        self.max_centroid_distance = max_centroid_distance
        self.max_missed_frames = max_missed_frames
        self._next_track_id = 1
        self._tracks: dict[int, _TrackState] = {}
        self.seen_track_ids: set[int] = set()
        self.seen_tracks_by_class: dict[VehicleClass, set[int]] = {}

    def update(self, detections: list[VehicleDetection]) -> list[VehicleDetection]:
        """Match frame detections to active tracks and return detections with ``track_id`` set."""
        if not detections:
            self._age_unmatched_tracks(matched_ids=set())
            return []

        # Build candidate (score, track_id, det_idx) pairs for detections with bounding boxes.
        candidates: list[tuple[float, int, int]] = []
        for det_idx, det in enumerate(detections):
            if det.bbox is None:
                continue
            for track_id, track in self._tracks.items():
                iou = compute_iou(track.bbox, det.bbox)
                dist = _centroid_distance(track.bbox, det.bbox)
                same_class = track.vehicle_class == det.vehicle_class

                if iou >= self.iou_threshold and (same_class or iou >= 0.5):
                    score = 1.0 + iou + (0.1 if same_class else 0.0)
                    candidates.append((score, track_id, det_idx))
                elif same_class and dist <= self.max_centroid_distance:
                    score = max(0.01, 1.0 - dist)
                    candidates.append((score, track_id, det_idx))

        candidates.sort(key=lambda item: item[0], reverse=True)

        matched_tracks: set[int] = set()
        matched_dets: dict[int, int] = {}
        for _, track_id, det_idx in candidates:
            if track_id in matched_tracks or det_idx in matched_dets:
                continue
            matched_tracks.add(track_id)
            matched_dets[det_idx] = track_id

        self._age_unmatched_tracks(matched_ids=matched_tracks)

        tracked_detections: list[VehicleDetection] = []
        for det_idx, det in enumerate(detections):
            if det_idx in matched_dets:
                track_id = matched_dets[det_idx]
                if det.bbox is not None:
                    self._tracks[track_id].bbox = det.bbox
                self._tracks[track_id].vehicle_class = det.vehicle_class
                self._tracks[track_id].missed_frames = 0
            else:
                track_id = self._next_track_id
                self._next_track_id += 1
                if det.bbox is not None:
                    self._tracks[track_id] = _TrackState(
                        track_id=track_id,
                        bbox=det.bbox,
                        vehicle_class=det.vehicle_class,
                    )

            self.seen_track_ids.add(track_id)
            self.seen_tracks_by_class.setdefault(det.vehicle_class, set()).add(track_id)

            tracked_detections.append(det.model_copy(update={"track_id": track_id}))

        return tracked_detections

    def _age_unmatched_tracks(self, matched_ids: set[int]) -> None:
        expired: list[int] = []
        for track_id, track in self._tracks.items():
            if track_id not in matched_ids:
                track.missed_frames += 1
                if track.missed_frames > self.max_missed_frames:
                    expired.append(track_id)
        for track_id in expired:
            del self._tracks[track_id]

    @property
    def total_unique_vehicles(self) -> int:
        """Total unique tracked vehicles observed across all processed frames."""
        return len(self.seen_track_ids)

    def unique_counts_by_class(self) -> dict[VehicleClass, int]:
        """Cumulative unique vehicle counts grouped by ``VehicleClass``."""
        return {cls: len(ids) for cls, ids in self.seen_tracks_by_class.items()}
