"""Video-Pipeline: Quelle → Vorverarbeitung → Erkennung → Tracking → Ereignisse.

Läuft in einem eigenen Thread. Bilder verlassen diese Pipeline nie –
außer an einen explizit übergebenen ``frame_hook`` (nur Kamera-Vorschau).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Optional

import numpy as np

from ..config import DETECTOR_METHODS, VideoConfig, check_model_classes, uses_model
from ..events import OperationTick
from .counter import VehicleCounter
from .detector import Detection, MotionDetector, Preprocessor
from .geometry import in_view
from .model import ModelDetector, label_by_model
from .night import LightDetector, NightSwitch
from .source import Frame, VideoSource, VideoSourceError, create_source

log = logging.getLogger(__name__)

EventSink = Callable[[object], None]
FrameHook = Callable[[np.ndarray, list[Detection], "VideoPipeline"], None]

#: Abstand der Betriebsdaten-Meldungen (Sekunden Videozeit)
TICK_INTERVAL_S = 10.0
#: Größere Lücken zwischen zwei Bildern zählen nicht als ausgewertete Zeit
MAX_GAP_S = 2.0


@dataclass(frozen=True)
class MethodStats:
    """Was eine Erkennung gezählt hat, solange sie eingeschaltet war."""

    method: str
    seconds: float
    totals: dict[str, int]


class VideoPipeline:
    def __init__(
        self,
        cfg: VideoConfig,
        sink: EventSink,
        stop: threading.Event,
        source: Optional[VideoSource] = None,
        frame_hook: Optional[FrameHook] = None,
        pace_files: bool = False,
    ):
        # Ab dem Zuschnitt rechnet alles im zugeschnittenen Bild
        self.cfg = in_view(cfg)
        self.sink = sink
        self.stop = stop
        self.source = source or create_source(cfg)
        self.frame_hook = frame_hook
        self.pace_files = pace_files  # Videodateien in Echtzeit abspielen (Vorschau)
        self.pre = Preprocessor(cfg)
        # Die Bewegungserkennung läuft immer mit: Nachts braucht der
        # Lichtdetektor ihre Maske, und ihr Hintergrund muss dann gelernt sein.
        self.detector = MotionDetector(self.cfg.detector, self.cfg.roi.polygon)
        self.method = self.cfg.detector.method
        self.model = ModelDetector(self.cfg.model, self.cfg.roi.polygon) if uses_model(self.method) else None
        #: Rahmen des Modells im letzten Bild (für die Rohdaten der Kalibrierung)
        self.model_detections: list[Detection] = []
        self.night = NightSwitch(cfg.night)
        self.lights = LightDetector(cfg.night)
        # je Erkennung ein Zähler, damit die Vorschau umschalten kann, ohne
        # dass sich die Zählungen mischen
        self.counters: dict[str, VehicleCounter] = {}
        self._seconds: dict[str, float] = {}
        self._size: Optional[tuple[int, int]] = None
        self._active: Optional[str] = None  # Erkennung des letzten Bildes
        self._night = False  # für die Meldung beim Wechsel, unabhängig vom Zähler
        self._wall_offset: Optional[float] = None
        self._last_t: Optional[float] = None
        self._tick_seconds = 0.0
        self._tick_frames = 0
        self.fps = 0.0
        self._dt_avg = 0.0
        self.frames_total = 0
        self.finished = threading.Event()

    # ----------------------------------------------------------------- Thread

    def run(self) -> None:
        """Hauptschleife inkl. Wiederverbindung bei Kamerafehlern."""
        try:
            while not self.stop.is_set():
                try:
                    with self.source:
                        if self._loop():
                            break  # Dateiende
                except VideoSourceError as exc:
                    log.error("Videofehler: %s – neuer Versuch in %.0f s", exc, self.cfg.reconnect_delay_s)
                    self._emit_tick(force=True)
                    self._last_t = None
                    self.stop.wait(self.cfg.reconnect_delay_s)
        finally:
            self._finish()
            self.finished.set()

    def _loop(self) -> bool:
        """Verarbeitet Bilder bis Stop (False) oder Dateiende (True)."""
        min_dt = 1.0 / self.cfg.max_fps if self.cfg.max_fps > 0 else 0.0
        next_due: Optional[float] = None
        pace_origin: Optional[tuple[float, float]] = None
        while not self.stop.is_set():
            frame = self.source.read()
            if frame is None:
                return True
            if self.pace_files and self.source.is_file:
                if pace_origin is None:
                    pace_origin = (time.monotonic(), frame.t)
                delay = pace_origin[0] + (frame.t - pace_origin[1]) - time.monotonic()
                if delay > 0:
                    self.stop.wait(delay)
            if min_dt > 0:
                # Takt mit festem Raster: bei 15 fps Kamera und max_fps 12 werden
                # im Mittel 12 Bilder/s verarbeitet (nicht nur jedes zweite).
                if next_due is not None and frame.t < next_due:
                    continue  # Bild verwerfen, um die CPU-Last zu begrenzen
                next_due = frame.t + min_dt if next_due is None or frame.t > next_due + min_dt else next_due + min_dt
            self.process_frame(frame)
        return False

    # ------------------------------------------------------------ Verarbeitung

    @property
    def last_t(self) -> Optional[float]:
        """Zeitpunkt des zuletzt verarbeiteten Bildes (Sekunden der Quelle)."""
        return self._last_t

    def wall_clock(self, t: float) -> float:
        assert self._wall_offset is not None
        return self._wall_offset + t

    @property
    def counter(self) -> Optional[VehicleCounter]:
        """Zähler der eingeschalteten Erkennung (None vor dem ersten Bild)."""
        return self.counters.get(self.method)

    def set_method(self, method: str) -> None:
        """Schaltet die Erkennung um, ohne Neustart; das Hintergrundmodell
        bleibt gelernt. Lädt das Erkennungsmodell beim ersten Bedarf."""
        if method not in DETECTOR_METHODS:
            raise ValueError(f"Unbekannte Erkennung: {method!r}")
        if uses_model(method):
            check_model_classes(self.cfg)
            if self.model is None:
                self.model = ModelDetector(self.cfg.model, self.cfg.roi.polygon)
        self.method = method

    def method_stats(self) -> list[MethodStats]:
        """Je Erkennung, die schon gelaufen ist: Laufzeit und Zählungen."""
        # Kopien: läuft im Thread der Seite, während die Pipeline Zähler anlegt
        counters, seconds = list(self.counters.items()), dict(self._seconds)
        return [MethodStats(m, seconds.get(m, 0.0), dict(c.totals)) for m, c in counters]

    def process_frame(self, frame: Frame) -> None:
        image = self.pre(frame.image)
        h, w = image.shape[:2]
        method = self.method  # einmal je Bild: die Vorschau schaltet aus einem anderen Thread um
        if self._size != (w, h):
            self._size = (w, h)
            self._wall_offset = time.time() - frame.t
            self.counters.clear()
            self._seconds.clear()
            log.info("Verarbeitungsauflösung %dx%d", w, h)
        if self._active != method and self._active in self.counters:
            # Spuren der bisherigen Erkennung abschließen: Nach dem Zurückschalten
            # fänden sie sonst Fahrzeuge, die viel später kommen
            for ev in self.counters[self._active].finish():
                self.sink(ev)
        self._active = method
        counter = self.counters.get(method)
        if counter is None:
            counter = self.counters[method] = VehicleCounter(self.cfg, w, h, self.wall_clock)

        detections = self.detector.detect(image)
        self.model_detections = []
        if self._update_night_mode(counter, image, frame.t):
            if not self.detector.warming_up:
                assert self.detector.last_mask is not None
                detections = self.lights.detect(image, self.detector.last_mask)
        elif uses_model(method) and self.model is not None and not self.detector.warming_up:
            # erst nach der Lernphase, wie die Bewegungserkennung: So zählen
            # beide ab demselben Bild, und die Kalibrierung vergleicht fair
            self.model_detections = self.model.detect(image)
            detections = (
                self.model_detections if method == "model" else label_by_model(detections, self.model_detections)
            )
        complete = [self.detector.fully_visible(d, w, h) for d in detections]
        for ev in counter.process(detections, complete, frame.t):
            self.sink(ev)

        self._account(frame.t, method)
        if self.frame_hook is not None:
            self.frame_hook(image, detections, self)

    def _update_night_mode(self, counter: VehicleCounter, image: np.ndarray, t: float) -> bool:
        """Tag/Nacht nach der Helligkeit im Auswertebereich."""
        import cv2

        roi = self.detector.roi_mask(image.shape[1], image.shape[0])
        brightness = float(np.mean(cv2.mean(image, mask=roi)[:3]))
        night = self.night.update(brightness, t)
        if night != self._night:
            self._night = night
            log.info("Nachtmodus %s (Helligkeit %.0f)", "an" if night else "aus", brightness)
        for ev in counter.set_night_mode(night):
            self.sink(ev)
        return night

    def _account(self, t: float, method: str) -> None:
        self.frames_total += 1
        if self._last_t is not None:
            dt = t - self._last_t
            if 0 < dt < MAX_GAP_S:
                self._tick_seconds += dt
                self._seconds[method] = self._seconds.get(method, 0.0) + dt
                self._dt_avg = 0.95 * self._dt_avg + 0.05 * dt if self._dt_avg else dt
                self.fps = 1.0 / self._dt_avg
        self._last_t = t
        self._tick_frames += 1
        self._emit_tick()

    def _emit_tick(self, force: bool = False) -> None:
        if self._tick_frames == 0:
            return
        if force or self._tick_seconds >= TICK_INTERVAL_S:
            wall = (
                self.wall_clock(self._last_t)
                if self._last_t is not None and self._wall_offset is not None
                else time.time()
            )
            self.sink(OperationTick(wall, "video", self._tick_seconds, self._tick_frames))
            self._tick_seconds = 0.0
            self._tick_frames = 0

    def _finish(self) -> None:
        for counter in self.counters.values():
            for ev in counter.finish():
                self.sink(ev)
        self._emit_tick(force=True)

    # ------------------------------------------------------------------ Status

    def status(self) -> str:
        tracks = len(self.counter.tracker.tracks) if self.counter else 0
        totals = ", ".join(f"{k}={v}" for k, v in self.counter.totals.items()) if self.counter else "–"
        warm = " (lernt Hintergrund)" if self.detector.warming_up else ""
        night = ", Nachtmodus" if self.counter is not None and self.counter.night_mode else ""
        return f"Video: {self.fps:.1f} fps{night}, {tracks} Spuren aktiv, gezählt: {totals}{warm}"
