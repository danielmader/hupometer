"""Ereignisse, die Video- und Audio-Pipeline an die Statistik melden.

Ereignisse enthalten ausschließlich Zahlen – nie Bild- oder Tondaten.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class VehicleEvent:
    """Ein Fahrzeug hat die Zähllinie gekreuzt."""

    wall_time: float  # Unix-Zeit (Sekunden) des Überfahrens der Zähllinie
    direction: str
    vehicle_class: str
    speed_kmh: Optional[float]  # None, wenn nicht messbar/aktiviert
    size: float  # Länge in m oder Fläche in px – je nach Klassifikationsmodus
    observations: int  # Anzahl Bilder, in denen das Objekt verfolgt wurde


@dataclass(frozen=True)
class HornEvent:
    """Ein Hupsignal wurde erkannt."""

    wall_time: float  # Unix-Zeit (Sekunden) des Beginns
    duration_s: float
    level_dbfs: float  # Spitzenpegel (dBFS, ggf. inkl. Kalibrieroffset)
    f0_hz: float  # Mittlerer Grundton


@dataclass(frozen=True)
class RejectedToneEvent:
    """Langes tonales Geräusch (Sirene, Alarm) – nicht als Hupe gezählt."""

    wall_time: float
    duration_s: float


@dataclass(frozen=True)
class OperationTick:
    """Betriebsdaten: wie viel Zeit tatsächlich ausgewertet wurde."""

    wall_time: float
    source: str  # "video" oder "audio"
    seconds: float
    frames: int = 0
