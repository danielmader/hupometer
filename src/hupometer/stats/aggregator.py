"""Sammelt Ereignisse im Arbeitsspeicher und fasst sie zu Intervallen zusammen.

Thread-sicher: Video- und Audio-Thread rufen ``add`` auf, der Hauptthread
holt die Daten periodisch mit ``drain`` ab und schreibt sie in die Datenbank.
"""

from __future__ import annotations

import math
import threading
from collections import defaultdict
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from ..config import StorageConfig
from ..events import HornEvent, OperationTick, RejectedToneEvent, VehicleEvent
from ..timeutil import interval_start


@dataclass
class VehicleBucket:
    count: int = 0
    speed_n: int = 0
    speed_sum: float = 0.0
    speed_max: float | None = None


@dataclass
class HornBucket:
    count: int = 0
    duration_sum_s: float = 0.0
    duration_max_s: float = 0.0
    level_max_dbfs: float | None = None
    rejected_long: int = 0


@dataclass
class OperationBucket:
    video_seconds: float = 0.0
    video_frames: int = 0
    audio_seconds: float = 0.0


@dataclass
class Snapshot:
    vehicles: dict[tuple[str, str, str], VehicleBucket] = field(default_factory=dict)
    speed_hist: dict[tuple[str, str, str, int], int] = field(default_factory=dict)
    horns: dict[str, HornBucket] = field(default_factory=dict)
    operation: dict[str, OperationBucket] = field(default_factory=dict)
    single_events: list[tuple] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (self.vehicles or self.horns or self.operation or self.single_events)


class Aggregator:
    def __init__(self, cfg: StorageConfig, tz: ZoneInfo):
        self.cfg = cfg
        self.tz = tz
        self._lock = threading.Lock()
        self._reset()

    def _reset(self) -> None:
        self._vehicles: dict[tuple[str, str, str], VehicleBucket] = defaultdict(VehicleBucket)
        self._hist: dict[tuple[str, str, str, int], int] = defaultdict(int)
        self._horns: dict[str, HornBucket] = defaultdict(HornBucket)
        self._operation: dict[str, OperationBucket] = defaultdict(OperationBucket)
        self._single: list[tuple] = []

    def _interval(self, wall_time: float) -> str:
        return interval_start(wall_time, self.cfg.interval_minutes, self.tz)

    def speed_bin(self, kmh: float) -> int:
        """Untere Grenze der Histogrammklasse in km/h."""
        w = self.cfg.speed_bin_kmh
        return int(math.floor(kmh / w) * w)

    def add(self, ev: object) -> None:
        with self._lock:
            if isinstance(ev, VehicleEvent):
                self._add_vehicle(ev)
            elif isinstance(ev, HornEvent):
                b = self._horns[self._interval(ev.wall_time)]
                b.count += 1
                b.duration_sum_s += ev.duration_s
                b.duration_max_s = max(b.duration_max_s, ev.duration_s)
                b.level_max_dbfs = ev.level_dbfs if b.level_max_dbfs is None else max(b.level_max_dbfs, ev.level_dbfs)
                if self.cfg.store_single_events:
                    self._single.append(
                        (self._iso(ev.wall_time), "hupe", None, None, None, None, ev.duration_s, ev.level_dbfs)
                    )
            elif isinstance(ev, RejectedToneEvent):
                self._horns[self._interval(ev.wall_time)].rejected_long += 1
            elif isinstance(ev, OperationTick):
                b = self._operation[self._interval(ev.wall_time)]
                if ev.source == "video":
                    b.video_seconds += ev.seconds
                    b.video_frames += ev.frames
                else:
                    b.audio_seconds += ev.seconds

    def _add_vehicle(self, ev: VehicleEvent) -> None:
        iv = self._interval(ev.wall_time)
        b = self._vehicles[(iv, ev.direction, ev.vehicle_class)]
        b.count += 1
        if ev.speed_kmh is not None:
            b.speed_n += 1
            b.speed_sum += ev.speed_kmh
            b.speed_max = ev.speed_kmh if b.speed_max is None else max(b.speed_max, ev.speed_kmh)
            self._hist[(iv, ev.direction, ev.vehicle_class, self.speed_bin(ev.speed_kmh))] += 1
        if self.cfg.store_single_events:
            self._single.append(
                (self._iso(ev.wall_time), "fahrzeug", ev.direction, ev.vehicle_class, ev.speed_kmh, ev.size, None, None)
            )

    def _iso(self, wall_time: float) -> str:
        from datetime import datetime

        return datetime.fromtimestamp(wall_time, self.tz).isoformat(timespec="seconds")

    def drain(self) -> Snapshot:
        with self._lock:
            snap = Snapshot(
                vehicles=dict(self._vehicles),
                speed_hist=dict(self._hist),
                horns=dict(self._horns),
                operation=dict(self._operation),
                single_events=list(self._single),
            )
            self._reset()
        return snap
