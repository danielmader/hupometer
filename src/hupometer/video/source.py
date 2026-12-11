"""Bildquellen: USB-Kamera/Datei/Stream (OpenCV) und Pi-Kameramodul (picamera2).

Jede Quelle liefert ``Frame``-Objekte mit Bild (BGR, uint8) und Zeitstempel
in Sekunden. Für Live-Quellen ist das ``time.monotonic()`` beim Abholen, für
Dateien die Position im Video – so stimmen Geschwindigkeiten auch bei der
Offline-Auswertung schneller oder langsamer als Echtzeit.
"""

from __future__ import annotations

import abc
import logging
import os
import time
from dataclasses import dataclass
from typing import Optional

import numpy as np

from ..config import VideoConfig

log = logging.getLogger(__name__)


class VideoSourceError(RuntimeError):
    pass


@dataclass
class Frame:
    image: np.ndarray
    t: float  # Sekunden (monoton)


class VideoSource(abc.ABC):
    #: True, wenn die Quelle eine Datei ist (kein Echtzeitbetrieb)
    is_file: bool = False

    @abc.abstractmethod
    def open(self) -> None: ...

    @abc.abstractmethod
    def read(self) -> Optional[Frame]:
        """Nächstes Bild oder None bei Dateiende. Wirft VideoSourceError
        bei Kamerafehlern."""

    @abc.abstractmethod
    def close(self) -> None: ...

    def describe(self) -> str:
        return self.__class__.__name__

    def __enter__(self) -> VideoSource:
        self.open()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def uses_v4l2(source: int | str) -> bool:
    """Kamera unter Linux: Nummer oder Gerätepfad, auch ``/dev/v4l/by-id/…``.
    Ausdrücklich V4L2, damit die Wahl nicht vom OpenCV-Build abhängt."""
    return isinstance(source, int) or str(source).startswith("/dev/")


class OpenCVSource(VideoSource):
    def __init__(self, cfg: VideoConfig):
        self.cfg = cfg
        self.cap = None
        src = cfg.source.strip()
        self.is_file = os.path.isfile(src)
        self._source: int | str = int(src) if src.isdigit() else src
        self._consecutive_failures = 0

    def describe(self) -> str:
        if self.cap is None:
            return f"OpenCV({self._source!r}, geschlossen)"
        import cv2

        w = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        h = int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        fps = self.cap.get(cv2.CAP_PROP_FPS)
        fourcc = int(self.cap.get(cv2.CAP_PROP_FOURCC))
        fcc = "".join(chr((fourcc >> 8 * i) & 0xFF) for i in range(4)) if fourcc else "?"
        return f"OpenCV({self._source!r}) {w}x{h} @ {fps:.1f} fps, Format {fcc}"

    def open(self) -> None:
        import cv2

        if self.is_file:
            cap = cv2.VideoCapture(self._source)
        elif uses_v4l2(self._source):
            cap = cv2.VideoCapture(self._source, cv2.CAP_V4L2)
        else:
            cap = cv2.VideoCapture(self._source)
        if not cap.isOpened():
            raise VideoSourceError(f"Videoquelle {self._source!r} lässt sich nicht öffnen")
        if not self.is_file:
            c = self.cfg
            if c.fourcc:
                cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*c.fourcc))
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, c.capture_width)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, c.capture_height)
            cap.set(cv2.CAP_PROP_FPS, c.capture_fps)
            # Kleiner Puffer: lieber aktuelles Bild als veraltete Warteschlange
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        self.cap = cap
        log.info("Videoquelle geöffnet: %s", self.describe())

    def read(self) -> Optional[Frame]:
        import cv2

        if self.cap is None:
            raise VideoSourceError("Quelle nicht geöffnet")
        while True:
            ok, image = self.cap.read()
            if ok and image is not None:
                break
            if self.is_file:
                return None
            self._consecutive_failures += 1
            if self._consecutive_failures >= 10:
                raise VideoSourceError("Kamera liefert keine Bilder mehr")
            time.sleep(0.05)
        self._consecutive_failures = 0
        if self.is_file:
            t = self.cap.get(cv2.CAP_PROP_POS_MSEC) / 1000.0
        else:
            t = time.monotonic()
        return Frame(image=image, t=t)

    def close(self) -> None:
        if self.cap is not None:
            self.cap.release()
            self.cap = None


class Picamera2Source(VideoSource):
    """Raspberry-Pi-Kameramodul über libcamera/picamera2."""

    def __init__(self, cfg: VideoConfig):
        self.cfg = cfg
        self.cam = None

    def open(self) -> None:
        try:
            from picamera2 import Picamera2  # type: ignore[import-not-found]
        except ImportError as exc:
            raise VideoSourceError(
                "picamera2 nicht verfügbar – 'sudo apt install python3-picamera2' und "
                "venv mit --system-site-packages anlegen"
            ) from exc
        c = self.cfg
        cam = Picamera2()
        # "RGB888" liefert bei picamera2 Pixel in BGR-Reihenfolge – passend für OpenCV.
        conf = cam.create_video_configuration(
            main={"size": (c.capture_width, c.capture_height), "format": "RGB888"},
            controls={"FrameRate": float(c.capture_fps)},
            buffer_count=2,
        )
        cam.configure(conf)
        cam.start()
        self.cam = cam
        log.info("Pi-Kamera geöffnet: %dx%d @ %.1f fps", c.capture_width, c.capture_height, c.capture_fps)

    def read(self) -> Optional[Frame]:
        if self.cam is None:
            raise VideoSourceError("Quelle nicht geöffnet")
        try:
            image = self.cam.capture_array("main")
        except Exception as exc:  # noqa: BLE001
            raise VideoSourceError(f"Pi-Kamera: {exc}") from exc
        return Frame(image=image, t=time.monotonic())

    def close(self) -> None:
        if self.cam is not None:
            try:
                self.cam.stop()
                self.cam.close()
            finally:
                self.cam = None


def create_source(cfg: VideoConfig) -> VideoSource:
    if cfg.backend == "picamera2":
        return Picamera2Source(cfg)
    return OpenCVSource(cfg)
