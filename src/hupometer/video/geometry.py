"""Geometrie: Koordinatenumrechnung, Linienkreuzung, Homographie.

Reines numpy (OpenCV nur für die Homographie-Berechnung), damit die Logik
ohne Kamera testbar ist.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Optional

import numpy as np

if TYPE_CHECKING:
    from ..config import CropConfig, VideoConfig


def view_points(points: Sequence[Sequence[float]], crop: CropConfig) -> list[list[float]]:
    """Normierte Punkte des ganzen Kamerabilds → normierte Punkte des
    zugeschnittenen Bildes (können außerhalb von 0…1 liegen)."""
    w, h = 1.0 - crop.left - crop.right, 1.0 - crop.top - crop.bottom
    return [[(x - crop.left) / w, (y - crop.top) / h] for x, y in points]


def full_points(points: Sequence[Sequence[float]], crop: CropConfig) -> list[list[float]]:
    """Umkehrung von ``view_points``."""
    w, h = 1.0 - crop.left - crop.right, 1.0 - crop.top - crop.bottom
    return [[crop.left + x * w, crop.top + y * h] for x, y in points]


def in_view(cfg: VideoConfig) -> VideoConfig:
    """Konfiguration für das zugeschnittene Bild: Koordinaten umgerechnet,
    Zuschnitt auf null. Zweimal angewendet ändert sie nichts mehr."""
    c = cfg.crop
    if not (c.top or c.bottom or c.left or c.right):
        return cfg
    return replace(
        cfg,
        crop=replace(c, top=0.0, bottom=0.0, left=0.0, right=0.0),
        roi=replace(cfg.roi, polygon=view_points(cfg.roi.polygon, c)),
        counting=replace(cfg.counting, line=view_points(cfg.counting.line, c)),
        speed=replace(cfg.speed, image_points=view_points(cfg.speed.image_points, c)),
    )


def to_pixels(points: Sequence[Sequence[float]], width: int, height: int) -> np.ndarray:
    """Normierte Punkte (0…1) → Pixelkoordinaten (float, Nx2)."""
    arr = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    return arr * np.array([width, height], dtype=np.float64)


def side_of_line(p: np.ndarray, a: np.ndarray, b: np.ndarray) -> float:
    """Vorzeichen gibt die Seite von ``p`` relativ zur Geraden a→b an
    (2D-Kreuzprodukt). In Bildkoordinaten (y nach unten) ist der Wert für
    Punkte links der senkrechten Linie oben→unten positiv."""
    d = b - a
    return float(d[0] * (p[1] - a[1]) - d[1] * (p[0] - a[0]))


def segments_intersect(p1: np.ndarray, p2: np.ndarray, a: np.ndarray, b: np.ndarray) -> bool:
    """Schneidet die Bewegung p1→p2 die Strecke a→b?"""
    s1 = side_of_line(p1, a, b)
    s2 = side_of_line(p2, a, b)
    if s1 == 0 and s2 == 0:
        return False  # kollinear: als nicht gekreuzt werten
    if s1 * s2 > 0:
        return False  # beide Punkte auf derselben Seite
    t1 = side_of_line(a, p1, p2)
    t2 = side_of_line(b, p1, p2)
    return t1 * t2 <= 0


@dataclass(frozen=True)
class CountingLine:
    a: np.ndarray
    b: np.ndarray

    def crossing_direction(self, p_prev: np.ndarray, p_cur: np.ndarray) -> Optional[int]:
        """0 oder 1 bei Kreuzung, sonst None.

        0: Wechsel von der positiven auf die negative/null Seite
           (Standardlinie: im Bild von links nach rechts),
        1: umgekehrt.
        """
        if not segments_intersect(p_prev, p_cur, self.a, self.b):
            return None
        s_prev = side_of_line(p_prev, self.a, self.b)
        s_cur = side_of_line(p_cur, self.a, self.b)
        if s_prev > 0 >= s_cur:
            return 0
        if s_prev <= 0 < s_cur:
            return 1
        return None


class GroundPlane:
    """Abbildung Bildpixel ↔ Straßenebene (Meter) per Homographie."""

    def __init__(self, image_px: np.ndarray, world_m: np.ndarray, road_axis: Sequence[float]):
        import cv2

        src = np.asarray(image_px, dtype=np.float32).reshape(4, 2)
        dst = np.asarray(world_m, dtype=np.float32).reshape(4, 2)
        H = cv2.getPerspectiveTransform(src, dst)
        if not np.all(np.isfinite(H)) or abs(np.linalg.det(H)) < 1e-12:
            raise ValueError("Homographie ist entartet – liegen drei Referenzpunkte auf einer Linie?")
        self.H = H.astype(np.float64)
        self.H_inv = np.linalg.inv(self.H)
        axis = np.asarray(road_axis, dtype=np.float64)
        self.axis = axis / np.linalg.norm(axis)

    @staticmethod
    def _apply(H: np.ndarray, pts: np.ndarray) -> np.ndarray:
        pts = np.asarray(pts, dtype=np.float64).reshape(-1, 2)
        homo = np.hstack([pts, np.ones((len(pts), 1))]) @ H.T
        w = homo[:, 2:3]
        w = np.where(np.abs(w) < 1e-12, 1e-12, w)
        return homo[:, :2] / w

    def to_world(self, pts_px: np.ndarray) -> np.ndarray:
        return self._apply(self.H, pts_px)

    def to_image(self, pts_m: np.ndarray) -> np.ndarray:
        return self._apply(self.H_inv, pts_m)

    def along_axis(self, pts_px: np.ndarray) -> np.ndarray:
        """Position entlang der Fahrbahn (Meter) für Bildpunkte."""
        return self.to_world(pts_px) @ self.axis

    def extent_along_axis(self, left_px: np.ndarray, right_px: np.ndarray) -> np.ndarray:
        """Länge zwischen zwei Bodenpunkten, projiziert auf die Fahrbahnachse."""
        return np.abs(self.along_axis(right_px) - self.along_axis(left_px))
