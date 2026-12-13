"""Tempo-Maßstab und Klassengrenzen aus den Eingaben.

Tempo: Fahrzeuge, die der Mensch als Auto markiert hat, sind im Mittel etwa
gleich lang. Aus ihrer Länge im Bild ergibt sich der Maßstab. Das ist eine
Annahme über die Autos am Standort, kein Messwert; vermessene Punkte auf der
Straße bleiben genauer.

Klassen: Die Grenzen liegen dort, wo sich die gemessenen Größen der als
Fahrrad oder Motorrad, Auto bzw. Lkw/Bus/Anhänger markierten Fahrzeuge am
besten trennen lassen. Nur bei Tag; nachts misst hupometer die Größe nicht.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Optional

import numpy as np

from ..config import Config
from ..video.counter import VehicleCounter
from ..video.geometry import GroundPlane, full_points, in_view, to_pixels
from .labels import CLASS_OF_KIND, KIND_NAMES, Matching, Pair
from .tune import with_changes

#: Angenommene mittlere Länge eines Autos (m). Nachts liegen Scheinwerfer und
#: Rücklicht etwas innerhalb der Fahrzeugenden.
CAR_LENGTH_M = 4.5
CAR_LIGHTS_M = 4.2
#: Mindestzahl markierter Autos für einen Maßstab
MIN_CARS = 5
#: Abweichung, ab der eine vorhandene Kalibrierung korrigiert wird
TOLERANCE = 0.1
#: Mindestzahl Fahrzeuge je Typ für eine Klassengrenze
MIN_PER_CLASS = 3
#: kürzeste halbe Kante des groben Trapezes (Pixel)
MIN_EDGE_PX = 10


@dataclass
class Suggestion:
    changes: dict[str, Any] = field(default_factory=dict)
    note: str = ""


@dataclass(frozen=True)
class _CarSample:
    x: float  # Aufstandspunkt an der Zähllinie (px): dort misst ``length``
    y: float
    length: float  # m mit Kalibrierung, sonst px
    reference: float  # angenommene Länge (m)
    slope: float  # Neigung der Fahrbahn im Bild (dy/dx)


def _sample(pair: Pair, ground: Optional[GroundPlane], pad: float) -> Optional[_CarSample]:
    """``pad``: Pixel, um die die Bewegungsmaske jede Seite vergrößert (bei Tag)."""
    tr = pair.count.track
    if tr is None:
        return None
    obs = [o for o in tr.observations if o.complete] or tr.observations
    inset = np.array([0.0 if pair.count.night else pad, 0.0])
    left = np.array([o.det.bottom_left for o in obs]) + inset
    right = np.array([o.det.bottom_right for o in obs]) - inset
    if ground is not None:
        lengths = ground.extent_along_axis(left, right)
    else:
        lengths = right[:, 0] - left[:, 0]
    # Nachts sind vorn und hinten nur zeitweise gleichzeitig sichtbar: die
    # größte Ausdehnung zählt, nicht die typische.
    length = float(np.percentile(lengths, 90) if pair.count.night else np.median(lengths))
    # Höhe im Bild von der Unterkante wie die Länge, nicht von der Mitte des
    # Rahmens: sonst läge der Maßstab auf Höhe der Karosserie
    at_line = min(tr.observations, key=lambda o: abs(o.t - pair.count.t))
    x, y = at_line.det.ground_point
    feet = np.array([o.det.ground_point for o in tr.observations])
    slope = float(np.polyfit(feet[:, 0], feet[:, 1], 1)[0]) if np.ptp(feet[:, 0]) > 5 else 0.0
    reference = CAR_LIGHTS_M if pair.count.night else CAR_LENGTH_M
    return _CarSample(float(x), float(y), length, reference, slope)


def _cars(config: Config, matching: Matching, ground: Optional[GroundPlane]) -> list[_CarSample]:
    d = config.video.detector
    pad = d.dilate_iterations * (d.morph_kernel // 2)
    samples = [_sample(p, ground, pad) for p in matching.pairs if p.label.kind == "auto"]
    cars = [s for s in samples if s is not None and s.length > 0]
    # Nachts fehlt oft ein Licht (schwache Rücklichter), das Auto wirkt dann
    # viel zu kurz. Solche Spuren fallen weg.
    night = [c.length for c in cars if c.reference == CAR_LIGHTS_M]
    if night:
        longest = max(night)
        cars = [c for c in cars if c.reference != CAR_LIGHTS_M or c.length >= longest / 2]
    return cars


def _ground(config: Config, size: tuple[int, int]) -> Optional[GroundPlane]:
    sp = in_view(config.video).speed
    if not sp.enabled:
        return None
    w, h = size
    return GroundPlane(to_pixels(sp.image_points, w, h), np.asarray(sp.world_points, dtype=np.float64), sp.road_axis)


def suggest_speed(config: Config, matching: Matching, size: Optional[tuple[int, int]]) -> Optional[Suggestion]:
    """Korrektur einer vorhandenen Kalibrierung oder eine grobe neue; None,
    wenn zu wenige Autos markiert wurden."""
    if size is None:
        return None
    ground = _ground(config, size)
    cars = _cars(config, matching, ground)
    if len(cars) < MIN_CARS:
        return None
    if ground is not None:
        return _correct(config, cars)
    return _rough(config, cars, size)


def _correct(config: Config, cars: Sequence[_CarSample]) -> Suggestion:
    measured = statistics.median(c.length for c in cars)
    factor = statistics.median(c.reference / c.length for c in cars)
    note = f"Markierte Autos messen im Mittel {measured:.1f} m."
    if abs(factor - 1) <= TOLERANCE:
        return Suggestion({}, note + " Die Tempo-Kalibrierung passt.")
    world = [[round(x * factor, 2), round(y * factor, 2)] for x, y in config.video.speed.world_points]
    return Suggestion(
        {"video.speed.world_points": world},
        note + f" Erwartet etwa {CAR_LENGTH_M:.1f} m (nachts {CAR_LIGHTS_M:.1f} m): Abstände und Tempo werden "
        f"mit {factor:.2f} multipliziert.",
    )


def _rough(config: Config, cars: Sequence[_CarSample], size: tuple[int, int]) -> Suggestion:
    """Trapez auf der Fahrbahn, dessen Seiten so lang sind, wie Autos an
    dieser Stelle im Bild lang sind (Maßstab je Bildhöhe linear)."""
    w, h = size
    ys = np.array([c.y for c in cars])
    px_per_m = np.array([c.length / c.reference for c in cars])
    y_lo, y_hi = float(np.percentile(ys, 10)), float(np.percentile(ys, 90))
    if y_hi - y_lo < 10:
        y_lo, y_hi = max(y_lo - 5, 0.0), min(y_hi + 5, float(h))
    median = float(np.median(px_per_m))
    b, a = np.polyfit(ys, px_per_m, 1) if len(cars) >= 6 and np.ptp(ys) >= 8 else (0.0, median)

    def scale(y: float) -> float:
        return float(a + b * y)

    # Perspektive nur übernehmen, wenn sie plausibel ist; sonst ein Maßstab für alle
    if not (scale(y_lo) > 0 and scale(y_hi) > 0 and 0.5 <= scale(y_lo) / scale(y_hi) <= 2.0):
        a, b = median, 0.0

    slope = float(np.median([c.slope for c in cars]))
    line = to_pixels(in_view(config.video).counting.line, w, h)
    xc = float(np.mean(line[:, 0]))
    room = 0.8 * min(xc, w - xc)

    def half_room(y: float) -> float:
        """Halbe Breite einer Kante bei Höhe ``y``, die samt Neigung im Bild bleibt."""
        vertical = min(y, h - y) / abs(slope) if slope else room
        return min(room, vertical)

    # Beide Kanten sollen ganz im Bild liegen; ihre Länge in Metern ist gleich
    length_m = 2 * min(half_room(y_hi) / scale(y_hi), half_room(y_lo) / scale(y_lo))
    half_near, half_far = length_m * scale(y_hi) / 2, length_m * scale(y_lo) / 2
    if min(half_near, half_far) < MIN_EDGE_PX:
        return Suggestion(
            {},
            "Grobe Tempo-Kalibrierung nicht möglich: Die Autos fahren zu nah am Bildrand oder zu schräg. "
            "Punkte auf der Straße vermessen.",
        )

    def point(x: float, y_mid: float) -> list[float]:
        return [x / w, (y_mid + slope * (x - xc)) / h]

    # die Konfiguration bezieht sich auf das ganze Kamerabild
    corners = [
        point(xc - half_near, y_hi),
        point(xc + half_near, y_hi),
        point(xc + half_far, y_lo),
        point(xc - half_far, y_lo),
    ]
    image = [[round(x, 3), round(y, 3)] for x, y in full_points(corners, config.video.crop)]
    width_m = 3.0  # quer zur Fahrbahn; beeinflusst das Tempo entlang der Fahrbahn nicht
    world = [[0.0, 0.0], [round(length_m, 2), 0.0], [round(length_m, 2), width_m], [0.0, width_m]]
    return Suggestion(
        {
            "video.speed.enabled": True,
            "video.speed.image_points": image,
            "video.speed.world_points": world,
            "video.speed.road_axis": [1.0, 0.0],
        },
        f"Grobe Tempo-Kalibrierung aus {len(cars)} markierten Autos (Annahme: {CAR_LENGTH_M:.1f} m lang, "
        f"nachts {CAR_LIGHTS_M:.1f} m von Scheinwerfer bis Rücklicht). Für genaue Werte Punkte auf der "
        "Straße vermessen.",
    )


def _best_cut(lower: Sequence[float], upper: Sequence[float]) -> float:
    """Grenze mit den wenigsten Fehlzuordnungen; bei Gleichstand die nächste
    an der Mitte zwischen den Medianen."""
    values = sorted(set(lower) | set(upper))
    cuts = [(a + b) / 2 for a, b in zip(values, values[1:], strict=False)] or values
    middle = (statistics.median(lower) + statistics.median(upper)) / 2

    def cost(c: float) -> tuple[int, float]:
        errors = sum(v > c for v in lower) + sum(v <= c for v in upper)
        return errors, abs(c - middle)

    return min(cuts, key=cost)


def _class_cuts(sizes: dict[str, list[float]], digits: int = 1) -> Optional[list[float]]:
    """Grenzen zweirad|pkw und pkw|lkw_bus, auf ``digits`` Stellen gerundet;
    None bei zu wenigen Fahrzeugen oder wenn die Grenzen nicht aufsteigen
    (Typen nicht nach Größe getrennt)."""
    cuts: list[float] = []
    for lower, upper in (("zweirad", "pkw"), ("pkw", "lkw_bus")):
        if len(sizes[lower]) < MIN_PER_CLASS or len(sizes[upper]) < MIN_PER_CLASS:
            return None
        cuts.append(round(_best_cut(sizes[lower], sizes[upper]), digits))
    return cuts if cuts[0] < cuts[1] else None


def labelled_sizes(config: Config, matching: Matching, size: tuple[int, int]) -> tuple[str, list[tuple[str, float]]]:
    """Größe jedes eingegebenen Fahrzeugs, das hupometer bei Tag gezählt hat,
    mit dem eingegebenen Typ: nach Länge (m), wenn das Tempo kalibriert ist,
    sonst nach Fläche (px)."""
    mode = "length_m" if config.video.speed.enabled else "area_px"
    measure = VehicleCounter(
        in_view(with_changes(config, {"video.classify.mode": mode}).video), *size, wall_clock=float
    )
    points = [
        (p.label.kind, measure.estimate_size(p.count.track.observations))
        for p in matching.pairs
        if not p.count.night and p.count.track is not None
    ]
    return mode, points


def suggest_classes(config: Config, matching: Matching, size: Optional[tuple[int, int]]) -> Optional[Suggestion]:
    """Klassen zweirad / pkw / lkw_bus mit Grenzen aus den Eingaben bei Tag."""
    if size is None:
        return None
    mode, points = labelled_sizes(config, matching, size)
    sizes: dict[str, list[float]] = {"zweirad": [], "pkw": [], "lkw_bus": []}
    for kind, value in points:
        sizes[CLASS_OF_KIND[kind]].append(value)
    digits = 1 if mode == "length_m" else 0
    cuts = _class_cuts(sizes, digits)
    if cuts is None:
        return None
    classes = [
        {"name": "zweirad", "max": cuts[0]},
        {"name": "pkw", "max": cuts[1]},
        {"name": "lkw_bus"},
    ]
    unit = "m" if mode == "length_m" else "px"
    return Suggestion(
        {"video.classify.mode": mode, "video.classify.classes": classes},
        f"Klassengrenzen aus {sum(map(len, sizes.values()))} Fahrzeugen bei Tag: "
        f"zweirad bis {cuts[0]:.{digits}f} {unit}, pkw bis {cuts[1]:.{digits}f} {unit}.",
    )


def class_editor(
    config: Config, matching: Matching, size: Optional[tuple[int, int]], suggestion: Optional[Suggestion]
) -> Optional[dict[str, Any]]:
    """Daten für die Klassengrenzen im Browser: Größe und Typ jedes
    eingegebenen Fahrzeugs bei Tag, dazu die vorgeschlagenen Grenzen oder
    die bisherigen, wenn sie zur selben Größe passen."""
    if size is None:
        return None
    mode, points = labelled_sizes(config, matching, size)
    if not points:
        return None
    limits: Optional[list[float]] = None
    if suggestion is not None:
        limits = [c["max"] for c in suggestion.changes["video.classify.classes"][:2]]
    else:
        c = config.video.classify
        if c.mode == mode and [k.name for k in c.classes] == ["zweirad", "pkw", "lkw_bus"]:
            limits = [m for m in (c.classes[0].max, c.classes[1].max) if m is not None] or None
    return {
        "mode": mode,
        "unit": "m" if mode == "length_m" else "px",
        "digits": 1 if mode == "length_m" else 0,
        "points": [[kind, round(value, 3)] for kind, value in points],
        "limits": limits,
        "names": KIND_NAMES,
        "class_of": CLASS_OF_KIND,
    }
