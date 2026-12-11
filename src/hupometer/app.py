"""Orchestrierung des Dauerbetriebs: Threads starten, Statistik schreiben,
sauber herunterfahren."""

from __future__ import annotations

import logging
import signal
import threading
import time
from typing import Optional
from zoneinfo import ZoneInfo

from .config import Config
from .stats.aggregator import Aggregator
from .stats.store import StatsStore

log = logging.getLogger(__name__)


class Application:
    def __init__(
        self,
        cfg: Config,
        video_file: Optional[str] = None,
        audio_file: Optional[str] = None,
        database: Optional[str] = None,
    ):
        self.cfg = cfg
        self.stop = threading.Event()
        self.aggregator = Aggregator(cfg.storage, ZoneInfo(cfg.site.timezone))
        self.store = StatsStore(database or cfg.storage.database, cfg.site.name, cfg.storage.interval_minutes)
        self.video = None
        self.audio = None
        self.threads: list[threading.Thread] = []
        self.offline = bool(video_file or audio_file)

        if cfg.video.enabled and (video_file or not audio_file):
            from .video.pipeline import VideoPipeline
            from .video.source import OpenCVSource

            source = None
            if video_file:
                from dataclasses import replace

                source = OpenCVSource(replace(cfg.video, source=video_file, backend="opencv"))
            self.video = VideoPipeline(cfg.video, self.aggregator.add, self.stop, source=source)

        if cfg.audio.enabled and (audio_file or not video_file):
            from .audio.pipeline import AudioPipeline
            from .audio.source import create_source

            self.audio = AudioPipeline(
                cfg.audio, self.aggregator.add, self.stop, source=create_source(cfg.audio, audio_file)
            )

        if self.video is None and self.audio is None:
            raise RuntimeError("Weder Video noch Audio aktiviert – nichts zu tun.")

    # ----------------------------------------------------------------- Ablauf

    def _install_signal_handlers(self) -> None:
        def handler(signum: int, _frame: object) -> None:
            log.info("Signal %s empfangen – beende …", signal.Signals(signum).name)
            self.stop.set()

        signal.signal(signal.SIGTERM, handler)
        signal.signal(signal.SIGINT, handler)

    def run(self) -> None:
        self._install_signal_handlers()
        log.info("Start: Standort '%s', Datenbank %s", self.cfg.site.name, self.store.path)
        for name, pipe in (("video", self.video), ("audio", self.audio)):
            if pipe is not None:
                th = threading.Thread(target=pipe.run, name=name, daemon=True)
                th.start()
                self.threads.append(th)

        flush_every = self.cfg.storage.flush_seconds
        status_every = self.cfg.logging.status_interval_s
        next_flush = time.monotonic() + flush_every
        next_status = time.monotonic() + status_every if status_every > 0 else float("inf")
        try:
            while not self.stop.is_set():
                self.stop.wait(1.0)
                now = time.monotonic()
                if now >= next_flush:
                    self.flush()
                    next_flush = now + flush_every
                if now >= next_status:
                    self.log_status()
                    next_status = now + status_every
                if self.offline and self._pipelines_finished():
                    log.info("Dateiende erreicht.")
                    break
        finally:
            self.shutdown()

    def _pipelines_finished(self) -> bool:
        pipes = [p for p in (self.video, self.audio) if p is not None]
        return all(p.finished.is_set() for p in pipes)

    def flush(self) -> None:
        try:
            self.store.write(self.aggregator.drain())
        except Exception:  # noqa: BLE001 – Daten nicht verlieren, weiterlaufen
            log.exception("Schreiben der Statistik fehlgeschlagen")

    def log_status(self) -> None:
        parts = [p.status() for p in (self.video, self.audio) if p is not None]
        log.info(" | ".join(parts))

    def shutdown(self) -> None:
        self.stop.set()
        for th in self.threads:
            th.join(timeout=10)
            if th.is_alive():
                log.warning("Thread %s reagiert nicht", th.name)
        self.flush()
        self.log_status()
        self.store.close()
        log.info("Beendet.")
