"""Bericht und Einstellungsvorschlag einer Kalibrierung (nur Zahlen)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from typing import Any

from ..tools.site_file import toml_value
from .labels import KIND_NAMES, Label, Matching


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
    return rows


def label_summary(labels: Sequence[Label], direction_names: Sequence[str]) -> list[str]:
    counts = Counter((lb.direction, lb.kind) for lb in labels)
    rows = []
    for d, name in enumerate(direction_names):
        parts = [f"{KIND_NAMES[k]} {counts[(d, k)]}" for k in KIND_NAMES if counts[(d, k)]]
        rows.append(f"  {name}: {', '.join(parts) if parts else 'keine'}")
    return rows
