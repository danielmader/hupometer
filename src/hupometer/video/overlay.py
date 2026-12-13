"""Einblendungen für die Kamera-Vorschau (nur Justage, nichts wird gespeichert).

Gezeichnet wird auf einer vergrößerten Kopie (ca. 640 px breit), damit
Beschriftungen lesbar sind; alle Koordinaten werden entsprechend skaliert.
"""

from __future__ import annotations

import numpy as np

from ..config import DETECTOR_METHODS
from .detector import Detection
from .geometry import to_pixels

YELLOW = (0, 220, 255)
RED = (40, 40, 230)
GREEN = (60, 200, 60)
CYAN = (230, 200, 0)
WHITE = (255, 255, 255)
MAGENTA = (220, 60, 220)

DISPLAY_WIDTH = 640
#: Schriftgröße der Beschriftungen (OpenCV-Maßstab auf dem 640-px-Bild)
TEXT_SCALE = 0.5


class _Canvas:
    def __init__(self, image: np.ndarray):
        import cv2

        h, w = image.shape[:2]
        self.s = max(1, DISPLAY_WIDTH // w)
        if self.s > 1:
            self.img = cv2.resize(image, (w * self.s, h * self.s), interpolation=cv2.INTER_LINEAR)
        else:
            self.img = image.copy()

    def p(self, pt) -> tuple[int, int]:  # noqa: ANN001
        a = np.asarray(pt, dtype=np.float64) * self.s
        return int(round(a[0])), int(round(a[1]))

    def pts(self, arr) -> np.ndarray:  # noqa: ANN001
        return (np.asarray(arr, dtype=np.float64) * self.s).round().astype(np.int32)

    def text(self, text: str, org: tuple[int, int], color=WHITE) -> None:  # noqa: ANN001
        """Beschriftung auf abgedunkeltem Feld, damit sie auf jedem Hintergrund
        und nach der JPEG-Kompression lesbar bleibt; bleibt im Bild."""
        import cv2

        font, pad = cv2.FONT_HERSHEY_SIMPLEX, 3
        (tw, th), base = cv2.getTextSize(text, font, TEXT_SCALE, 1)
        h, w = self.img.shape[:2]
        x = min(max(org[0], pad), max(pad, w - tw - pad))
        y = min(max(org[1], th + pad), h - base - pad)
        box = self.img[max(y - th - pad, 0) : y + base + pad, max(x - pad, 0) : x + tw + pad]
        np.floor_divide(box, 3, out=box)
        cv2.putText(self.img, text, (x, y), font, TEXT_SCALE, color, 1, cv2.LINE_AA)


def draw_overlay(image: np.ndarray, detections: list[Detection], pipeline) -> np.ndarray:  # noqa: ANN001
    import cv2

    cfg = pipeline.cfg
    h, w = image.shape[:2]
    cv = _Canvas(image)
    out = cv.img

    # Auswertebereich
    if cfg.roi.polygon:
        cv2.polylines(out, [cv.pts(to_pixels(cfg.roi.polygon, w, h))], True, YELLOW, 1, cv2.LINE_AA)

    counter = pipeline.counter
    if counter is not None and counter.ground is not None:
        _draw_ground_grid(cv, counter.ground, cfg)

    # Zähllinie mit Richtungspfeilen
    a, b = to_pixels(cfg.counting.line, w, h)
    cv2.line(out, cv.p(a), cv.p(b), RED, 2, cv2.LINE_AA)
    mid = (a + b) / 2
    d = b - a
    d_unit = d / (np.linalg.norm(d) + 1e-9)
    normal = np.array([d_unit[1], -d_unit[0]]) * 14
    names = cfg.counting.direction_names
    # Richtung 0: von der positiven Seite (−normal) zur negativen (+normal)
    for idx, sign in ((0, 1), (1, -1)):
        start = mid - sign * normal + d_unit * (8 if idx == 0 else -8)
        end = start + sign * 2 * normal
        cv2.arrowedLine(out, cv.p(start), cv.p(end), RED, 2, cv2.LINE_AA, tipLength=0.3)
        org = cv.p(end + sign * normal * 0.3)
        if sign < 0:  # Beschriftung links vom Pfeil: Textbreite berücksichtigen
            (tw, _), _ = cv2.getTextSize(names[idx], cv2.FONT_HERSHEY_SIMPLEX, TEXT_SCALE, 1)
            org = (org[0] - tw, org[1])
        cv.text(names[idx], (org[0], org[1] + 4), RED)

    # Detektionen und Spuren
    for det in detections:
        color = GREEN if pipeline.detector.fully_visible(det, w, h) else MAGENTA
        cv2.rectangle(out, cv.p((det.x, det.y)), cv.p((det.x + det.w, det.y + det.h)), color, 1)
    if counter is not None:
        unit = "m" if counter.ground is not None and cfg.classify.mode == "length_m" else "px"
        for tr in counter.tracker.tracks.values():
            if tr.missed:
                continue
            pts = cv.pts([o.det.centroid for o in tr.observations[-20:]])
            if len(pts) > 1:
                cv2.polylines(out, [pts], False, CYAN, 2, cv2.LINE_AA)
            label = f"#{tr.id}"
            v = counter.live_speed(tr)
            if v is not None:
                label += f" {v:.0f} km/h"
            size = counter.estimate_size(tr.observations)
            label += f" {counter.track_class(tr, size)} ({size:.1f} {unit})"
            x, y = cv.p((tr.last.det.x, tr.last.det.y))
            cv.text(label, (x, max(14, y - 5)), CYAN)

    # Kopfzeile
    info = f"{DETECTOR_METHODS[pipeline.method]}  {pipeline.fps:4.1f} fps"
    if counter is not None and counter.night_mode:
        info += "  Nacht"
    if pipeline.detector.warming_up:  # auch das Modell wartet die Lernphase ab
        info += "  lerne Hintergrund ..."
    if counter is not None:
        info += "  |  " + "   ".join(f"{k}: {v}" for k, v in counter.totals.items())
    cv.text(info, (6, 18), WHITE)
    return out


def _draw_ground_grid(cv: _Canvas, ground, cfg) -> None:  # noqa: ANN001
    import cv2

    img = cv.img
    world = np.asarray(cfg.speed.world_points, dtype=np.float64)
    axis = ground.axis
    perp = np.array([-axis[1], axis[0]])
    s = world @ axis
    q = world @ perp
    s_min, s_max = np.floor(s.min()) - 5, np.ceil(s.max()) + 5
    q_min, q_max = np.floor(q.min()), np.ceil(q.max())
    h, w = img.shape[:2]

    def seg(p1: np.ndarray, p2: np.ndarray, thick: int) -> None:
        pts = ground.to_image(np.linspace(p1, p2, 20)) * cv.s
        ok = np.all(np.isfinite(pts), axis=1) & (np.abs(pts) < 4 * max(w, h)).all(axis=1)
        pts = pts[ok].round().astype(np.int32)
        if len(pts) > 1:
            cv2.polylines(img, [pts], False, GREEN, thick, cv2.LINE_AA)

    for sv in np.arange(s_min, s_max + 0.5, 1.0):
        seg(sv * axis + q_min * perp, sv * axis + q_max * perp, 2 if int(round(sv)) % 5 == 0 else 1)
    for qv in (q_min, q_max):
        seg(s_min * axis + qv * perp, s_max * axis + qv * perp, 1)
    for i, p in enumerate(ground.to_image(world)):
        if np.all(np.isfinite(p)):
            c = cv.p(p)
            cv2.circle(img, c, 4, YELLOW, -1)
            cv.text(f"P{i + 1}", (c[0] + 6, c[1] - 6), YELLOW)
