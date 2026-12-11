"""Audio-Pipeline: Quelle → Hupendetektor → Ereignisse (eigener Thread)."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Optional

from ..config import AudioConfig
from ..events import OperationTick
from .horn import BlockFeatures, HornDetector
from .source import AudioSource, AudioSourceError, create_source

log = logging.getLogger(__name__)

EventSink = Callable[[object], None]
FeatureHook = Callable[[BlockFeatures], None]

TICK_INTERVAL_S = 10.0
RECONNECT_DELAY_S = 5.0


class AudioPipeline:
    def __init__(
        self,
        cfg: AudioConfig,
        sink: EventSink,
        stop: threading.Event,
        source: Optional[AudioSource] = None,
        feature_hook: Optional[FeatureHook] = None,
    ):
        self.cfg = cfg
        self.sink = sink
        self.stop = stop
        self.source = source or create_source(cfg)
        self.feature_hook = feature_hook
        self.detector = HornDetector(cfg.horn, cfg.sample_rate, cfg.block_size, cfg.calibration_offset_db)
        self.block_s = cfg.block_size / cfg.sample_rate
        self.horns_total = 0
        self.rejected_total = 0
        self._tick_seconds = 0.0
        self.finished = threading.Event()

    def run(self) -> None:
        try:
            while not self.stop.is_set():
                try:
                    with self.source:
                        if self._loop():
                            break
                except AudioSourceError as exc:
                    log.error("Audiofehler: %s – neuer Versuch in %.0f s", exc, RECONNECT_DELAY_S)
                    self._emit_tick(force=True)
                    self.stop.wait(RECONNECT_DELAY_S)
        finally:
            for ev in self.detector.flush():
                self._emit(ev)
            self._emit_tick(force=True)
            self.finished.set()

    def _loop(self) -> bool:
        t_file = time.time()
        while not self.stop.is_set():
            block = self.source.read_block()
            if block is None:
                return True
            if self.source.is_file:
                t = t_file
                t_file += self.block_s
            else:
                t = time.time() - self.block_s  # Beginn des gerade gelesenen Blocks
            for ev in self.detector.process(block, t):
                self._emit(ev)
            if self.feature_hook is not None and self.detector.last is not None:
                self.feature_hook(self.detector.last)
            self._tick_seconds += self.block_s
            self._emit_tick()
        return False

    def _emit(self, ev: object) -> None:
        from ..events import HornEvent, RejectedToneEvent

        if isinstance(ev, HornEvent):
            self.horns_total += 1
            log.debug("Hupe: %.2f s, %.0f dBFS, f0 %.0f Hz", ev.duration_s, ev.level_dbfs, ev.f0_hz)
        elif isinstance(ev, RejectedToneEvent):
            self.rejected_total += 1
            log.debug("Langes tonales Geräusch verworfen: %.1f s", ev.duration_s)
        self.sink(ev)

    def _emit_tick(self, force: bool = False) -> None:
        if self._tick_seconds <= 0:
            return
        if force or self._tick_seconds >= TICK_INTERVAL_S:
            self.sink(OperationTick(time.time(), "audio", self._tick_seconds))
            self._tick_seconds = 0.0

    def status(self) -> str:
        return (
            f"Audio: Grundgeräusch {self.detector.noise_floor:.0f} dBFS, "
            f"Hupen {self.horns_total}, verworfen {self.rejected_total}"
        )
