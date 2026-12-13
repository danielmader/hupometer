"""Erkennungsmodell YOLOX-nano über OpenCV DNN (für Pi 4/5 oder PC).

YOLOX (Megvii) steht unter Apache-2.0. Das Modell liegt nicht im Paket; es
wird mit ``hupometer model-download`` von der YOLOX-Release-Seite geladen und
an der Prüfsumme erkannt. Wie die Bewegungserkennung sieht das Modell jedes
Bild nur im Arbeitsspeicher und gibt nur Rahmen zurück.
"""

from __future__ import annotations

import hashlib
import logging
import os
from dataclasses import replace
from pathlib import Path

import numpy as np

from ..config import ModelConfig, ModelError
from .detector import Detection
from .geometry import to_pixels

log = logging.getLogger(__name__)

MODEL_URL = "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_nano.onnx"
MODEL_SHA256 = "c789161ed43c8269fcd4e67c67eeeb4e80c622da2eb296a20bc6007bd18a0b7d"
#: COCO-Klassen der Fahrzeuge im Modell
COCO_IDS = {"bicycle": 1, "car": 2, "motorcycle": 3, "bus": 5, "truck": 7}
STRIDES = (8, 16, 32)
#: Füllwert für den Rand beim Einpassen ins quadratische Modellbild (wie YOLOX)
PAD_VALUE = 114


class ModelMissing(ModelError):
    pass


def letterbox(image: np.ndarray, size: int) -> tuple[np.ndarray, float]:
    """Bild verkleinert/vergrößert in ein ``size`` x ``size``-Feld oben links,
    als Eingabe (1, 3, size, size); dazu der Faktor zurück ins Bild."""
    import cv2

    h, w = image.shape[:2]
    r = min(size / h, size / w)
    resized = cv2.resize(image, (int(w * r), int(h * r)), interpolation=cv2.INTER_LINEAR)
    pad = np.full((size, size, 3), PAD_VALUE, np.uint8)
    pad[: resized.shape[0], : resized.shape[1]] = resized
    return pad.transpose(2, 0, 1)[None].astype(np.float32), r


def _grids(size: int) -> tuple[np.ndarray, np.ndarray]:
    grids, strides = [], []
    for s in STRIDES:
        n = size // s
        xv, yv = np.meshgrid(np.arange(n), np.arange(n))
        grids.append(np.stack((xv, yv), 2).reshape(-1, 2))
        strides.append(np.full((n * n, 1), s))
    return np.concatenate(grids), np.concatenate(strides)


def decode(
    raw: np.ndarray, size: int, ratio: float, score: float, nms: float, classes: dict[int, str]
) -> list[Detection]:
    """Rohausgabe (1, N, 85) in Rahmen im Bild; nur Klassen aus ``classes``
    (COCO-Nummer -> Name), ab ``score``, doppelte Rahmen per NMS entfernt."""
    import cv2

    out = raw[0]
    grid, stride = _grids(size)
    xy = (out[:, :2] + grid) * stride
    wh = np.exp(out[:, 2:4]) * stride
    scores = out[:, 4:5] * out[:, 5:]
    cls = scores.argmax(1)
    conf = scores[np.arange(len(cls)), cls]
    keep = (conf >= score) & np.isin(cls, list(classes))
    if not keep.any():
        return []
    boxes = (np.concatenate([xy - wh / 2, wh], 1) / ratio)[keep]
    conf, cls = conf[keep], cls[keep]
    chosen = np.array(cv2.dnn.NMSBoxes(boxes.tolist(), conf.tolist(), score, nms)).reshape(-1)
    found = []
    for i in chosen:
        x, y, w, h = (int(round(v)) for v in boxes[i])
        found.append(Detection(x, y, w, h, float(w * h), classes[int(cls[i])]))
    return found


class ModelDetector:
    """Findet Fahrzeuge mit YOLOX-nano; nur Rahmen, deren Mitte im
    Auswertebereich liegt."""

    def __init__(self, cfg: ModelConfig, roi_polygon: list[list[float]]):
        import cv2

        path = Path(cfg.path)
        if not path.is_file():
            raise ModelMissing(f"Modelldatei fehlt: {path}. Laden mit 'hupometer model-download'.")
        self.cfg = cfg
        try:
            self.net = cv2.dnn.readNetFromONNX(str(path))
            # ein Probelauf zeigt, ob die Datei ein YOLOX-Modell dieser Eingabegröße ist
            self.net.setInput(letterbox(np.zeros((cfg.input_size, cfg.input_size, 3), np.uint8), cfg.input_size)[0])
            shape = tuple(np.shape(self.net.forward()))
        except cv2.error as exc:
            raise ModelError(f"Modelldatei {path} nicht lesbar: {exc}") from exc
        expected = (1, len(_grids(cfg.input_size)[0]), 85)
        if shape != expected:
            raise ModelError(
                f"{path} ist kein YOLOX-Modell für video.model.input_size = {cfg.input_size}: "
                f"Ausgabe {shape} statt {expected}"
            )
        self.roi_polygon = roi_polygon
        self.classes = {COCO_IDS[k]: getattr(cfg, k) for k in COCO_IDS if getattr(cfg, k)}

    def detect(self, image: np.ndarray) -> list[Detection]:
        import cv2

        c = self.cfg
        blob, ratio = letterbox(image, c.input_size)
        self.net.setInput(blob)
        found = decode(self.net.forward(), c.input_size, ratio, c.score_threshold, c.nms_threshold, self.classes)
        if not self.roi_polygon:
            return found
        h, w = image.shape[:2]
        roi = to_pixels(self.roi_polygon, w, h).astype(np.float32)
        return [d for d in found if cv2.pointPolygonTest(roi, (float(d.centroid[0]), float(d.centroid[1])), False) >= 0]


#: Ein Modellrahmen nennt den Typ eines bewegten Rahmens, wenn sie sich so
#: weit decken (Schnittfläche durch Vereinigungsfläche). Gemessen an beiden
#: Rahmen: Ein Radfahrer vor einem parkenden Auto liegt ganz in dessen
#: Rahmen, ist aber kein Auto.
HYBRID_IOU = 0.3
#: ... oder wenn der Modellrahmen zu diesem Anteil im bewegten Rahmen liegt:
#: Ein Schatten bei tiefer Sonne macht den bewegten Rahmen viel größer als
#: das Fahrzeug.
HYBRID_INSIDE = 0.7
#: ... und dabei mindestens diesen Anteil von dessen Fläche hat: Ein kleines
#: parkendes Auto im Rahmen eines vorbeifahrenden Lkw gibt dem Lkw nicht
#: seinen Typ. Mit diesem Anteil darf ein Schatten den bewegten Rahmen bis
#: auf knapp das Siebenfache der Fläche des Fahrzeugs vergrößern.
HYBRID_MIN_SHARE = 0.15


def _intersection(a: Detection, b: Detection) -> float:
    w = min(a.x + a.w, b.x + b.w) - max(a.x, b.x)
    h = min(a.y + a.h, b.y + b.h) - max(a.y, b.y)
    return max(w, 0) * max(h, 0)


def _iou(a: Detection, b: Detection) -> float:
    inter = _intersection(a, b)
    union = a.w * a.h + b.w * b.h - inter
    return inter / union if union > 0 else 0.0


def _same_vehicle(moving: Detection, found: Detection) -> bool:
    area = found.w * found.h
    if area <= 0:
        return False
    inside = _intersection(moving, found) / area
    share = area / (moving.w * moving.h) if moving.w * moving.h > 0 else 0.0
    return _iou(moving, found) >= HYBRID_IOU or (inside >= HYBRID_INSIDE and share >= HYBRID_MIN_SHARE)


def label_by_model(moving: list[Detection], found: list[Detection]) -> list[Detection]:
    """Bewegte Rahmen mit dem Typ des Modellrahmens, der zum selben Fahrzeug
    gehört (``HYBRID_IOU`` oder ``HYBRID_INSIDE`` mit ``HYBRID_MIN_SHARE``),
    bei mehreren dem mit der größten Überdeckung; ohne solchen bleiben sie
    ohne Typ, dann gilt ``video.classify``. Lage und Fläche bleiben die der
    Bewegung."""
    named = []
    for d in moving:
        best = max((f for f in found if _same_vehicle(d, f)), key=lambda f: _iou(d, f), default=None)
        named.append(replace(d, label=best.label) if best is not None else d)
    return named


def matches(path: Path, sha256: str) -> bool:
    """Liegt unter ``path`` eine Datei mit dieser Prüfsumme?"""
    return path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == sha256


def download(url: str, sha256: str, target: Path) -> None:
    """Lädt eine Datei, etwa die Modelldatei, und legt sie nur ab, wenn die Prüfsumme stimmt."""
    import urllib.request  # erst hier: zieht ssl und http nach, das braucht nur der Download

    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.neu")
    digest = hashlib.sha256()
    try:
        with urllib.request.urlopen(url, timeout=60) as response, tmp.open("wb") as fh:  # noqa: S310 - feste Adresse
            while chunk := response.read(1 << 16):
                digest.update(chunk)
                fh.write(chunk)
        if digest.hexdigest() != sha256:
            raise ValueError(f"Prüfsumme stimmt nicht ({digest.hexdigest()}); Datei verworfen")
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
