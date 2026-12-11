"""Einfacher Mehrobjekt-Tracker (Schwerpunkt + konstante Geschwindigkeit).

Bewusst ohne externe Abhängigkeiten und rechensparend für den Pi 2:
Zuordnung greedy nach Abstand zur vorhergesagten Position.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from ..config import TrackerConfig
from .detector import Detection


@dataclass
class Observation:
    t: float
    det: Detection
    complete: bool  # Objekt vollständig sichtbar (nicht am Rand abgeschnitten)


@dataclass
class Track:
    id: int
    observations: list[Observation] = field(default_factory=list)
    missed: int = 0
    # Zählinformation: erste Überquerung (für die Live-Anzeige) und alle
    # Überquerungen; welche zählt, entscheidet der Zähler am Ende der Spur.
    crossed_direction: Optional[int] = None
    crossed_t: Optional[float] = None
    crossings: list[tuple[int, float]] = field(default_factory=list)

    @property
    def last(self) -> Observation:
        return self.observations[-1]

    @property
    def centroid(self) -> np.ndarray:
        return self.last.det.centroid

    def predicted_centroid(self) -> np.ndarray:
        """Position im nächsten Bild bei konstanter Geschwindigkeit."""
        if len(self.observations) < 2:
            return self.centroid
        prev = self.observations[-2].det.centroid
        step = self.centroid - prev
        return self.centroid + step * (1 + self.missed)

    def overlaps_prediction(self, det: Detection) -> bool:
        """Überlappt ``det`` den letzten Rahmen, verschoben an die vorhergesagte Position?"""
        last = self.last.det
        dx, dy = self.predicted_centroid() - self.centroid
        x, y = last.x + dx, last.y + dy
        return x < det.x + det.w and det.x < x + last.w and y < det.y + det.h and det.y < y + last.h


class CentroidTracker:
    def __init__(self, cfg: TrackerConfig):
        self.cfg = cfg
        self.tracks: dict[int, Track] = {}
        self._ids = itertools.count(1)
        #: Auch zuordnen, wenn sich die Rahmen überlappen. Nachts wächst eine
        #: Lichtgruppe sprunghaft, wenn ein weiteres Licht ins Bild kommt; ihr
        #: Schwerpunkt springt dann weiter als das enge Tor erlaubt.
        self.match_overlap = False

    def update(self, detections: list[Detection], t: float, complete: list[bool]) -> tuple[list[Track], list[Track]]:
        """Ordnet Detektionen zu.

        Rückgabe: (aktualisierte Spuren mit neuer Beobachtung, beendete Spuren)
        """
        track_list = list(self.tracks.values())
        pairs: list[tuple[float, int, int]] = []
        if track_list and detections:
            preds = np.array([tr.predicted_centroid() for tr in track_list])
            cents = np.array([d.centroid for d in detections])
            dist = np.linalg.norm(preds[:, None, :] - cents[None, :, :], axis=2)
            # Spuren mit bekannter Geschwindigkeit: enges Tor um die Vorhersage,
            # neue Spuren (nur 1 Beobachtung): weites Tor.
            gates = np.array(
                [
                    self.cfg.max_prediction_error_px * (1 + tr.missed)
                    if len(tr.observations) >= 2
                    else self.cfg.max_distance_px
                    for tr in track_list
                ]
            )
            ok = dist <= gates[:, None]
            if self.match_overlap:
                for ti, tr in enumerate(track_list):
                    if len(tr.observations) >= 2:
                        ok[ti] |= [tr.overlaps_prediction(d) for d in detections]
            for ti, di in zip(*np.nonzero(ok)):
                pairs.append((float(dist[ti, di]), int(ti), int(di)))
            pairs.sort()

        used_t: set[int] = set()
        used_d: set[int] = set()
        updated: list[Track] = []
        for _, ti, di in pairs:
            if ti in used_t or di in used_d:
                continue
            used_t.add(ti)
            used_d.add(di)
            tr = track_list[ti]
            tr.observations.append(Observation(t, detections[di], complete[di]))
            tr.missed = 0
            updated.append(tr)

        finished: list[Track] = []
        for ti, tr in enumerate(track_list):
            if ti in used_t:
                continue
            tr.missed += 1
            if tr.missed > self.cfg.max_missed_frames:
                finished.append(self.tracks.pop(tr.id))

        for di, det in enumerate(detections):
            if di in used_d:
                continue
            tr = Track(id=next(self._ids), observations=[Observation(t, det, complete[di])])
            self.tracks[tr.id] = tr

        return updated, finished

    def flush(self) -> list[Track]:
        """Beendet alle offenen Spuren (z. B. beim Herunterfahren)."""
        finished = list(self.tracks.values())
        self.tracks.clear()
        return finished
