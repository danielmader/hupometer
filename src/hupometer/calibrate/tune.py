"""Einstellungen suchen, mit denen die Zählung am besten zu den Eingaben passt.

Verfahren: koordinatenweise Suche. Für eine Einstellung nach der anderen
werden einige Werte um den aktuellen herum durchprobiert; ein Wert wird nur
übernommen, wenn er mehr Eingaben richtig trifft. Zwei Durchgänge, weil sich
Einstellungen gegenseitig beeinflussen. Bei 10–15 Minuten Eingaben sind das
wenige Dutzend Fahrzeuge; kleine Schritte und das Festhalten am bisherigen
Wert bei Gleichstand halten die Gefahr klein, sich an Zufälle anzupassen.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from ..config import Config, ConfigError, deep_merge, load_config
from .labels import Count, Label, Matching, estimate_lag, match
from .replay import Dataset, simulate

#: Suchfenster für die Reaktionszeit und Toleranz danach (Sekunden)
LAG_WINDOW_S = 3.0
MATCH_WINDOW_S = 1.5
ROUNDS = 2
FACTORS = (0.6, 0.8, 1.0, 1.25, 1.6)


@dataclass
class Evaluation:
    matching: Matching
    lag: float
    counts: list[Count]

    @property
    def score(self) -> float:
        return self.matching.score


@dataclass
class TuneResult:
    config: Config
    before: Matching
    after: Matching
    lag: float
    counts: list[Count]
    dataset: Dataset
    #: geänderte Einstellungen: Pfad -> (vorher, nachher)
    changes: dict[str, tuple[Any, Any]] = field(default_factory=dict)


def get(config: Config, path: str) -> Any:
    obj: Any = config
    for part in path.split("."):
        obj = getattr(obj, part)
    return obj


def with_changes(config: Config, changes: dict[str, Any]) -> Config:
    """Kopie von ``config`` mit geänderten Einstellungen (Pfad mit Punkten);
    wirft ConfigError, wenn das Ergebnis ungültig ist."""
    nested: dict[str, Any] = {}
    for path, value in changes.items():
        node = nested
        *parents, leaf = path.split(".")
        for p in parents:
            node = node.setdefault(p, {})
        node[leaf] = value
    return load_config(overrides=deep_merge(config.to_dict(), nested))


def labelled_period(counts: Sequence[Count], labels: Sequence[Label], lag: float) -> list[Count]:
    """Zählungen in der Zeit, in der Eingaben gemacht wurden (plus Toleranz).
    Davor und danach hat niemand mitgezählt; was hupometer dort zählt, ist
    kein Fehler."""
    if not labels:
        return list(counts)
    first = min(lb.t for lb in labels) - lag - MATCH_WINDOW_S
    last = max(lb.t for lb in labels) - lag + MATCH_WINDOW_S
    return [c for c in counts if first <= c.t <= last]


def evaluate(config: Config, data: Dataset, labels: Sequence[Label]) -> Evaluation:
    counts = simulate(data.frames, config.video, data.size)
    lag = estimate_lag(labels, counts, LAG_WINDOW_S)
    counts = labelled_period(counts, labels, lag)
    return Evaluation(match(labels, counts, MATCH_WINDOW_S, lag), lag, counts)


def _scaled(current: Any, factors: Sequence[float] = FACTORS) -> list[Any]:
    if isinstance(current, int):
        return sorted({max(1, round(current * f)) for f in factors})
    return sorted({round(current * f, 1) for f in factors})


def search_space(config: Config, data: Dataset) -> list[tuple[str, list[Any]]]:
    """Einstellungen und Werte, die durchprobiert werden – nur solche, die
    sich auf die mitgeschriebenen Daten auswirken."""
    v = config.video
    space: list[tuple[str, list[Any]]] = []
    if data.has_day:
        space.append(("video.detector.min_area_px", _scaled(v.detector.min_area_px, (0.5, 0.75, 1.0, 1.5, 2.0))))
    if data.has_night:
        n = v.night
        space += [
            ("video.night.light_threshold", data.light_levels),
            ("video.night.min_light_area_px", sorted({1, 2, 3, 5, 8} | {n.min_light_area_px})),
            ("video.night.group_gap_x_px", _scaled(n.group_gap_x_px)),
            ("video.night.group_gap_y_px", _scaled(n.group_gap_y_px)),
            ("video.night.vehicle_length_px", _scaled(n.vehicle_length_px)),
        ]
    t = v.tracker
    space += [
        ("video.tracker.max_distance_px", _scaled(t.max_distance_px)),
        ("video.tracker.max_prediction_error_px", _scaled(t.max_prediction_error_px)),
        ("video.tracker.max_missed_frames", sorted({max(0, t.max_missed_frames + k) for k in (-2, -1, 0, 1, 2)})),
        ("video.tracker.min_track_frames", sorted({max(1, t.min_track_frames + k) for k in (-2, -1, 0, 1, 2)})),
    ]
    return space


def _descend(config: Config, data: Dataset, labels: Sequence[Label]) -> tuple[Config, Evaluation]:
    best_cfg, best = config, evaluate(config, data, labels)
    space = search_space(config, data)
    for _ in range(ROUNDS):
        improved = False
        for path, values in space:
            for value in values:
                if value == get(best_cfg, path):
                    continue
                try:
                    candidate = with_changes(best_cfg, {path: value})
                except ConfigError:
                    continue
                ev = evaluate(candidate, data, labels)
                if ev.score > best.score:
                    best_cfg, best, improved = candidate, ev, True
        if not improved:
            break
    return best_cfg, best


def tune(config: Config, datasets: Sequence[Dataset], labels: Sequence[Label]) -> TuneResult:
    """Sucht für jeden Datensatz die beste Einstellung und nimmt die beste
    insgesamt; bei Gleichstand gewinnt der erste Datensatz (aktuelle
    Einstellungen des Hintergrundmodells).

    Erneut ausgewertete Bilder sind JPEG-komprimiert und laufen ohne
    Zeitdruck. Eine Variante gewinnt deshalb nur, wenn sie auch die
    Kontrolle (``Dataset.control``) übertrifft."""
    first = with_changes(config, datasets[0].changes) if datasets[0].changes else config
    before = evaluate(first, datasets[0], labels)
    results = []
    for data in datasets:
        start = with_changes(config, data.changes) if data.changes else config
        results.append((*_descend(start, data, labels), data))
    control = max((ev.score for _, ev, data in results if data.control), default=None)
    winner: tuple[Config, Evaluation, Dataset] | None = None
    for cfg, ev, data in results:
        if data.control or (data.changes and control is not None and ev.score <= control):
            continue
        if winner is None or ev.score > winner[1].score:
            winner = (cfg, ev, data)
    assert winner is not None
    cfg, ev, data = winner
    paths = [p for p, _ in search_space(config, data)] + list(data.changes)
    changes = {p: (get(config, p), get(cfg, p)) for p in paths if get(config, p) != get(cfg, p)}
    return TuneResult(cfg, before.matching, ev.matching, ev.lag, ev.counts, data, changes)
