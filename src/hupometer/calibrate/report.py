"""Bericht und Einstellungsvorschlag einer Kalibrierung (nur Zahlen)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from ..tools.site_file import toml_value
from .labels import CLASS_OF_KIND, KIND_NAMES, Label, Matching

if TYPE_CHECKING:
    from .tune import Variant

METHOD_NAMES = {"motion": "Bewegung", "model": "Modell"}


def short(value: Any) -> str:
    text = toml_value(value) if value is not None else "–"
    return text if len(text) <= 40 else text[:37] + "..."


def suggestion_toml(changes: dict[str, tuple[Any, Any]], header: str) -> str:
    """Geänderte Einstellungen als Ausschnitt einer Standortdatei."""
    lines = [f"# {line}" for line in header.splitlines()]
    tables: dict[str, list[str]] = {}
    for path, (old, new) in changes.items():
        table, key = path.rsplit(".", 1)
        tables.setdefault(table, []).append(f"{key} = {toml_value(new)}  # vorher {short(old)}")
    for table, entries in tables.items():
        lines += ["", f"[{table}]", *entries]
    return "\n".join(lines) + "\n"


def matching_table(m: Matching, direction_names: Sequence[str]) -> list[str]:
    """Je Richtung: Eingaben, Zählungen, Treffer, verpasst, zusätzlich."""
    rows = [f"  {'Richtung':<16}{'Eingaben':>9}{'gezählt':>9}{'Treffer':>9}{'verpasst':>10}{'zusätzlich':>12}"]
    for d, name in enumerate(direction_names):
        hits = sum(p.label.direction == d for p in m.pairs)
        missed = sum(lb.direction == d for lb in m.missed)
        extra = sum(c.direction == d for c in m.extra)
        rows.append(f"  {name:<16}{hits + missed:>9}{hits + extra:>9}{hits:>9}{missed:>10}{extra:>12}")
    rows.append(f"  Übereinstimmung (F1): {m.score:.0%}")
    hits, n = type_hits(m)
    if n:
        rows.append(f"  Typ richtig bei Tag: {hits} von {n}")
    return rows


def type_hits(m: Matching) -> tuple[int, int]:
    """Treffer bei Tag, deren Klasse zum eingegebenen Typ passt, und alle
    Treffer bei Tag; nur mit den Klassennamen der Standardkonfiguration."""
    known = set(CLASS_OF_KIND.values())
    day = [p for p in m.pairs if not p.count.night and p.count.vehicle_class in known]
    return sum(CLASS_OF_KIND[p.label.kind] == p.count.vehicle_class for p in day), len(day)


def variant_lines(variants: Sequence[Variant], origin: str) -> list[str]:
    """Vergleich der Erkennungen: je Gruppe die Übereinstimmung nach ihrer
    Abstimmung. ``origin``: woher die erste Gruppe stammt (live, Rohdaten)."""
    rows = [
        "Erkennung im Vergleich (Übereinstimmung F1 nach der Abstimmung; eine erneut ausgewertete "
        "Variante gilt nur, wenn sie die unveränderte übertrifft):"
    ]
    for i, v in enumerate(variants):
        name = METHOD_NAMES[v.config.video.detector.method]
        if "video.detector.var_threshold" in v.changes:
            name += f", var_threshold {short(v.changes['video.detector.var_threshold'])}"
        where = origin if i == 0 else "erneut ausgewertet, unverändert" if v.control else "erneut ausgewertet"
        if v.too_slow:
            rows.append(f"  {name} ({where}): abgebrochen, zu langsam für die Bildrate, nicht vorgeschlagen")
            continue
        hits, n = type_hits(v.evaluation.matching)
        typ = f" (Typ richtig bei Tag: {hits} von {n})" if n else ""
        rows.append(f"  {name} ({where}): {v.score:.0%}{typ}")
    return rows


def label_summary(labels: Sequence[Label], direction_names: Sequence[str]) -> list[str]:
    counts = Counter((lb.direction, lb.kind) for lb in labels)
    rows = []
    for d, name in enumerate(direction_names):
        parts = [f"{KIND_NAMES[k]} {counts[(d, k)]}" for k in KIND_NAMES if counts[(d, k)]]
        rows.append(f"  {name}: {', '.join(parts) if parts else 'keine'}")
    return rows
