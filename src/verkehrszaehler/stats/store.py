"""SQLite-Speicher für die Intervall-Statistiken.

Schema (alle Zeitstempel = Intervallbeginn, ISO 8601 mit UTC-Offset):

* ``vehicle_counts``  – Anzahl und Tempo-Summen je Intervall/Richtung/Klasse
* ``speed_histogram`` – Tempo-Verteilung (für V85 und Anteil über Limit)
* ``horn_counts``     – Hupen je Intervall (Anzahl, Dauer, Spitzenpegel)
* ``operation``       – tatsächlich ausgewertete Sekunden Video/Audio
                        (wichtig, um Lücken/Ausfälle zu erkennen)
* ``events``          – optional Einzelereignisse (nur Zahlen)
* ``meta``            – Standortname, Intervalllänge, Schema-Version
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

from .aggregator import Snapshot

log = logging.getLogger(__name__)

SCHEMA_VERSION = "1"

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS vehicle_counts (
    interval_start TEXT NOT NULL,
    direction      TEXT NOT NULL,
    vehicle_class  TEXT NOT NULL,
    count          INTEGER NOT NULL DEFAULT 0,
    speed_n        INTEGER NOT NULL DEFAULT 0,
    speed_sum      REAL    NOT NULL DEFAULT 0,
    speed_max      REAL,
    PRIMARY KEY (interval_start, direction, vehicle_class)
);
CREATE TABLE IF NOT EXISTS speed_histogram (
    interval_start TEXT NOT NULL,
    direction      TEXT NOT NULL,
    vehicle_class  TEXT NOT NULL,
    bin_kmh        INTEGER NOT NULL,
    count          INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (interval_start, direction, vehicle_class, bin_kmh)
);
CREATE TABLE IF NOT EXISTS horn_counts (
    interval_start  TEXT PRIMARY KEY,
    count           INTEGER NOT NULL DEFAULT 0,
    duration_sum_s  REAL    NOT NULL DEFAULT 0,
    duration_max_s  REAL    NOT NULL DEFAULT 0,
    level_max_dbfs  REAL,
    rejected_long   INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS operation (
    interval_start TEXT PRIMARY KEY,
    video_seconds  REAL    NOT NULL DEFAULT 0,
    video_frames   INTEGER NOT NULL DEFAULT 0,
    audio_seconds  REAL    NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS events (
    ts            TEXT NOT NULL,
    kind          TEXT NOT NULL,
    direction     TEXT,
    vehicle_class TEXT,
    speed_kmh     REAL,
    size          REAL,
    duration_s    REAL,
    level_dbfs    REAL
);
"""


class StatsStore:
    def __init__(self, path: str | Path, site_name: str = "", interval_minutes: int = 15, readonly: bool = False):
        self.path = Path(path)
        if readonly:
            if not self.path.is_file():
                raise FileNotFoundError(f"Datenbank nicht gefunden: {self.path}")
            # Läuft der Dienst gerade, existiert die WAL-Datei → normal lesend
            # öffnen. Sonst "immutable", damit auch ohne Schreibrecht im
            # Verzeichnis gelesen werden kann (SQLite legt sonst -shm an).
            wal = Path(f"{self.path}-wal")
            mode = "mode=ro" if wal.exists() else "immutable=1"
            self.conn = sqlite3.connect(f"file:{self.path}?{mode}", uri=True)
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.conn = sqlite3.connect(self.path)
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.executescript(SCHEMA)
            self._init_meta(site_name, interval_minutes)
        self.conn.row_factory = sqlite3.Row

    def _init_meta(self, site_name: str, interval_minutes: int) -> None:
        cur = self.conn.execute("SELECT value FROM meta WHERE key='interval_minutes'")
        row = cur.fetchone()
        if row is not None and int(row[0]) != interval_minutes:
            log.warning(
                "Datenbank wurde mit %s-min-Intervallen angelegt, Konfiguration sagt %d min. "
                "Berichte bleiben korrekt, Intervalle sind aber gemischt.",
                row[0],
                interval_minutes,
            )
        with self.conn:
            self.conn.execute("INSERT OR IGNORE INTO meta VALUES ('schema_version', ?)", (SCHEMA_VERSION,))
            self.conn.execute("INSERT OR IGNORE INTO meta VALUES ('interval_minutes', ?)", (str(interval_minutes),))
            if site_name:
                self.conn.execute("INSERT OR REPLACE INTO meta VALUES ('site_name', ?)", (site_name,))

    def meta(self) -> dict[str, str]:
        return {r[0]: r[1] for r in self.conn.execute("SELECT key, value FROM meta")}

    def write(self, snap: Snapshot) -> None:
        if snap.empty:
            return
        with self.conn:
            self.conn.executemany(
                """
                INSERT INTO vehicle_counts VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(interval_start, direction, vehicle_class) DO UPDATE SET
                    count     = count + excluded.count,
                    speed_n   = speed_n + excluded.speed_n,
                    speed_sum = speed_sum + excluded.speed_sum,
                    speed_max = CASE
                        WHEN speed_max IS NULL THEN excluded.speed_max
                        WHEN excluded.speed_max IS NULL THEN speed_max
                        ELSE max(speed_max, excluded.speed_max) END
                """,
                [(*k, b.count, b.speed_n, b.speed_sum, b.speed_max) for k, b in snap.vehicles.items()],
            )
            self.conn.executemany(
                """
                INSERT INTO speed_histogram VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(interval_start, direction, vehicle_class, bin_kmh) DO UPDATE SET
                    count = count + excluded.count
                """,
                [(*k, n) for k, n in snap.speed_hist.items()],
            )
            self.conn.executemany(
                """
                INSERT INTO horn_counts VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(interval_start) DO UPDATE SET
                    count          = count + excluded.count,
                    duration_sum_s = duration_sum_s + excluded.duration_sum_s,
                    duration_max_s = max(duration_max_s, excluded.duration_max_s),
                    level_max_dbfs = CASE
                        WHEN level_max_dbfs IS NULL THEN excluded.level_max_dbfs
                        WHEN excluded.level_max_dbfs IS NULL THEN level_max_dbfs
                        ELSE max(level_max_dbfs, excluded.level_max_dbfs) END,
                    rejected_long  = rejected_long + excluded.rejected_long
                """,
                [
                    (k, b.count, b.duration_sum_s, b.duration_max_s, b.level_max_dbfs, b.rejected_long)
                    for k, b in snap.horns.items()
                ],
            )
            self.conn.executemany(
                """
                INSERT INTO operation VALUES (?, ?, ?, ?)
                ON CONFLICT(interval_start) DO UPDATE SET
                    video_seconds = video_seconds + excluded.video_seconds,
                    video_frames  = video_frames + excluded.video_frames,
                    audio_seconds = audio_seconds + excluded.audio_seconds
                """,
                [(k, b.video_seconds, b.video_frames, b.audio_seconds) for k, b in snap.operation.items()],
            )
            if snap.single_events:
                self.conn.executemany("INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?, ?)", snap.single_events)
        log.debug(
            "Gespeichert: %d Fahrzeug-, %d Hupen-, %d Betriebszeilen",
            len(snap.vehicles),
            len(snap.horns),
            len(snap.operation),
        )

    def close(self) -> None:
        self.conn.close()
