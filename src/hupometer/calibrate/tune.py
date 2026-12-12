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
class Recording:
    """Eine Sitzung: mitgeschriebene Rohdaten und die Eingaben dazu."""

    data: Dataset
    labels: list[Label]
    #: Herkunft für den Bericht, z. B. der Name der Rohdatendatei
    name: str = ""


@dataclass
class Evaluation:
    """Ergebnis einer Einstellung an einer Sitzung."""

    matching: Matching
    lag: float
    counts: list[Count]

    @property
    def score(self) -> float:
        return self.matching.score


@dataclass
class JointEvaluation:
    """Ergebnis einer Einstellung an mehreren Sitzungen; bewertet wird die
    Übereinstimmung über alle Eingaben zusammen."""

    parts: list[Evaluation]

    @property
    def matching(self) -> Matching:
        return Matching.merged([p.matching for p in self.parts])

    @property
    def score(self) -> float:
        return self.matching.score


@dataclass
class Variant:
    """Beste Abstimmung einer Gruppe von Sitzungen (live, Kontrolle oder
    mit anderen Einstellungen erneut ausgewertet)."""

    #: Einstellungen, mit denen die Daten entstanden sind (leer: wie konfiguriert)
    changes: dict[str, Any]
    control: bool
    too_slow: bool
    config: Config
    evaluation: JointEvaluation

    @property
    def score(self) -> float:
        return self.evaluation.score


@dataclass
class TuneResult:
    config: Config
    before: JointEvaluation
    after: JointEvaluation
    #: die Sitzungen, an denen ``after`` gemessen wurde
    recordings: list[Recording]
    #: geänderte Einstellungen: Pfad -> (vorher, nachher)
    changes: dict[str, tuple[Any, Any]] = field(default_factory=dict)
    #: alle Gruppen in der Reihenfolge der Eingabe, die erste ist die Grundlage
    variants: list[Variant] = field(default_factory=list)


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


def evaluate_all(config: Config, recordings: Sequence[Recording]) -> JointEvaluation:
    """Jede Sitzung mit ihrer eigenen Reaktionszeit."""
    return JointEvaluation([evaluate(config, r.data, r.labels) for r in recordings])


def _scaled(current: Any, factors: Sequence[float] = FACTORS) -> list[Any]:
    if isinstance(current, int):
        return sorted({max(1, round(current * f)) for f in factors})
    return sorted({round(current * f, 1) for f in factors})


def search_space(config: Config, datasets: Sequence[Dataset]) -> list[tuple[str, list[Any]]]:
    """Einstellungen und Werte, die durchprobiert werden – nur solche, die
    sich auf die mitgeschriebenen Daten auswirken."""
    v = config.video
    space: list[tuple[str, list[Any]]] = []
    if v.detector.method == "motion" and any(d.has_day for d in datasets):
        # kleinere Flächen hat mindestens eine Sitzung nicht mitgeschrieben
        floor = _area_floor(datasets)
        areas = _scaled(v.detector.min_area_px, (0.5, 0.75, 1.0, 1.5, 2.0))
        space.append(("video.detector.min_area_px", [a for a in areas if a >= floor] or [v.detector.min_area_px]))
    night = [d for d in datasets if d.light_levels]
    if night:
        n = v.night
        space += [
            ("video.night.light_threshold", _light_levels(datasets)),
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


def _area_floor(datasets: Sequence[Dataset]) -> float:
    return max((d.area_floor for d in datasets if d.has_day), default=0.0)


def _light_levels(datasets: Sequence[Dataset]) -> list[int]:
    """Lichtschwellen, die alle Sitzungen mit Lichtpunkten mitgeschrieben haben."""
    recorded = [set(d.light_levels) for d in datasets if d.light_levels]
    return sorted(set.intersection(*recorded)) if recorded else []


def coverage_notes(config: Config, datasets: Sequence[Dataset]) -> list[str]:
    """Hinweise, wenn die Ausgangswerte außerhalb dessen liegen, was die
    Sitzungen mitgeschrieben haben; dann stimmt der Vergleich „vorher“ nicht."""
    notes = []
    floor = _area_floor(datasets)
    if config.video.detector.min_area_px < floor:
        notes.append(
            f"Hinweis: video.detector.min_area_px {config.video.detector.min_area_px:g} liegt unter dem, was eine "
            f"Sitzung mitgeschrieben hat (ab {floor:g}); kleinere Flächen fehlen im Vergleich."
        )
    levels = _light_levels(datasets)
    if levels and config.video.night.light_threshold not in levels:
        notes.append(
            f"Hinweis: video.night.light_threshold {config.video.night.light_threshold} wurde nicht in allen "
            f"Sitzungen mitgeschrieben (gemeinsam: {', '.join(map(str, levels))}); nachts fehlen Lichter im Vergleich."
        )
    return notes


def _descend(config: Config, recordings: Sequence[Recording]) -> tuple[Config, JointEvaluation]:
    best_cfg, best = config, evaluate_all(config, recordings)
    space = search_space(config, [r.data for r in recordings])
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
                ev = evaluate_all(candidate, recordings)
                if ev.score > best.score:
                    best_cfg, best, improved = candidate, ev, True
        if not improved:
            break
    return best_cfg, best


def _changes(group: Sequence[Recording]) -> dict[str, Any]:
    """Einstellungen, mit denen die Daten einer Gruppe entstanden sind
    (bei erneut ausgewerteten Bildern für alle Sitzungen der Gruppe gleich)."""
    return group[0].data.changes


def tune(config: Config, groups: Sequence[Sequence[Recording]]) -> TuneResult:
    """Sucht für jede Gruppe von Sitzungen die beste Einstellung und nimmt die
    beste insgesamt. Die erste Gruppe sind die Live-Daten (oder die
    Rohdatendateien); weitere Gruppen sind dieselben Sitzungen, erneut
    ausgewertet mit anderem Hintergrundmodell oder der anderen Erkennung
    (Bewegung oder Erkennungsmodell). Bei Gleichstand gewinnt die
    erste Gruppe.

    Erneut ausgewertete Bilder sind JPEG-komprimiert und laufen ohne
    Zeitdruck. Eine Variante gewinnt deshalb nur, wenn sie auch die
    Kontrolle (``Dataset.control``) übertrifft."""
    first = with_changes(config, _changes(groups[0])) if _changes(groups[0]) else config
    before = evaluate_all(first, groups[0])
    results = []
    variants = []
    for group in groups:
        start = with_changes(config, _changes(group)) if _changes(group) else config
        results.append((*_descend(start, group), group))
        data = group[0].data
        variants.append(Variant(data.changes, data.control, data.too_slow, results[-1][0], results[-1][1]))
    control = max((ev.score for _, ev, g in results if g[0].data.control and not g[0].data.too_slow), default=None)
    winner: tuple[Config, JointEvaluation, Sequence[Recording]] | None = None
    for cfg, ev, group in results:
        data = group[0].data
        if data.control or data.too_slow or (_changes(group) and control is not None and ev.score <= control):
            continue
        if winner is None or ev.score > winner[1].score:
            winner = (cfg, ev, group)
    assert winner is not None
    cfg, ev, group = winner
    datasets = [r.data for r in group]
    # die Gewinnerin kann mit einer anderen Erkennung andere Einstellungen abgestimmt haben
    paths = dict.fromkeys([p for c in (config, cfg) for p, _ in search_space(c, datasets)] + list(_changes(group)))
    changes = {p: (get(config, p), get(cfg, p)) for p in paths if get(config, p) != get(cfg, p)}
    return TuneResult(cfg, before, ev, list(group), changes, variants)
