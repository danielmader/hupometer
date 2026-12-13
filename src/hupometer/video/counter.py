"""Zählen, Geschwindigkeit schätzen, klassifizieren."""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable
from typing import Optional

import numpy as np

from ..config import VideoConfig
from ..events import VehicleEvent
from .detector import Detection
from .geometry import CountingLine, GroundPlane, side_of_line, to_pixels
from .night import CrossingMerger
from .tracker import CentroidTracker, Observation, Track

log = logging.getLogger(__name__)

#: Mindestanzahl vollständig sichtbarer Beobachtungen für eine Tempo-Schätzung
MIN_SPEED_POINTS = 3


class VehicleCounter:
    """Verknüpft Tracker, Zähllinie, Homographie und Klassifikation.

    Arbeitet in Pixeln der Verarbeitungsauflösung (``width`` × ``height``).
    """

    def __init__(self, cfg: VideoConfig, width: int, height: int, wall_clock: Callable[[float], float]):
        self.cfg = cfg
        self.width = width
        self.height = height
        self.wall_clock = wall_clock
        self.tracker = CentroidTracker(cfg.tracker)
        a, b = to_pixels(cfg.counting.line, width, height)
        self.line = CountingLine(a, b)
        self.ground: Optional[GroundPlane] = None
        if cfg.speed.enabled:
            self.ground = GroundPlane(
                to_pixels(cfg.speed.image_points, width, height),
                np.asarray(cfg.speed.world_points, dtype=np.float64),
                cfg.speed.road_axis,
            )
        self.totals = {name: 0 for name in cfg.counting.direction_names}
        self.merger = CrossingMerger(cfg.night)
        self._night_mode = False

    @property
    def night_mode(self) -> bool:
        """Nachts: Spuren sind Lichtgruppen, die Größe ist nicht messbar
        (feste Klasse), und ein Fahrzeug kann mehrere Spuren haben."""
        return self._night_mode

    @night_mode.setter
    def night_mode(self, on: bool) -> None:
        self._night_mode = on
        self.tracker.match_overlap = on

    def set_night_mode(self, on: bool) -> list[VehicleEvent]:
        """Wechselt den Modus. Laufende Spuren werden vorher abgeschlossen,
        damit keine Spur beide Erkennungsarten mischt."""
        if on == self._night_mode:
            return []
        events = self.finish()
        self.night_mode = on
        return events

    # ------------------------------------------------------------------ Ablauf

    def process(self, detections: list[Detection], complete: list[bool], t: float) -> list[VehicleEvent]:
        updated, finished = self.tracker.update(detections, t, complete)
        for tr in updated:
            self._check_crossing(tr)
        return self._finalize(finished)

    def finish(self) -> list[VehicleEvent]:
        return self._finalize(self.tracker.flush())

    def _check_crossing(self, tr: Track) -> None:
        if len(tr.observations) < 2:
            return
        prev = tr.observations[-2].det.centroid
        cur = tr.observations[-1].det.centroid
        direction = self.line.crossing_direction(prev, cur)
        if direction is None:
            return
        tr.crossings.append((direction, tr.observations[-1].t))
        if tr.crossed_direction is None:
            tr.crossed_direction = direction
            tr.crossed_t = tr.observations[-1].t

    def _travel_direction(self, tr: Track) -> Optional[int]:
        """Richtung, in die die Spur überwiegend fährt (Median der Schritte
        quer zur Zähllinie); None, wenn sie im Mittel steht."""
        sides = [side_of_line(o.det.centroid, self.line.a, self.line.b) for o in tr.observations]
        steps = [b - a for a, b in zip(sides, sides[1:], strict=False)]
        if not steps:
            return None
        median = float(np.median(steps))
        return 0 if median < 0 else 1 if median > 0 else None

    def _choose_crossing(self, tr: Track) -> None:
        """Zählt die erste Überquerung in Fahrtrichtung. Springt der
        Mittelpunkt einer Spur zurück über die Linie (nachts, wenn sie
        zwischen einem Licht und der ganzen Lichtgruppe wechselt), zählt
        dieser Sprung nicht als Fahrzeug in Gegenrichtung."""
        travel = self._travel_direction(tr)
        if travel is None or not tr.crossings:
            return
        chosen = next(((d, t) for d, t in tr.crossings if d == travel), None)
        if chosen is None:
            log.debug("Spur %d: überquert nur gegen ihre Fahrtrichtung", tr.id)
            tr.crossed_direction = tr.crossed_t = None
        else:
            tr.crossed_direction, tr.crossed_t = chosen

    def _finalize(self, tracks: list[Track]) -> list[VehicleEvent]:
        events: list[VehicleEvent] = []
        for tr in tracks:
            self._choose_crossing(tr)
            if tr.crossed_direction is None or tr.crossed_t is None:
                continue
            if len(tr.observations) < self.cfg.tracker.min_track_frames:
                log.debug("Spur %d verworfen: nur %d Beobachtungen", tr.id, len(tr.observations))
                continue
            if self.night_mode and self._same_vehicle_counted(tr):
                log.debug("Spur %d: Licht eines schon gezählten Fahrzeugs", tr.id)
                continue
            speed = self.estimate_speed(tr.observations)
            size = self.estimate_size(tr.observations)
            vclass = self.track_class(tr, size)
            direction = self.cfg.counting.direction_names[tr.crossed_direction]
            self.totals[direction] += 1
            events.append(
                VehicleEvent(
                    wall_time=self.wall_clock(tr.crossed_t),
                    direction=direction,
                    vehicle_class=vclass,
                    speed_kmh=speed,
                    size=size,
                    observations=len(tr.observations),
                )
            )
            log.debug(
                "Fahrzeug: Spur %d, %s, %s, %s km/h, Größe %.2f",
                tr.id,
                direction,
                vclass,
                f"{speed:.0f}" if speed is not None else "–",
                size,
            )
        return events

    def _same_vehicle_counted(self, tr: Track) -> bool:
        t_cross, direction = tr.crossed_t, tr.crossed_direction
        assert t_cross is not None and direction is not None
        obs = tr.observations
        at_line = min(obs, key=lambda o: abs(o.t - t_cross))
        dt = obs[-1].t - obs[0].t
        vx = (obs[-1].det.centroid[0] - obs[0].det.centroid[0]) / dt if dt > 0 else 0.0
        return self.merger.is_duplicate(t_cross, direction, float(at_line.det.centroid[1]), float(vx))

    # -------------------------------------------------------------- Messungen

    @staticmethod
    def _usable(obs: list[Observation]) -> list[Observation]:
        complete = [o for o in obs if o.complete]
        return complete if complete else obs

    def estimate_speed(self, obs: list[Observation]) -> Optional[float]:
        """Geschwindigkeit (km/h) als Steigung einer Ausgleichsgeraden
        Position-über-Zeit entlang der Fahrbahn; None wenn nicht möglich."""
        if self.ground is None:
            return None
        pts = [o for o in obs if o.complete]
        if len(pts) < MIN_SPEED_POINTS:
            return None
        t = np.array([o.t for o in pts])
        if np.ptp(t) <= 0:
            return None
        s = self.ground.along_axis(np.array([o.det.ground_point for o in pts]))
        if np.ptp(s) < self.cfg.speed.min_track_length_m:
            return None
        slope = np.polyfit(t - t[0], s, 1)[0]
        kmh = abs(float(slope)) * 3.6
        sp = self.cfg.speed
        if not (sp.min_plausible_kmh <= kmh <= sp.max_plausible_kmh):
            log.debug("Unplausible Geschwindigkeit %.1f km/h verworfen", kmh)
            return None
        return kmh

    def estimate_size(self, obs: list[Observation]) -> float:
        use = self._usable(obs)
        if self.cfg.classify.mode == "length_m" and self.ground is not None:
            left = np.array([o.det.bottom_left for o in use])
            right = np.array([o.det.bottom_right for o in use])
            return float(np.median(self.ground.extent_along_axis(left, right)))
        return float(np.median([o.det.area for o in use]))

    def classify(self, size: float) -> str:
        if self.night_mode:
            return self.cfg.night.vehicle_class
        for cls in self.cfg.classify.classes:
            if cls.max is None or size <= cls.max:
                return cls.name
        return self.cfg.classify.classes[-1].name

    def track_class(self, tr: Track, size: float) -> str:
        """Klasse der Spur: bei Tag die häufigste Klasse, die das
        Erkennungsmodell den Rahmen gegeben hat, sonst nach der Größe."""
        labels = [o.det.label for o in tr.observations if o.det.label]
        if labels and not self.night_mode:
            return Counter(labels).most_common(1)[0][0]
        return self.classify(size)

    def live_speed(self, tr: Track, window: int = 8) -> Optional[float]:
        """Laufende Schätzung für die Vorschau (ohne Mindestlängen-Prüfung)."""
        if self.ground is None:
            return None
        pts = [o for o in tr.observations[-window:] if o.complete]
        if len(pts) < MIN_SPEED_POINTS:
            return None
        t = np.array([o.t for o in pts])
        if np.ptp(t) <= 0:
            return None
        s = self.ground.along_axis(np.array([o.det.ground_point for o in pts]))
        return abs(float(np.polyfit(t - t[0], s, 1)[0])) * 3.6
