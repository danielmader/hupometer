"""Auswertung der Statistik-Datenbank: Tabellen für Terminal und CSV."""

from __future__ import annotations

import csv
import sys
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Optional, TextIO

from .store import StatsStore

GROUPS = {
    "interval": "je Statistik-Intervall",
    "hour": "je Stunde",
    "day": "je Tag",
    "hourofday": "Tagesgang (Mittel je Uhrzeit über alle Tage)",
    "weekday": "Wochengang (Mittel je Wochentag)",
    "total": "Gesamtzeitraum",
}

WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def group_key(interval_start: str, group: str) -> str:
    if group == "interval":
        return interval_start[:16]
    if group == "hour":
        return interval_start[:13] + ":00"
    if group == "day":
        return interval_start[:10]
    if group == "hourofday":
        return interval_start[11:13] + ":00"
    if group == "weekday":
        d = datetime.fromisoformat(interval_start)
        return f"{d.weekday()}-{WEEKDAYS[d.weekday()]}"
    if group == "total":
        return "gesamt"
    raise ValueError(f"Unbekannte Gruppierung: {group}")


@dataclass
class Row:
    key: str
    days: set[str] = field(default_factory=set)
    video_s: float = 0.0
    audio_s: float = 0.0
    count_by_dir: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    count_by_class: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    speed_n: int = 0
    speed_sum: float = 0.0
    speed_max: Optional[float] = None
    hist: dict[int, int] = field(default_factory=lambda: defaultdict(int))
    horns: int = 0
    horn_duration_s: float = 0.0
    rejected: int = 0

    @property
    def vehicles(self) -> int:
        return sum(self.count_by_dir.values())

    @property
    def speed_mean(self) -> Optional[float]:
        return self.speed_sum / self.speed_n if self.speed_n else None


def percentile_from_hist(hist: dict[int, int], bin_width: float, q: float) -> Optional[float]:
    """Perzentil (0…1) aus Histogramm mit linearer Interpolation in der Klasse."""
    total = sum(hist.values())
    if total == 0:
        return None
    target = q * total
    cum = 0.0
    for lower in sorted(hist):
        n = hist[lower]
        if cum + n >= target:
            frac = (target - cum) / n if n else 0.0
            return lower + frac * bin_width
        cum += n
    last = max(hist)
    return last + bin_width


def share_above(hist: dict[int, int], bin_width: float, limit: float) -> Optional[float]:
    """Anteil (0…1) über ``limit``; Klassen, die das Limit enthalten, anteilig."""
    total = sum(hist.values())
    if total == 0:
        return None
    above = 0.0
    for lower, n in hist.items():
        upper = lower + bin_width
        if lower >= limit:
            above += n
        elif upper > limit:
            above += n * (upper - limit) / bin_width
    return above / total


def build_report(
    store: StatsStore,
    group: str,
    start: Optional[str] = None,
    end: Optional[str] = None,
    direction: Optional[str] = None,
) -> list[Row]:
    """Liest die Datenbank und fasst nach ``group`` zusammen.

    ``start``/``end``: ISO-Datum oder -Zeitpunkt (lokal, inklusive Start,
    exklusive Ende), Vergleich als Text auf ``interval_start``.
    """
    where = []
    params: list[str] = []
    if start:
        where.append("interval_start >= ?")
        params.append(start)
    if end:
        where.append("interval_start < ?")
        params.append(end)
    w = ("WHERE " + " AND ".join(where)) if where else ""
    dir_clause = ""
    dir_params: list[str] = []
    if direction:
        dir_clause = (" AND " if w else "WHERE ") + "direction = ?"
        dir_params = [direction]

    rows: dict[str, Row] = {}

    def row(iv: str) -> Row:
        k = group_key(iv, group)
        r = rows.get(k)
        if r is None:
            r = rows[k] = Row(k)
        r.days.add(iv[:10])
        return r

    c = store.conn
    for r_ in c.execute(f"SELECT * FROM operation {w}", params):
        r = row(r_["interval_start"])
        r.video_s += r_["video_seconds"]
        r.audio_s += r_["audio_seconds"]
    for r_ in c.execute(f"SELECT * FROM vehicle_counts {w}{dir_clause}", params + dir_params):
        r = row(r_["interval_start"])
        r.count_by_dir[r_["direction"]] += r_["count"]
        r.count_by_class[r_["vehicle_class"]] += r_["count"]
        r.speed_n += r_["speed_n"]
        r.speed_sum += r_["speed_sum"]
        if r_["speed_max"] is not None:
            r.speed_max = r_["speed_max"] if r.speed_max is None else max(r.speed_max, r_["speed_max"])
    for r_ in c.execute(f"SELECT * FROM speed_histogram {w}{dir_clause}", params + dir_params):
        row(r_["interval_start"]).hist[r_["bin_kmh"]] += r_["count"]
    for r_ in c.execute(f"SELECT * FROM horn_counts {w}", params):
        r = row(r_["interval_start"])
        r.horns += r_["count"]
        r.horn_duration_s += r_["duration_sum_s"]
        r.rejected += r_["rejected_long"]
    return [rows[k] for k in sorted(rows)]


def nominal_seconds(row: Row, group: str, interval_minutes: int) -> float:
    """Sollzeit eines Zeilen-Zeitraums – Basis für die Abdeckung in %."""
    days = max(1, len(row.days))
    if group == "interval":
        return interval_minutes * 60.0
    if group == "hour":
        return 3600.0
    if group == "hourofday":
        return 3600.0 * days
    if group in ("day", "weekday", "total"):
        return 86400.0 * days
    return 0.0


def _fmt(v: Optional[float], digits: int = 0) -> str:
    return "–" if v is None else f"{v:.{digits}f}"


def collect_names(rows: Iterable[Row]) -> tuple[list[str], list[str]]:
    dirs: set[str] = set()
    classes: set[str] = set()
    for r in rows:
        dirs.update(r.count_by_dir)
        classes.update(r.count_by_class)
    return sorted(dirs), sorted(classes)


def to_records(
    rows: list[Row], group: str, interval_minutes: int, bin_width: float, speed_limit: float
) -> tuple[list[str], list[dict[str, object]]]:
    """Wandelt Zeilen in flache Datensätze (für CSV und Terminal)."""
    dirs, classes = collect_names(rows)
    per_day = group in ("hourofday", "weekday")
    header = ["zeitraum", "abdeckung_video_pct", "abdeckung_audio_pct", "fahrzeuge_gesamt"]
    header += [f"fahrzeuge_{d}" for d in dirs] + [f"klasse_{c}" for c in classes]
    header += [
        "tempo_n",
        "tempo_mittel_kmh",
        "v85_kmh",
        f"anteil_ueber_{speed_limit:g}_pct",
        "tempo_max_kmh",
        "hupen",
        "hupen_dauer_s",
        "toene_verworfen",
    ]
    if per_day:
        header.insert(1, "tage")
    records = []
    for r in rows:
        nominal = nominal_seconds(r, group, interval_minutes)
        div = max(1, len(r.days)) if per_day else 1

        def avg(n: float, div: int = div) -> float | int:
            return round(n / div, 1) if per_day else n

        above = share_above(r.hist, bin_width, speed_limit)
        rec: dict[str, object] = {
            "zeitraum": r.key.split("-", 1)[1] if group == "weekday" else r.key,
            "abdeckung_video_pct": round(100 * r.video_s / nominal, 1) if nominal else None,
            "abdeckung_audio_pct": round(100 * r.audio_s / nominal, 1) if nominal else None,
            "fahrzeuge_gesamt": avg(r.vehicles),
        }
        if per_day:
            rec["tage"] = len(r.days)
        for d in dirs:
            rec[f"fahrzeuge_{d}"] = avg(r.count_by_dir.get(d, 0))
        for c in classes:
            rec[f"klasse_{c}"] = avg(r.count_by_class.get(c, 0))
        mean = r.speed_mean
        v85 = percentile_from_hist(r.hist, bin_width, 0.85)
        rec.update(
            {
                "tempo_n": r.speed_n,
                "tempo_mittel_kmh": round(mean, 1) if mean is not None else None,
                "v85_kmh": round(v85, 1) if v85 is not None else None,
                f"anteil_ueber_{speed_limit:g}_pct": round(100 * above, 1) if above is not None else None,
                "tempo_max_kmh": round(r.speed_max, 1) if r.speed_max is not None else None,
                "hupen": avg(r.horns),
                "hupen_dauer_s": round(r.horn_duration_s / div, 1),
                "toene_verworfen": avg(r.rejected),
            }
        )
        records.append(rec)
    return header, records


def write_csv(header: list[str], records: list[dict[str, object]], out: TextIO) -> None:
    w = csv.DictWriter(out, fieldnames=header, delimiter=";", extrasaction="ignore")
    w.writeheader()
    for rec in records:
        w.writerow(
            {k: ("" if v is None else str(v).replace(".", ",") if isinstance(v, float) else v) for k, v in rec.items()}
        )


def print_table(header: list[str], records: list[dict[str, object]], out: Optional[TextIO] = None) -> None:
    """Kompakte Terminaltabelle (Spalten ohne Klassen-Details)."""
    out = out or sys.stdout
    short = {
        "zeitraum": "Zeitraum",
        "tage": "Tage",
        "abdeckung_video_pct": "Video%",
        "abdeckung_audio_pct": "Audio%",
        "fahrzeuge_gesamt": "Kfz",
        "tempo_mittel_kmh": "Ø km/h",
        "v85_kmh": "V85",
        "tempo_max_kmh": "max",
        "hupen": "Hupen",
    }
    cols = [h for h in header if h in short or h.startswith("fahrzeuge_") or h.startswith("anteil_ueber_")]
    titles = []
    for h in cols:
        if h in short:
            titles.append(short[h])
        elif h.startswith("anteil_ueber_"):
            titles.append(">" + h.split("_")[2])
        else:
            titles.append(h.removeprefix("fahrzeuge_"))
    table = [titles] + [["–" if rec.get(h) is None else str(rec.get(h)) for h in cols] for rec in records]
    widths = [max(len(row[i]) for row in table) for i in range(len(cols))]
    for i, line in enumerate(table):
        out.write(
            "  ".join(cell.rjust(widths[j]) if j else cell.ljust(widths[j]) for j, cell in enumerate(line)) + "\n"
        )
        if i == 0:
            out.write("  ".join("-" * wd for wd in widths) + "\n")


def parse_day(text: str) -> str:
    """Akzeptiert 'heute', 'gestern', 'YYYY-MM-DD' oder ISO-Zeitpunkt."""
    t = text.strip().lower()
    if t == "heute":
        return date.today().isoformat()
    if t == "gestern":
        return (date.today() - timedelta(days=1)).isoformat()
    datetime.fromisoformat(text)  # Validierung
    return text
