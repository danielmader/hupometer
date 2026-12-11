"""Synthetische Testdaten: Straßenvideo mit Fahrzeugen bekannter Geschwindigkeit
und Hupsignale. Keine echten Aufnahmen nötig."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

# Kalibrierung der Testszene (Verarbeitungsauflösung 320 x 240):
# Referenzrechteck 20 m x 4 m ↔ Bildbereich x 32…288 px, y 120…216 px
IMAGE_POINTS = [[0.1, 0.5], [0.9, 0.5], [0.9, 0.9], [0.1, 0.9]]
WORLD_POINTS = [[0.0, 4.0], [20.0, 4.0], [20.0, 0.0], [0.0, 0.0]]
PX_PER_M_PROC = 256 / 20  # 12.8 px/m bei 320 px Breite
SCALE = 2  # Video wird in 640 x 480 erzeugt


@dataclass
class Car:
    start_frame: int
    speed_kmh: float
    length_m: float
    direction: int  # +1 = nach rechts, -1 = nach links
    lane_y_m: float  # Abstand der Unterkante vom unteren Referenzrand (m)
    height_m: float = 1.5
    gray: int = 40


def world_to_px(x_m: float, y_m: float) -> tuple[float, float]:
    """Welt (m) → Pixel im 640x480-Video (Seitenansicht, affin)."""
    px = (32 + x_m * PX_PER_M_PROC) * SCALE
    py = (216 - y_m * (96 / 4)) * SCALE
    return px, py


def make_video(path: Path, cars: list[Car], n_frames: int, fps: float = 15.0, seed: int = 1) -> Path:
    import cv2

    rng = np.random.default_rng(seed)
    w, h = 640, 480
    bg = np.full((h, w, 3), 150, np.uint8)
    bg[: h // 3] = (200, 180, 160)  # "Himmel"
    cv2.rectangle(bg, (0, 220), (w, 460), (110, 110, 110), -1)  # Fahrbahn
    for x in range(0, w, 60):
        cv2.line(bg, (x, 340), (x + 30, 340), (230, 230, 230), 3)  # Mittellinie
    bg = cv2.GaussianBlur(bg, (5, 5), 0)
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), fps, (w, h))
    assert writer.isOpened(), "VideoWriter nicht verfügbar"
    for i in range(n_frames):
        frame = bg.copy()
        t = i / fps
        for car in cars:
            tc = t - car.start_frame / fps
            if tc < 0:
                continue
            v = car.speed_kmh / 3.6
            # Start außerhalb des Bildes (−8 m bzw. 28 m)
            x_rear = (-8 + v * tc) if car.direction > 0 else (28 - v * tc)
            x0, x1 = (x_rear, x_rear + car.length_m) if car.direction > 0 else (x_rear - car.length_m, x_rear)
            p0 = world_to_px(x0, car.lane_y_m)
            p1 = world_to_px(x1, car.lane_y_m)
            top = p0[1] - car.height_m * PX_PER_M_PROC * SCALE
            cv2.rectangle(frame, (int(p0[0]), int(top)), (int(p1[0]), int(p0[1])), (car.gray,) * 3, -1)
            cv2.rectangle(frame, (int(p0[0]) + 6, int(top) + 6), (int(p1[0]) - 6, int(top) + 20), (200, 220, 240), -1)
        noise = rng.normal(0, 3, frame.shape)
        frame = np.clip(frame + noise, 0, 255).astype(np.uint8)
        writer.write(frame)
    writer.release()
    return path


def horn_signal(sr: int, duration: float, f0: float = 420.0, amp: float = 0.3) -> np.ndarray:
    """Hupenähnlich: Grundton + abfallende Harmonische, leichtes Vibrato."""
    t = np.arange(int(sr * duration)) / sr
    f = f0 * (1 + 0.003 * np.sin(2 * np.pi * 6 * t))
    phase = 2 * np.pi * np.cumsum(f) / sr
    sig = sum((1 / k) * np.sin(k * phase) for k in range(1, 7))
    env = np.minimum(1, np.minimum(t / 0.02, (duration - t) / 0.02))
    return (amp * sig / np.max(np.abs(sig)) * env).astype(np.float32)


def traffic_noise(sr: int, duration: float, level: float = 0.02, seed: int = 0) -> np.ndarray:
    """Rosa-ähnliches Rauschen (tieffrequent betont) als Verkehrsgeräusch."""
    rng = np.random.default_rng(seed)
    n = int(sr * duration)
    white = rng.normal(0, 1, n)
    spec = np.fft.rfft(white)
    f = np.fft.rfftfreq(n, 1 / sr)
    spec /= np.sqrt(np.maximum(f, 20))
    x = np.fft.irfft(spec, n)
    return (level * x / np.std(x)).astype(np.float32)


def make_night_video(path: Path, cars: list[Car], n_frames: int, fps: float = 15.0, seed: int = 1) -> Path:
    """Nachtszene: dunkle Straße, Fahrzeuge kaum sichtbar, aber mit hellem
    Scheinwerfer vorn, rotem Rücklicht hinten und einem Lichtkegel, der dem
    Fahrzeug mit 3 m Abstand 12 m weit vorausläuft (bewegt, aber nicht gesättigt)."""
    import cv2

    rng = np.random.default_rng(seed)
    w, h = 640, 480
    bg = np.full((h, w, 3), 12, np.uint8)
    cv2.rectangle(bg, (0, 220), (w, 460), (25, 25, 25), -1)  # Fahrbahn
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), fps, (w, h))
    assert writer.isOpened(), "VideoWriter nicht verfügbar"
    for i in range(n_frames):
        frame = bg.copy()
        light = np.zeros_like(frame)
        t = i / fps
        for car in cars:
            tc = t - car.start_frame / fps
            if tc < 0:
                continue
            v = car.speed_kmh / 3.6
            x_rear = (-8 + v * tc) if car.direction > 0 else (28 - v * tc)
            x0, x1 = (x_rear, x_rear + car.length_m) if car.direction > 0 else (x_rear - car.length_m, x_rear)
            front, rear = (x1, x0) if car.direction > 0 else (x0, x1)
            p0, p1 = world_to_px(x0, car.lane_y_m), world_to_px(x1, car.lane_y_m)
            top = p0[1] - car.height_m * PX_PER_M_PROC * SCALE
            cv2.rectangle(frame, (int(p0[0]), int(top)), (int(p1[0]), int(p0[1])), (28, 28, 28), -1)
            # Lichtkegel vor dem Fahrzeug auf der Fahrbahn
            c0 = world_to_px(front + 3.0 * car.direction, car.lane_y_m + 1.0)
            c1 = world_to_px(front + 15.0 * car.direction, car.lane_y_m - 0.3)
            cv2.rectangle(light, (int(c0[0]), int(c0[1])), (int(c1[0]), int(c1[1])), (45, 50, 55), -1)
            fx, fy = world_to_px(front, car.lane_y_m + 0.5)
            rx, ry = world_to_px(rear, car.lane_y_m + 0.5)
            cv2.circle(frame, (int(fx), int(fy)), 6, (255, 255, 255), -1)
            cv2.circle(frame, (int(rx), int(ry)), 5, (0, 0, 255), -1)
        light = cv2.GaussianBlur(light, (31, 31), 0)
        frame = cv2.add(frame, light)
        noise = rng.normal(0, 3, frame.shape)
        frame = np.clip(frame + noise, 0, 255).astype(np.uint8)
        writer.write(frame)
    writer.release()
    return path
