"""Eingaben des Menschen und ihre Zuordnung zu den Zählungen."""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Optional

from ..video.tracker import Track

#: Fahrzeugtypen der Eingabe
KINDS = ("auto", "rad", "lkw_bus", "motorrad")
KIND_NAMES = {"auto": "Auto", "rad": "Rad", "lkw_bus": "Lkw/Bus", "motorrad": "Motorrad"}

#: Linke Hand Richtung 0, rechte Hand Richtung 1, gespiegelt: Auto liegt
#: jeweils außen (1 bzw. 0).
KEYS: dict[str, tuple[int, str]] = {
    "1": (0, "auto"),
    "2": (0, "rad"),
    "3": (0, "lkw_bus"),
    "4": (0, "motorrad"),
    "0": (1, "auto"),
    "9": (1, "rad"),
    "8": (1, "lkw_bus"),
    "7": (1, "motorrad"),
}


@dataclass(frozen=True)
class Label:
    """Eingabe: Zeitpunkt (Sekunden auf der Zeitachse der Bilder), Richtung, Typ."""

    t: float
    direction: int
    kind: str


@dataclass(frozen=True)
class Count:
    """Zählung von hupometer: Zeitpunkt der Überquerung und Richtung."""

    t: float
    direction: int
    size: float = 0.0
    speed_kmh: Optional[float] = None
    night: bool = False
    #: Spur der Zählung (nur beim Nachspielen gesetzt; für Maßstab und Klassen)
    track: Optional[Track] = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class Pair:
    label: Label
    count: Count


@dataclass
class Matching:
    pairs: list[Pair] = field(default_factory=list)
    missed: list[Label] = field(default_factory=list)  # Eingabe ohne Zählung
    extra: list[Count] = field(default_factory=list)  # Zählung ohne Eingabe

    @property
    def score(self) -> float:
        """F1-Wert: 1 = jede Eingabe genau einmal gezählt, nichts zusätzlich."""
        hits = len(self.pairs)
        denom = 2 * hits + len(self.missed) + len(self.extra)
        return 2 * hits / denom if denom else 1.0

    @classmethod
    def merged(cls, parts: Sequence[Matching]) -> Matching:
        """Mehrere Zuordnungen zusammen, z. B. einer Tag- und einer Nachtsitzung."""
        return cls(
            [p for m in parts for p in m.pairs],
            [lb for m in parts for lb in m.missed],
            [c for m in parts for c in m.extra],
        )


def label_for_key(key: str, t: float) -> Optional[Label]:
    if key not in KEYS:
        return None
    direction, kind = KEYS[key]
    return Label(t, direction, kind)


def match(labels: Sequence[Label], counts: Sequence[Count], window: float, lag: float = 0.0) -> Matching:
    """Ordnet jede Eingabe höchstens einer Zählung derselben Richtung zu,
    deren Zeitpunkt nach Abzug der Reaktionszeit ``lag`` höchstens ``window``
    Sekunden entfernt ist; nächste Paare zuerst."""
    candidates = sorted(
        (abs(lb.t - lag - ct.t), i, j)
        for i, lb in enumerate(labels)
        for j, ct in enumerate(counts)
        if lb.direction == ct.direction and abs(lb.t - lag - ct.t) <= window
    )
    used_l: set[int] = set()
    used_c: set[int] = set()
    result = Matching()
    for _, i, j in candidates:
        if i in used_l or j in used_c:
            continue
        used_l.add(i)
        used_c.add(j)
        result.pairs.append(Pair(labels[i], counts[j]))
    result.pairs.sort(key=lambda p: p.label.t)
    result.missed = [lb for i, lb in enumerate(labels) if i not in used_l]
    result.extra = [ct for j, ct in enumerate(counts) if j not in used_c]
    return result


def estimate_lag(labels: Sequence[Label], counts: Sequence[Count], window: float) -> float:
    """Typische Reaktionszeit: Median von Eingabe minus Zählung über die
    zugeordneten Paare (0, wenn nichts zugeordnet werden kann)."""
    pairs = match(labels, counts, window).pairs
    if not pairs:
        return 0.0
    return statistics.median(p.label.t - p.count.t for p in pairs)
