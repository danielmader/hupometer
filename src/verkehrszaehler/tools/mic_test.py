"""Mikrofon-Test und Abstimmung der Hupenerkennung im Terminal.

Zeigt laufend Pegel, Grundgeräusch, erkannten Grundton, Harmonischen-Anteil
und Prominenz an und markiert hupenartige Blöcke. Am Ende (Strg+C oder
nach ``--seconds``) folgt eine Auswertung mit Hinweisen für die Schwellen.
Es wird nichts aufgezeichnet.
"""

from __future__ import annotations

import signal
import sys
import threading
import time
from collections import deque
from typing import Optional

import numpy as np

from ..audio.horn import BlockFeatures
from ..audio.pipeline import AudioPipeline
from ..audio.source import create_source
from ..config import Config
from ..events import HornEvent, RejectedToneEvent

MAX_BLOCKS = 60 * 60 * 8  # ≈ 1 h bei 128-ms-Blöcken


class MicTest:
    def __init__(self, cfg: Config, seconds: Optional[float] = None, wav: Optional[str] = None):
        self.cfg = cfg
        self.seconds = seconds
        self.wav = wav
        self.stop = threading.Event()
        self.features: deque[BlockFeatures] = deque(maxlen=MAX_BLOCKS)
        self.events: list[object] = []
        self._last_print = 0.0
        self._t_start = time.monotonic()
        self.tty = sys.stdout.isatty()

    def _sink(self, ev: object) -> None:
        if isinstance(ev, (HornEvent, RejectedToneEvent)):
            self.events.append(ev)
            self._clear_line()
            if isinstance(ev, HornEvent):
                print(
                    f"  >>> HUPE erkannt: {ev.duration_s:.2f} s, Spitze {ev.level_dbfs:.1f} dBFS, "
                    f"Grundton {ev.f0_hz:.0f} Hz"
                )
            else:
                print(f"  --- langer Ton verworfen ({ev.duration_s:.1f} s > max_duration_s)")

    def _clear_line(self) -> None:
        if self.tty:
            sys.stdout.write("\r\033[K")

    def _hook(self, f: BlockFeatures) -> None:
        self.features.append(f)
        now = time.monotonic()
        if self.seconds and now - self._t_start >= self.seconds:
            self.stop.set()
        if now - self._last_print < 0.25 and not self.wav:
            return
        self._last_print = now
        h = self.cfg.audio.horn
        bar_len = int(np.clip((f.level_dbfs + 80) / 80 * 30, 0, 30))
        bar = "#" * bar_len + "." * (30 - bar_len)
        flag = "HUPE?" if f.is_horn_like else "     "

        def mark(ok: bool) -> str:
            return "*" if ok else " "

        line = (
            f"Pegel {f.level_dbfs:6.1f} dBFS [{bar}] Grund {f.noise_floor_dbfs:6.1f} "
            f"f0 {f.f0_hz:4.0f} Hz  Harm {f.harmonic_ratio:4.2f}{mark(f.harmonic_ratio >= h.min_harmonic_ratio)} "
            f"Prom {f.prominence_db:4.1f}{mark(f.prominence_db >= h.min_peak_prominence_db)} {flag}"
        )
        if self.tty and not self.wav:
            sys.stdout.write("\r\033[K" + line)
            sys.stdout.flush()
        elif f.is_horn_like:
            print(line)

    def run(self) -> int:
        def handler(signum: int, _f: object) -> None:
            self.stop.set()

        signal.signal(signal.SIGINT, handler)
        a = self.cfg.audio
        src = create_source(a, self.wav)
        print(
            f"Mikrofon-Test: Gerät '{a.device if not self.wav else self.wav}', {a.sample_rate} Hz, "
            f"Block {a.block_size} ({a.block_size / a.sample_rate * 1000:.0f} ms). Beenden mit Strg+C."
        )
        print("Tipp: Erst 1–2 Minuten Grundgeräusch laufen lassen, dann hupen lassen. '*' = Schwelle erfüllt.\n")
        pipe = AudioPipeline(a, self._sink, self.stop, source=src, feature_hook=self._hook)
        pipe.run()
        self._clear_line()
        print()
        self.summary()
        return 0

    def summary(self) -> None:
        feats = list(self.features)
        if not feats:
            print("Keine Daten empfangen.")
            return
        h = self.cfg.audio.horn
        lv = np.array([f.level_dbfs for f in feats])
        hr = np.array([f.harmonic_ratio for f in feats])
        pr = np.array([f.prominence_db for f in feats])
        horn = np.array([f.is_horn_like for f in feats])
        bg = ~horn
        dur = len(feats) * self.cfg.audio.block_size / self.cfg.audio.sample_rate
        print(f"Auswertung über {dur:.0f} s ({len(feats)} Blöcke)")
        print(
            f"  Pegel           : Median {np.median(lv):6.1f} dBFS, 95 % {np.percentile(lv, 95):6.1f}, max {lv.max():6.1f}"
        )
        if lv.max() > -3:
            print("  !! Pegel nahe 0 dBFS – Übersteuerung. Aufnahmepegel mit 'alsamixer' (F4) senken.")
        if np.median(lv) < -70:
            print("  !! Sehr leises Signal – Mikrofon stumm? Aufnahmepegel mit 'alsamixer' (F4) erhöhen.")
        if bg.any():
            print(
                f"  Hintergrund     : Harmonischen-Anteil 99 % = {np.percentile(hr[bg], 99):.2f}, "
                f"Prominenz 99 % = {np.percentile(pr[bg], 99):.1f} dB"
            )
        horns = [e for e in self.events if isinstance(e, HornEvent)]
        rejected = [e for e in self.events if isinstance(e, RejectedToneEvent)]
        print(f"  Erkannt         : {len(horns)} Hupen, {len(rejected)} lange Töne verworfen")
        if horns:
            print(
                f"  Hupen           : Grundton {min(e.f0_hz for e in horns):.0f}–{max(e.f0_hz for e in horns):.0f} Hz, "
                f"Dauer {min(e.duration_s for e in horns):.2f}–{max(e.duration_s for e in horns):.2f} s"
            )
        if horn.any():
            print(
                f"  Hupen-Blöcke    : Harmonischen-Anteil min {hr[horn].min():.2f}, "
                f"Prominenz min {pr[horn].min():.1f} dB"
            )
        print(
            "\nAktuelle Schwellen: "
            f"min_harmonic_ratio = {h.min_harmonic_ratio}, min_peak_prominence_db = {h.min_peak_prominence_db}, "
            f"min_level_above_floor_db = {h.min_level_above_floor_db}"
        )
        if bg.any():
            sug_r = float(np.clip(np.percentile(hr[bg], 99) + 0.05, 0.2, 0.9))
            sug_p = float(np.clip(np.percentile(pr[bg], 99) + 3, 8, 35))
            print("Hinweis: Damit Hintergrundgeräusche sicher unter den Schwellen bleiben, wären mindestens")
            print(f"         min_harmonic_ratio ≈ {sug_r:.2f} und min_peak_prominence_db ≈ {sug_p:.0f} sinnvoll.")
            print("         Die Werte echter Hupen (oben) müssen darüber liegen. Bei Konflikt: Mikrofon")
            print("         näher an die Straße oder Windschutz verwenden.")
