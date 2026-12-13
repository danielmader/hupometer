"""Konfiguration laden, zusammenführen und validieren.

Alle Standardwerte stehen ausschließlich in ``default.toml`` (im Paket).
Eine Standortdatei überschreibt nur, was dort abweicht. Das Ergebnis wird in
typisierte, unveränderliche Dataclasses überführt; unbekannte oder fehlende
Schlüssel sowie unplausible Werte führen zu einem ``ConfigError`` mit
verständlicher Meldung.
"""

from __future__ import annotations

import copy
import dataclasses
import difflib
import functools
import tomllib
import types
import typing
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any, Optional

Point = list[float]


class ConfigError(ValueError):
    """Fehler in der Konfiguration."""


class ModelError(RuntimeError):
    """Erkennungsmodell fehlt, ist nicht lesbar oder kein YOLOX-Modell
    (hier statt in ``video.model``, damit es sich ohne numpy fangen lässt)."""


# ---------------------------------------------------------------------------
# Datenmodell
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SiteConfig:
    name: str
    timezone: str
    speed_limit_kmh: float


@dataclass(frozen=True)
class StorageConfig:
    database: str
    interval_minutes: int
    flush_seconds: float
    speed_bin_kmh: float
    store_single_events: bool


@dataclass(frozen=True)
class LoggingConfig:
    level: str
    status_interval_s: float


@dataclass(frozen=True)
class CropConfig:
    """Anteile des Kamerabilds, die gleich nach dem Drehen abgeschnitten werden."""

    top: float
    bottom: float
    left: float
    right: float


@dataclass(frozen=True)
class RoiConfig:
    polygon: list[Point]


#: Erkennung bei Tag (``video.detector.method``) mit Namen für Meldungen
DETECTOR_METHODS = {"motion": "Bewegung", "model": "Modell", "hybrid": "Bewegung + Modell"}


def uses_model(method: str) -> bool:
    """Braucht diese Erkennung das Erkennungsmodell?"""
    return method in ("model", "hybrid")


@dataclass(frozen=True)
class DetectorConfig:
    method: str
    history: int
    var_threshold: float
    detect_shadows: bool
    learning_rate: float
    blur_kernel: int
    morph_kernel: int
    dilate_iterations: int
    min_area_px: float
    max_area_px: float
    warmup_frames: int


@dataclass(frozen=True)
class ModelConfig:
    path: str
    input_size: int
    score_threshold: float
    nms_threshold: float
    # Klasse der Standortdatei je erkanntem Typ; leer = nicht zählen ("model")
    # bzw. Klasse nach Größe ("hybrid")
    car: str
    bus: str
    truck: str
    bicycle: str
    motorcycle: str


@dataclass(frozen=True)
class TrackerConfig:
    max_distance_px: float
    max_prediction_error_px: float
    max_missed_frames: int
    min_track_frames: int


@dataclass(frozen=True)
class CountingConfig:
    line: list[Point]
    direction_names: list[str]


@dataclass(frozen=True)
class SpeedConfig:
    enabled: bool
    image_points: list[Point]
    world_points: list[Point]
    road_axis: list[float]
    min_track_length_m: float
    min_plausible_kmh: float
    max_plausible_kmh: float


@dataclass(frozen=True)
class VehicleClass:
    name: str
    max: Optional[float] = None


@dataclass(frozen=True)
class ClassifyConfig:
    mode: str
    classes: list[VehicleClass]


@dataclass(frozen=True)
class NightConfig:
    mode: str
    enter_below: float
    leave_above: float
    brightness_window_s: float
    light_threshold: int
    min_light_area_px: float
    group_gap_x_px: float
    group_gap_y_px: float
    vehicle_length_px: float
    vehicle_class: str


@dataclass(frozen=True)
class VideoConfig:
    enabled: bool
    backend: str
    source: str
    capture_width: int
    capture_height: int
    capture_fps: float
    fourcc: str
    rotate: int
    flip_horizontal: bool
    flip_vertical: bool
    crop: CropConfig
    process_width: int
    max_fps: float
    reconnect_delay_s: float
    roi: RoiConfig
    detector: DetectorConfig
    model: ModelConfig
    tracker: TrackerConfig
    counting: CountingConfig
    speed: SpeedConfig
    classify: ClassifyConfig
    night: NightConfig


@dataclass(frozen=True)
class HornConfig:
    f_min_hz: float
    f_max_hz: float
    harmonics: int
    harmonic_tolerance_hz: float
    analysis_max_hz: float
    min_harmonic_ratio: float
    min_peak_prominence_db: float
    min_level_above_floor_db: float
    min_level_dbfs: float
    min_duration_s: float
    release_s: float
    max_duration_s: float
    noise_floor_tau_s: float
    noise_floor_init_dbfs: float


@dataclass(frozen=True)
class AudioConfig:
    enabled: bool
    backend: str
    device: str
    sample_rate: int
    block_size: int
    calibration_offset_db: float
    horn: HornConfig


@dataclass(frozen=True)
class Config:
    site: SiteConfig
    storage: StorageConfig
    logging: LoggingConfig
    video: VideoConfig
    audio: AudioConfig

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


# ---------------------------------------------------------------------------
# Laden und Zusammenführen
# ---------------------------------------------------------------------------


def load_default_dict() -> dict[str, Any]:
    """Standardwerte als Kopie. Gelesen wird die Datei nur einmal: Ein
    laufendes Programm behält die Standardwerte seines Starts, auch wenn
    ``default.toml`` inzwischen zu neuerem Code passt (Update im Betrieb)."""
    return copy.deepcopy(_default_dict())


@functools.cache
def _default_dict() -> dict[str, Any]:
    text = resources.files("hupometer").joinpath("default.toml").read_text("utf-8")
    return tomllib.loads(text)


def deep_merge(base: dict[str, Any], override: dict[str, Any], path: str = "") -> dict[str, Any]:
    """Mischt ``override`` rekursiv in eine Kopie von ``base``.

    Tabellen werden gemischt, alles andere (auch Listen) ersetzt. Schlüssel,
    die es in ``base`` nicht gibt, sind Tippfehler und werden gemeldet.
    """
    result = copy.deepcopy(base)
    for key, value in override.items():
        full = f"{path}.{key}" if path else key
        if key not in result:
            hint = difflib.get_close_matches(key, list(result), n=1)
            extra = f" – meinten Sie '{hint[0]}'?" if hint else ""
            raise ConfigError(f"Unbekannter Konfigurationsschlüssel '{full}'{extra}")
        if isinstance(result[key], dict):
            if not isinstance(value, dict):
                raise ConfigError(f"'{full}' muss ein Abschnitt (Tabelle) sein")
            result[key] = deep_merge(result[key], value, full)
        else:
            result[key] = copy.deepcopy(value)
    return result


def load_config(site_file: str | Path | None = None, overrides: dict[str, Any] | None = None) -> Config:
    """Lädt die Standardwerte, mischt optional eine Standortdatei und
    programmatische Overrides darüber und validiert das Ergebnis."""
    data = load_default_dict()
    if site_file is not None:
        path = Path(site_file)
        if not path.is_file():
            raise ConfigError(f"Konfigurationsdatei nicht gefunden: {path}")
        try:
            site = tomllib.loads(path.read_text("utf-8"))
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"{path}: TOML-Syntaxfehler: {exc}") from exc
        data = deep_merge(data, site)
    if overrides:
        data = deep_merge(data, overrides)
    cfg = _build(Config, data, "")
    validate(cfg)
    return cfg


# ---------------------------------------------------------------------------
# dict -> Dataclass (streng typisiert)
# ---------------------------------------------------------------------------


def _build(cls: type, data: Any, path: str) -> Any:
    if not isinstance(data, dict):
        raise ConfigError(f"'{path or '<wurzel>'}' muss ein Abschnitt sein")
    hints = typing.get_type_hints(cls)
    kwargs: dict[str, Any] = {}
    names = {f.name for f in dataclasses.fields(cls)}
    for key in data:
        if key not in names:
            hint = difflib.get_close_matches(key, list(names), n=1)
            extra = f" – meinten Sie '{hint[0]}'?" if hint else ""
            raise ConfigError(f"Unbekannter Schlüssel '{_join(path, key)}'{extra}")
    for field in dataclasses.fields(cls):
        full = _join(path, field.name)
        if field.name not in data:
            if field.default is not dataclasses.MISSING:
                continue
            raise ConfigError(f"Fehlender Konfigurationsschlüssel '{full}'")
        kwargs[field.name] = _convert(hints[field.name], data[field.name], full)
    return cls(**kwargs)


def _join(path: str, key: str) -> str:
    return f"{path}.{key}" if path else key


def _convert(tp: Any, value: Any, path: str) -> Any:
    origin = typing.get_origin(tp)
    if dataclasses.is_dataclass(tp):
        return _build(tp, value, path)
    if origin in (typing.Union, types.UnionType):
        args = [a for a in typing.get_args(tp) if a is not type(None)]
        if value is None:
            return None
        return _convert(args[0], value, path)
    if origin is list:
        (arg,) = typing.get_args(tp)
        if not isinstance(value, list):
            raise ConfigError(f"'{path}' muss eine Liste sein")
        return [_convert(arg, v, f"{path}[{i}]") for i, v in enumerate(value)]
    if tp is bool:
        if not isinstance(value, bool):
            raise ConfigError(f"'{path}' muss true oder false sein")
        return value
    if tp is int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ConfigError(f"'{path}' muss eine ganze Zahl sein")
        return value
    if tp is float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ConfigError(f"'{path}' muss eine Zahl sein")
        return float(value)
    if tp is str:
        if not isinstance(value, (str, int)) or isinstance(value, bool):
            raise ConfigError(f"'{path}' muss ein Text sein")
        return str(value)
    raise ConfigError(f"Interner Fehler: Typ {tp!r} für '{path}' nicht unterstützt")


# ---------------------------------------------------------------------------
# Plausibilitätsprüfung
# ---------------------------------------------------------------------------


def _check(cond: bool, msg: str) -> None:
    if not cond:
        raise ConfigError(msg)


def _check_points(points: list[Point], path: str, count: int | None = None, normalized: bool = True) -> None:
    if count is not None:
        _check(len(points) == count, f"'{path}' braucht genau {count} Punkte, hat {len(points)}")
    for i, p in enumerate(points):
        _check(len(p) == 2, f"'{path}[{i}]' muss [x, y] sein")
        if normalized:
            _check(
                all(-0.001 <= c <= 1.001 for c in p),
                f"'{path}[{i}]' = {p}: normierte Koordinaten müssen zwischen 0 und 1 liegen",
            )


def check_model_classes(v: VideoConfig) -> None:
    """Die Typen des Modells müssen Klassen des Standorts sein."""
    names = {k.name for k in v.classify.classes}
    for kind in ("car", "bus", "truck", "bicycle", "motorcycle"):
        target = getattr(v.model, kind)
        _check(
            target == "" or target in names,
            f"video.model.{kind} = '{target}' ist keine Klasse aus video.classify.classes "
            "(leer = mit 'model' nicht zählen, mit 'hybrid' Klasse nach Größe)",
        )


def validate(cfg: Config) -> None:
    s, v, a = cfg.storage, cfg.video, cfg.audio

    _check(1 <= s.interval_minutes <= 1440, "storage.interval_minutes muss zwischen 1 und 1440 liegen")
    _check(s.flush_seconds >= 1, "storage.flush_seconds muss >= 1 sein")
    _check(s.speed_bin_kmh > 0, "storage.speed_bin_kmh muss > 0 sein")
    _check(
        cfg.logging.level.upper() in {"DEBUG", "INFO", "WARNING", "ERROR"},
        "logging.level muss DEBUG, INFO, WARNING oder ERROR sein",
    )
    try:
        from zoneinfo import ZoneInfo

        ZoneInfo(cfg.site.timezone)
    except Exception as exc:  # noqa: BLE001 - verständliche Meldung wichtiger
        raise ConfigError(f"site.timezone '{cfg.site.timezone}' unbekannt: {exc}") from exc

    # Video
    _check(v.backend in {"opencv", "picamera2"}, "video.backend muss 'opencv' oder 'picamera2' sein")
    _check(v.rotate in {0, 90, 180, 270}, "video.rotate muss 0, 90, 180 oder 270 sein")
    _check(v.process_width >= 80, "video.process_width muss >= 80 sein")
    c = v.crop
    _check(
        min(c.top, c.bottom, c.left, c.right) >= 0 and c.top + c.bottom <= 0.9 and c.left + c.right <= 0.9,
        "video.crop: Anteile müssen >= 0 sein, und oben + unten wie links + rechts höchstens 0.9",
    )
    _check(v.max_fps >= 0, "video.max_fps muss >= 0 sein")
    _check(len(v.fourcc) in {0, 4}, "video.fourcc muss leer oder 4 Zeichen lang sein (z. B. 'YUYV')")
    if v.roi.polygon:
        _check(len(v.roi.polygon) >= 3, "video.roi.polygon braucht mindestens 3 Punkte")
        _check_points(v.roi.polygon, "video.roi.polygon")
    d = v.detector
    _check(
        d.method in DETECTOR_METHODS,
        f"video.detector.method muss {', '.join(repr(m) for m in DETECTOR_METHODS)} sein, nicht {d.method!r}",
    )
    _check(d.blur_kernel == 0 or d.blur_kernel % 2 == 1, "video.detector.blur_kernel muss 0 oder ungerade sein")
    _check(d.morph_kernel >= 1, "video.detector.morph_kernel muss >= 1 sein")
    _check(d.min_area_px > 0, "video.detector.min_area_px muss > 0 sein")
    _check(
        d.max_area_px == 0 or d.max_area_px > d.min_area_px,
        "video.detector.max_area_px muss 0 oder größer als min_area_px sein",
    )
    _check(v.tracker.max_prediction_error_px > 0, "video.tracker.max_prediction_error_px muss > 0 sein")
    _check(v.tracker.max_missed_frames >= 0, "video.tracker.max_missed_frames muss >= 0 sein")
    _check(v.tracker.min_track_frames >= 2, "video.tracker.min_track_frames muss >= 2 sein")
    _check_points(v.counting.line, "video.counting.line", count=2)
    _check(v.counting.line[0] != v.counting.line[1], "video.counting.line: Punkte müssen verschieden sein")
    _check(len(v.counting.direction_names) == 2, "video.counting.direction_names braucht genau 2 Namen")

    sp = v.speed
    if sp.enabled:
        _check_points(sp.image_points, "video.speed.image_points", count=4)
        _check_points(sp.world_points, "video.speed.world_points", count=4, normalized=False)
        _check(len(sp.road_axis) == 2 and any(sp.road_axis), "video.speed.road_axis muss [x, y] ≠ [0, 0] sein")
        _check(sp.min_plausible_kmh < sp.max_plausible_kmh, "video.speed: min_plausible_kmh < max_plausible_kmh")
    c = v.classify
    _check(c.mode in {"length_m", "area_px"}, "video.classify.mode muss 'length_m' oder 'area_px' sein")
    if c.mode == "length_m":
        _check(sp.enabled, "video.classify.mode = 'length_m' benötigt video.speed.enabled = true")
    _check(len(c.classes) >= 1, "video.classify.classes darf nicht leer sein")
    maxima = [k.max for k in c.classes]
    _check(maxima[-1] is None, "video.classify.classes: der letzte Eintrag braucht kein 'max' (Auffangklasse)")
    _check(
        all(m is not None for m in maxima[:-1]), "video.classify.classes: nur der letzte Eintrag darf ohne 'max' sein"
    )
    finite = [m for m in maxima if m is not None]
    _check(finite == sorted(finite), "video.classify.classes: 'max'-Werte müssen aufsteigend sein")
    m = v.model
    _check(m.input_size >= 32 and m.input_size % 32 == 0, "video.model.input_size muss ein Vielfaches von 32 sein")
    _check(0 < m.score_threshold < 1, "video.model.score_threshold muss zwischen 0 und 1 liegen")
    _check(0 < m.nms_threshold < 1, "video.model.nms_threshold muss zwischen 0 und 1 liegen")
    if uses_model(v.detector.method):
        check_model_classes(v)
    n = v.night
    _check(n.mode in {"auto", "on", "off"}, "video.night.mode muss 'auto', 'on' oder 'off' sein")
    _check(
        0 <= n.enter_below < n.leave_above <= 255,
        "video.night: 0 <= enter_below < leave_above <= 255 (Abstand verhindert Hin-und-her-Schalten)",
    )
    _check(n.brightness_window_s > 0, "video.night.brightness_window_s muss > 0 sein")
    _check(1 <= n.light_threshold <= 255, "video.night.light_threshold muss zwischen 1 und 255 liegen")
    _check(n.min_light_area_px >= 1, "video.night.min_light_area_px muss >= 1 sein")
    _check(n.group_gap_x_px >= 0 and n.group_gap_y_px >= 0, "video.night.group_gap_*_px müssen >= 0 sein")
    _check(n.vehicle_length_px > 0, "video.night.vehicle_length_px muss > 0 sein")
    _check(bool(n.vehicle_class), "video.night.vehicle_class darf nicht leer sein")

    # Audio
    h = a.horn
    nyquist = a.sample_rate / 2
    _check(a.backend in {"arecord"}, "audio.backend muss 'arecord' sein")
    _check(a.sample_rate >= 8000, "audio.sample_rate muss >= 8000 sein")
    _check(
        a.block_size >= 256 and (a.block_size & (a.block_size - 1)) == 0,
        "audio.block_size muss eine Zweierpotenz >= 256 sein",
    )
    _check(0 < h.f_min_hz < h.f_max_hz < nyquist, "audio.horn: 0 < f_min_hz < f_max_hz < sample_rate/2")
    _check(
        h.f_max_hz < h.analysis_max_hz < nyquist,
        "audio.horn.analysis_max_hz muss zwischen f_max_hz und sample_rate/2 liegen",
    )
    _check(h.harmonics >= 1, "audio.horn.harmonics muss >= 1 sein")
    _check(0 < h.min_harmonic_ratio < 1, "audio.horn.min_harmonic_ratio muss zwischen 0 und 1 liegen")
    _check(0 < h.min_duration_s < h.max_duration_s, "audio.horn: 0 < min_duration_s < max_duration_s")
    _check(h.noise_floor_tau_s > 0, "audio.horn.noise_floor_tau_s muss > 0 sein")
