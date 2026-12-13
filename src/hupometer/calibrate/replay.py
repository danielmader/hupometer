"""Rohdaten je Bild mitschreiben und die Zählung daraus nachspielen.

Mitgeschrieben werden nur Zahlen: die Rahmen der bewegten Flächen (mit
``hybrid`` samt dem Typ, den das Modell ihnen gibt) oder, mit dem
Erkennungsmodell, die Rahmen und Klassen der Fahrzeuge (Tag) bzw. der
Lichtpunkte bei mehreren Helligkeitsschwellen (Nacht). Daraus lässt sich
die Zählung mit anderen Einstellungen für Mindestfläche, Lichtschwelle,
Gruppierung, Tracker und Zählfenster wiederholen, ohne die Bilder erneut
auszuwerten.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Optional

import numpy as np

from ..config import VideoConfig
from ..events import VehicleEvent
from ..video.counter import VehicleCounter
from ..video.detector import Detection, MotionDetector, blobs
from ..video.geometry import in_view
from ..video.model import label_by_model
from ..video.night import LightDetector, Spot, spots
from ..video.tracker import Track
from .labels import Count

#: Helligkeitsschwellen, bei denen nachts Lichtpunkte mitgeschrieben werden
LIGHT_LEVELS = (160, 180, 200, 220, 240)
#: Tagsüber mitgeschriebene Flächen: ab diesem Anteil von ``min_area_px``
AREA_FLOOR = 0.5


@dataclass
class FrameData:
    t: float
    night: bool
    blobs: list[Detection] = field(default_factory=list)
    spots: dict[int, list[Spot]] = field(default_factory=dict)


@dataclass
class Dataset:
    """Mitgeschriebene Rohdaten einer Sitzung. ``changes``: Einstellungen,
    mit denen sie entstanden sind, falls sie von der Konfiguration abweichen
    (z. B. ein anderes Hintergrundmodell beim erneuten Auswerten der Bilder).
    ``control``: erneute Auswertung mit unveränderten Einstellungen; zeigt,
    was allein das Wiederholen an den Zählungen ändert. ``area_floor``:
    bewegte Flächen sind erst ab dieser Größe mitgeschrieben (Pixel)."""

    frames: list[FrameData]
    size: Optional[tuple[int, int]]
    changes: dict[str, Any] = field(default_factory=dict)
    control: bool = False
    area_floor: float = 0.0
    #: beim erneuten Auswerten langsamer als die Bildrate der Aufnahme: Live
    #: sähe diese Erkennung weniger Bilder, ihr Ergebnis gilt nicht
    too_slow: bool = False

    @property
    def light_levels(self) -> list[int]:
        for f in self.frames:
            if f.spots:
                return sorted(f.spots)
        return []

    @property
    def has_day(self) -> bool:
        return any(not f.night for f in self.frames)

    @property
    def has_night(self) -> bool:
        return any(f.night for f in self.frames)


class Recorder:
    """``frame_hook`` für die Pipeline: schreibt je Bild die Rohdaten mit."""

    def __init__(self, cfg: VideoConfig, levels: Sequence[int] = LIGHT_LEVELS):
        self.levels = sorted(set(levels) | {cfg.night.light_threshold})
        self.area_floor = cfg.detector.min_area_px * AREA_FLOOR
        self.method = cfg.detector.method
        self.frames: list[FrameData] = []
        self.size: Optional[tuple[int, int]] = None

    def __call__(self, image: np.ndarray, detections: list[Detection], pipe) -> None:  # noqa: ANN001
        self.size = (image.shape[1], image.shape[0])
        assert pipe.counter is not None and pipe.last_t is not None
        frame = FrameData(pipe.last_t, pipe.counter.night_mode)
        mask = pipe.detector.last_mask
        if not frame.night and self.method == "model":
            # die Rahmen, mit denen die Pipeline gezählt hat
            frame.blobs = list(detections)
        elif mask is not None and not pipe.detector.warming_up:
            if frame.night:
                frame.spots = {lv: spots(image, mask, lv) for lv in self.levels}
            elif self.method == "hybrid":
                frame.blobs = label_by_model(blobs(mask, self.area_floor), pipe.model_detections)
            else:
                frame.blobs = blobs(mask, self.area_floor)
        self.frames.append(frame)


class _Counter(VehicleCounter):
    """Zähler, der sich zu jeder Zählung die Spur merkt (für Maßstab und Klassen)."""

    def __init__(self, *args, **kwargs) -> None:  # noqa: ANN002, ANN003
        super().__init__(*args, **kwargs)
        self.counted: list[tuple[VehicleEvent, Track, bool]] = []

    def _finalize(self, tracks: list[Track]) -> list[VehicleEvent]:
        # Spur für Spur, damit jedes Ereignis seiner Spur zugeordnet bleibt;
        # die Basisklasse arbeitet die Spuren ebenfalls der Reihe nach ab.
        events: list[VehicleEvent] = []
        for tr in tracks:
            found = super()._finalize([tr])
            self.counted += [(ev, tr, self.night_mode) for ev in found]
            events += found
        return events


def simulate(frames: Sequence[FrameData], cfg: VideoConfig, size: Optional[tuple[int, int]]) -> list[Count]:
    """Zählt aus mitgeschriebenen Rohdaten, wie es die Pipeline mit ``cfg`` täte.

    Die Lichtschwelle ``cfg.night.light_threshold`` muss eine der
    mitgeschriebenen Schwellen sein."""
    if size is None:
        return []
    cfg = in_view(cfg)
    w, h = size
    counter = _Counter(cfg, w, h, wall_clock=lambda t: t)
    geometry = MotionDetector(cfg.detector, cfg.roi.polygon)
    lights = LightDetector(cfg.night)
    d = cfg.detector
    for f in frames:
        counter.set_night_mode(f.night)
        if f.night:
            dets = lights.group(f.spots.get(cfg.night.light_threshold, []))
        elif d.method == "model":
            dets = list(f.blobs)  # die Rahmen des Modells, ohne Mindestfläche
        else:
            dets = [b for b in f.blobs if b.area >= d.min_area_px and not (d.max_area_px and b.area > d.max_area_px)]
        counter.process(dets, [geometry.fully_visible(x, w, h) for x in dets], f.t)
    counter.finish()
    names = cfg.counting.direction_names
    counts = [
        Count(ev.wall_time, names.index(ev.direction), ev.size, ev.speed_kmh, night, ev.vehicle_class, tr)
        for ev, tr, night in counter.counted
    ]
    return sorted(counts, key=lambda c: c.t)
