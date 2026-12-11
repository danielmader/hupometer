"""Zeit-Hilfsfunktionen: Intervallgrenzen in lokaler Zeitzone."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo


def interval_start(wall_time: float, minutes: int, tz: ZoneInfo) -> str:
    """Gibt den Beginn des Statistik-Intervalls als ISO-Zeitstempel mit
    UTC-Offset zurück, z. B. ``2026-12-11T11:15:00+01:00``.

    Die Intervalle beginnen jeweils zur vollen Stunde bzw. um Mitternacht
    (bei Intervallen > 60 min). Der Offset macht Zeitstempel rund um die
    Sommerzeitumstellung eindeutig.
    """
    local = datetime.fromtimestamp(wall_time, tz)
    minute_of_day = local.hour * 60 + local.minute
    floored = minute_of_day - (minute_of_day % minutes)
    start = local.replace(hour=floored // 60, minute=floored % 60, second=0, microsecond=0)
    return start.isoformat()
