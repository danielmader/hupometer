"""Hupenerkennung per Spektralanalyse.

Eine Hupe ist laut, tonal und stark harmonisch (Grundton meist 300–550 Hz,
dazu deutliche Obertöne). Pro Block (Standard 128 ms) werden berechnet:

* Pegel (dBFS) und ein gleitend geschätztes Grundgeräusch,
* der Grundton f0 per Harmonischen-Summe im Suchband,
* der Harmonischen-Anteil: Energie bei f0, 2·f0, … relativ zur Energie
  des gesamten Analysebands,
* die Prominenz des Grundtons gegenüber dem Median des Suchbands.

Ein Block gilt als "hupenartig", wenn alle Schwellen erfüllt sind. Eine
Zustandsmaschine fasst solche Blöcke zu Ereignissen mit Mindest- und
Höchstdauer zusammen. Es wird nichts gespeichert außer den Kennzahlen.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np

from ..config import HornConfig
from ..events import HornEvent, RejectedToneEvent

EPS = 1e-12


@dataclass
class BlockFeatures:
    t: float
    level_dbfs: float
    noise_floor_dbfs: float
    f0_hz: float
    harmonic_ratio: float
    prominence_db: float
    is_horn_like: bool
    active: bool


class HornDetector:
    def __init__(self, cfg: HornConfig, sample_rate: int, block_size: int, calibration_offset_db: float = 0.0):
        self.cfg = cfg
        self.sample_rate = sample_rate
        self.block_size = block_size
        self.block_s = block_size / sample_rate
        self.offset_db = calibration_offset_db
        self.window = np.hanning(block_size).astype(np.float32)
        self.freqs = np.fft.rfftfreq(block_size, 1.0 / sample_rate)
        df = self.freqs[1]
        self.df = df
        self.band_lo = int(np.ceil(100.0 / df))
        self.band_hi = int(np.floor(cfg.analysis_max_hz / df))
        self.f0_lo = max(1, int(np.ceil(cfg.f_min_hz / df)))
        self.f0_hi = int(np.floor(cfg.f_max_hz / df))
        self.tol = max(1, int(round(cfg.harmonic_tolerance_hz / df)))
        self.candidates = np.arange(self.f0_lo, self.f0_hi + 1)
        self.noise_floor = cfg.noise_floor_init_dbfs + calibration_offset_db
        # Zustandsmaschine
        self._active = False
        self._start_t = 0.0
        self._last_true_t = 0.0
        self._peak_level = -200.0
        self._f0_sum = 0.0
        self._f0_n = 0
        self.last: Optional[BlockFeatures] = None

    # ------------------------------------------------------------ Merkmale

    def analyze(self, block: np.ndarray, t: float) -> BlockFeatures:
        cfg = self.cfg
        x = block - float(block.mean())
        rms = float(np.sqrt(np.mean(x * x)))
        level = 20.0 * np.log10(rms + EPS) + self.offset_db

        spec = np.fft.rfft(x * self.window)
        power = (spec.real * spec.real + spec.imag * spec.imag).astype(np.float64)
        csum = np.concatenate(([0.0], np.cumsum(power)))
        n_bins = len(power)

        def band_energy(lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
            lo = np.clip(lo, 0, n_bins)
            hi = np.clip(hi, 0, n_bins)
            return csum[hi] - csum[lo]

        total = csum[self.band_hi + 1] - csum[self.band_lo] + EPS

        # Harmonischen-Summe für jeden Grundton-Kandidaten
        hsum = np.zeros(len(self.candidates))
        for k in range(1, cfg.harmonics + 1):
            centers = self.candidates * k
            valid = centers + self.tol <= self.band_hi
            e = band_energy(centers - self.tol, centers + self.tol + 1)
            hsum += np.where(valid, e, 0.0)
        best = int(np.argmax(hsum))
        f0_bin = int(self.candidates[best])
        ratio = float(hsum[best] / total)

        band = power[self.f0_lo : self.f0_hi + 1]
        peak = float(power[max(0, f0_bin - self.tol) : f0_bin + self.tol + 1].max())
        prominence = 10.0 * np.log10((peak + EPS) / (float(np.median(band)) + EPS))
        f0 = float(f0_bin * self.df)

        horn_like = (
            level >= cfg.min_level_dbfs + self.offset_db
            and level - self.noise_floor >= cfg.min_level_above_floor_db
            and ratio >= cfg.min_harmonic_ratio
            and prominence >= cfg.min_peak_prominence_db
        )
        feats = BlockFeatures(t, level, self.noise_floor, f0, ratio, prominence, horn_like, self._active)
        return feats

    def _update_floor(self, level: float) -> None:
        """Grundgeräusch: steigt langsam (tau), fällt 10× schneller."""
        tau = self.cfg.noise_floor_tau_s
        if level < self.noise_floor:
            tau /= 10.0
        alpha = min(1.0, self.block_s / tau)
        self.noise_floor += alpha * (level - self.noise_floor)

    # ------------------------------------------------------------- Ereignisse

    def process(self, block: np.ndarray, t: float) -> list[object]:
        """Analysiert einen Block, ``t`` = Blockbeginn (Unix-Zeit).
        Gibt abgeschlossene Ereignisse zurück."""
        feats = self.analyze(block, t)
        events: list[object] = []
        cfg = self.cfg
        if feats.is_horn_like:
            if not self._active:
                self._active = True
                self._start_t = t
                self._peak_level = -200.0
                self._f0_sum, self._f0_n = 0.0, 0
            self._last_true_t = t
            self._peak_level = max(self._peak_level, feats.level_dbfs)
            self._f0_sum += feats.f0_hz
            self._f0_n += 1
        else:
            if self._active and t - (self._last_true_t + self.block_s) >= cfg.release_s:
                ev = self._close_event()
                if ev is not None:
                    events.append(ev)
            if not self._active:
                self._update_floor(feats.level_dbfs)
        feats.active = self._active
        self.last = feats
        return events

    def _close_event(self) -> Optional[object]:
        self._active = False
        duration = self._last_true_t + self.block_s - self._start_t
        if duration < self.cfg.min_duration_s:
            return None
        if duration > self.cfg.max_duration_s:
            return RejectedToneEvent(self._start_t, duration)
        return HornEvent(
            wall_time=self._start_t,
            duration_s=duration,
            level_dbfs=self._peak_level,
            f0_hz=self._f0_sum / max(1, self._f0_n),
        )

    def flush(self) -> list[object]:
        if self._active:
            ev = self._close_event()
            return [ev] if ev is not None else []
        return []
