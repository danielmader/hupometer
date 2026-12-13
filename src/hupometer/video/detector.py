"""Bildvorverarbeitung und Bewegungserkennung (Hintergrundsubtraktion)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np

from ..config import DetectorConfig, VideoConfig
from .geometry import to_pixels


@dataclass(frozen=True)
class Detection:
    x: int
    y: int
    w: int
    h: int
    area: float  # Konturfläche in Pixeln (beim Erkennungsmodell: Rahmenfläche)
    #: Klasse aus dem Erkennungsmodell (Name aus video.classify); bei Bewegung
    #: leer, mit ``hybrid`` die des Modellrahmens, der sich mit ihr deckt
    label: str = ""

    @property
    def centroid(self) -> np.ndarray:
        return np.array([self.x + self.w / 2.0, self.y + self.h / 2.0])

    @property
    def ground_point(self) -> np.ndarray:
        """Mitte der Unterkante – näherungsweise Aufstandspunkt auf der Straße."""
        return np.array([self.x + self.w / 2.0, float(self.y + self.h)])

    @property
    def bottom_left(self) -> np.ndarray:
        return np.array([float(self.x), float(self.y + self.h)])

    @property
    def bottom_right(self) -> np.ndarray:
        return np.array([float(self.x + self.w), float(self.y + self.h)])


class Preprocessor:
    """Drehen, Spiegeln, Zuschneiden, Verkleinern – liefert das Bild in
    Verarbeitungsauflösung."""

    def __init__(self, cfg: VideoConfig):
        self.cfg = cfg
        self.size: Optional[tuple[int, int]] = None  # (Breite, Höhe)

    def __call__(self, image: np.ndarray) -> np.ndarray:
        import cv2

        c = self.cfg
        if c.rotate == 90:
            image = cv2.rotate(image, cv2.ROTATE_90_CLOCKWISE)
        elif c.rotate == 180:
            image = cv2.rotate(image, cv2.ROTATE_180)
        elif c.rotate == 270:
            image = cv2.rotate(image, cv2.ROTATE_90_COUNTERCLOCKWISE)
        if c.flip_horizontal and c.flip_vertical:
            image = cv2.flip(image, -1)
        elif c.flip_horizontal:
            image = cv2.flip(image, 1)
        elif c.flip_vertical:
            image = cv2.flip(image, 0)
        h, w = image.shape[:2]
        k = c.crop
        if k.top or k.bottom or k.left or k.right:
            image = image[round(k.top * h) : h - round(k.bottom * h), round(k.left * w) : w - round(k.right * w)]
            h, w = image.shape[:2]
        if w != c.process_width:
            new_h = max(1, round(h * c.process_width / w))
            image = cv2.resize(image, (c.process_width, new_h), interpolation=cv2.INTER_AREA)
        self.size = (image.shape[1], image.shape[0])
        return image


def blobs(mask: np.ndarray, min_area: float, max_area: float = 0.0) -> list[Detection]:
    """Zusammenhängende Flächen der Bewegungsmaske mit min_area <= Fläche
    (<= max_area, wenn max_area > 0)."""
    import cv2

    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    detections: list[Detection] = []
    for cnt in contours:
        area = cv2.contourArea(cnt)
        if area < min_area or (max_area and area > max_area):
            continue
        x, y, w, h = cv2.boundingRect(cnt)
        detections.append(Detection(x, y, w, h, float(area)))
    return detections


class MotionDetector:
    """Findet bewegte Objekte per MOG2-Hintergrundmodell."""

    def __init__(self, cfg: DetectorConfig, roi_polygon: list[list[float]]):
        import cv2

        self.cfg = cfg
        self.roi_polygon = roi_polygon
        self.subtractor = cv2.createBackgroundSubtractorMOG2(
            history=cfg.history, varThreshold=cfg.var_threshold, detectShadows=cfg.detect_shadows
        )
        k = cfg.morph_kernel
        self.kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
        self._roi_mask: Optional[np.ndarray] = None
        self._roi_size: Optional[tuple[int, int]] = None
        self.frames_seen = 0
        self.last_mask: Optional[np.ndarray] = None

    def roi_mask(self, width: int, height: int) -> Optional[np.ndarray]:
        import cv2

        if not self.roi_polygon:
            return None
        if self._roi_size != (width, height):
            mask = np.zeros((height, width), dtype=np.uint8)
            pts = to_pixels(self.roi_polygon, width, height).round().astype(np.int32)
            cv2.fillPoly(mask, [pts], 255)
            self._roi_mask = mask
            self._roi_size = (width, height)
        return self._roi_mask

    @property
    def warming_up(self) -> bool:
        return self.frames_seen < self.cfg.warmup_frames

    def detect(self, image: np.ndarray) -> list[Detection]:
        import cv2

        c = self.cfg
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        if c.blur_kernel > 1:
            gray = cv2.GaussianBlur(gray, (c.blur_kernel, c.blur_kernel), 0)
        fg = self.subtractor.apply(gray, learningRate=c.learning_rate)
        self.frames_seen += 1
        # Schatten (Wert 127) verwerfen, nur sicheren Vordergrund (255) behalten
        _, fg = cv2.threshold(fg, 200, 255, cv2.THRESH_BINARY)
        roi = self.roi_mask(image.shape[1], image.shape[0])
        if roi is not None:
            fg = cv2.bitwise_and(fg, roi)
        fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, self.kernel)
        fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, self.kernel)
        if c.dilate_iterations > 0:
            fg = cv2.dilate(fg, self.kernel, iterations=c.dilate_iterations)
        self.last_mask = fg
        if self.warming_up:
            return []
        return blobs(fg, c.min_area_px, c.max_area_px)

    def fully_visible(self, det: Detection, width: int, height: int, margin: int = 3) -> bool:
        """True, wenn das Objekt weder am Bildrand noch am Rand des
        Auswertebereichs abgeschnitten ist. Nur solche Beobachtungen gehen in
        Geschwindigkeit und Größe ein, weil abgeschnittene Objekte den
        Bodenpunkt verfälschen."""
        if det.x <= margin or det.y <= margin:
            return False
        if det.x + det.w >= width - margin or det.y + det.h >= height - margin:
            return False
        roi = self.roi_mask(width, height)
        if roi is None:
            return True
        yb = min(height - 1, det.y + det.h - 1)
        y_below = min(height - 1, det.y + det.h - 1 + margin)
        xl = det.x - margin
        xr = det.x + det.w - 1 + margin
        xc = det.x + det.w // 2
        return bool(roi[yb, xl] and roi[yb, xr] and roi[y_below, xc])
