"""Nachtmodus: Fahrzeuge an ihren Lichtern erkennen.

Im Dunkeln zerfällt ein Fahrzeug im Hintergrundmodell in viele Flecken, und
der Lichtkegel läuft ihm auf der Straße voraus. Nachts zählen deshalb nur
Punkte, die hell UND bewegt sind (Scheinwerfer, Rücklichter); nahe
beieinanderliegende Lichter werden zu einem Fahrzeug zusammengefasst.
Lichtkegel sind bewegt, aber nicht hell genug. Liegen Scheinwerfer und
Rücklicht eines langen Fahrzeugs weiter auseinander als die Lücke, bekommen
sie je eine Spur; ``CrossingMerger`` zählt solche Paare nur einmal.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import NamedTuple, Optional

import numpy as np

from ..config import NightConfig
from .detector import Detection

Box = tuple[int, int, int, int]  # x, y, Breite, Höhe


class Spot(NamedTuple):
    """Ein Lichtpunkt: Rahmen und Fläche in Pixeln."""

    x: int
    y: int
    w: int
    h: int
    area: int


def group_lights(boxes: Sequence[Box], gap_x: float, gap_y: float) -> list[Detection]:
    """Fasst Lichter zusammen, deren Lücke waagrecht <= gap_x und senkrecht
    <= gap_y ist (transitiv). Jede Gruppe wird eine Detection."""
    parent = list(range(len(boxes)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, (x1, y1, w1, h1) in enumerate(boxes):
        for j in range(i + 1, len(boxes)):
            x2, y2, w2, h2 = boxes[j]
            lx = max(x1, x2) - min(x1 + w1, x2 + w2)
            ly = max(y1, y2) - min(y1 + h1, y2 + h2)
            if lx <= gap_x and ly <= gap_y:
                parent[find(i)] = find(j)

    groups: dict[int, list[Box]] = {}
    for i, box in enumerate(boxes):
        groups.setdefault(find(i), []).append(box)
    detections = []
    for members in groups.values():
        x0 = min(b[0] for b in members)
        y0 = min(b[1] for b in members)
        x1 = max(b[0] + b[2] for b in members)
        y1 = max(b[1] + b[3] for b in members)
        area = float(sum(b[2] * b[3] for b in members))
        detections.append(Detection(x0, y0, x1 - x0, y1 - y0, area))
    return detections


class LightDetector:
    """Helle, bewegte Lichtpunkte → ein Objekt je Fahrzeug."""

    def __init__(self, cfg: NightConfig):
        self.cfg = cfg

    def detect(self, image: np.ndarray, motion_mask: np.ndarray) -> list[Detection]:
        """``image``: BGR in Verarbeitungsauflösung; ``motion_mask``: Vordergrund
        des Hintergrundmodells (bereits auf den Auswertebereich beschränkt)."""
        return self.group(spots(image, motion_mask, self.cfg.light_threshold))

    def group(self, found: Sequence[Spot]) -> list[Detection]:
        """Zu kleine Lichtpunkte verwerfen, die übrigen je Fahrzeug zusammenfassen."""
        c = self.cfg
        boxes = [(s.x, s.y, s.w, s.h) for s in found if s.area >= c.min_light_area_px]
        return group_lights(boxes, c.group_gap_x_px, c.group_gap_y_px)


def spots(image: np.ndarray, motion_mask: np.ndarray, threshold: int) -> list[Spot]:
    """Lichtpunkte: hellster Farbkanal >= ``threshold`` und bewegt."""
    import cv2

    bright = image.max(axis=2) >= threshold
    lights = (bright & (motion_mask > 0)).astype(np.uint8)
    n, _labels, stats, _centroids = cv2.connectedComponentsWithStats(lights)
    return [Spot(*(int(v) for v in stats[i, :5])) for i in range(1, n)]


#: Obergrenze für das Zeitfenster von ``CrossingMerger``; bei fast stehenden
#: Fahrzeugen wäre das Fenster sonst beliebig lang.
MAX_MERGE_S = 3.0


class CrossingMerger:
    """Erkennt Lichter, die zu einem schon gezählten Fahrzeug gehören.

    Zwei Überquerungen der Zähllinie gehören zum selben Fahrzeug, wenn sie
    in dieselbe Richtung gehen, auf gleicher Höhe liegen (<= ``group_gap_y_px``)
    und zeitlich so nah sind, dass das Fahrzeug in der Zwischenzeit höchstens
    ``vehicle_length_px`` weit gefahren ist (``vx``: waagrechte Geschwindigkeit
    der Spur in px/s; maßgeblich ist die langsamere der beiden Spuren).
    """

    def __init__(self, cfg: NightConfig):
        self.cfg = cfg
        self._counted: list[tuple[float, int, float, float]] = []  # t, Richtung, y, Fenster

    def window(self, vx: float) -> float:
        if vx == 0:
            return MAX_MERGE_S
        return min(MAX_MERGE_S, self.cfg.vehicle_length_px / abs(vx))

    def is_duplicate(self, t: float, direction: int, y: float, vx: float) -> bool:
        """Prüft eine Überquerung; ist sie neu, wird sie für spätere Prüfungen gemerkt."""
        win = self.window(vx)
        # Spuren enden nicht in der Reihenfolge ihrer Überquerung; eine
        # Minute Vorrat deckt auch langsame Spuren ab.
        newest = max([t] + [c[0] for c in self._counted])
        self._counted = [c for c in self._counted if c[0] >= newest - 60.0]
        for t0, d0, y0, w0 in self._counted:
            if d0 == direction and abs(y - y0) <= self.cfg.group_gap_y_px and abs(t - t0) <= max(win, w0):
                return True
        self._counted.append((t, direction, y, win))
        return False


class NightSwitch:
    """Entscheidet Tag/Nacht aus der gleitend gemittelten Bildhelligkeit,
    mit Abstand zwischen Ein- und Ausschaltschwelle."""

    def __init__(self, cfg: NightConfig):
        self.cfg = cfg
        self.brightness: Optional[float] = None
        self._t: Optional[float] = None
        self.night = cfg.mode == "on"

    def update(self, brightness: float, t: float) -> bool:
        c = self.cfg
        if c.mode != "auto":
            return self.night
        if self.brightness is None or self._t is None:
            self.brightness = brightness
            self.night = brightness < c.enter_below
        else:
            dt = max(0.0, t - self._t)
            self.brightness += (1.0 - math.exp(-dt / c.brightness_window_s)) * (brightness - self.brightness)
            if self.night and self.brightness > c.leave_above:
                self.night = False
            elif not self.night and self.brightness < c.enter_below:
                self.night = True
        self._t = t
        return self.night
