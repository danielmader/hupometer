"""Ablauf einer Kalibrierung: aufnehmen, Eingaben sammeln, auswerten.

Datenschutz: Die Bilder der Sitzung liegen nur als JPEG im Arbeitsspeicher
(``FrameBuffer``), nie auf einem Datenträger. Sie werden nach der Auswertung
gelöscht, spätestens beim Beenden des Programms. Gespeichert werden nur
Zahlen: Eingaben, Rahmen der erkannten Objekte und der Bericht.
"""

from __future__ import annotations

import gzip
import json
import logging
import threading
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional, Protocol

import numpy as np

from ..config import Config, ConfigError
from ..events import VehicleEvent
from ..video.detector import Detection
from ..video.geometry import in_view
from ..video.night import Spot
from ..video.pipeline import VideoPipeline
from ..video.source import Frame, VideoSource
from . import report
from .labels import Count, Label, label_for_key
from .replay import AREA_FLOOR, Dataset, FrameData, Recorder
from .scale import MIN_CARS, MIN_PER_CLASS, Suggestion, suggest_classes, suggest_speed
from .tune import Recording, TuneResult, coverage_notes, evaluate_all, get, search_space, tune, with_changes

log = logging.getLogger(__name__)

#: Weitere Einstellungen des Hintergrundmodells, mit denen die Bilder nach
#: der Sitzung erneut ausgewertet werden (Faktor auf var_threshold).
VAR_THRESHOLD_FACTORS = (0.6, 1.6)
#: Längste Sitzung: begrenzt, wie lange Bilder im Arbeitsspeicher liegen
MAX_MINUTES = 30.0
#: Größter Bildpuffer. Der Pi 2 hat 1 GB Arbeitsspeicher; 15 Minuten
#: Nachtszene bei 320 px Breite brauchten 171 MB (Messung 2026-12-11).
MAX_BUFFER_MB = 400
JPEG_QUALITY = 85


class FrameBuffer:
    """Bilder der Sitzung als JPEG im Arbeitsspeicher. Nach ``clear`` nimmt
    der Puffer keine Bilder mehr an."""

    def __init__(self, max_frames: int, max_bytes: int = MAX_BUFFER_MB * 2**20):
        self.max_frames = max_frames
        self.max_bytes = max_bytes
        self._items: list[tuple[float, bytes]] = []
        self._nbytes = 0
        self.full = False
        self.closed = False

    def add(self, t: float, image: np.ndarray) -> None:
        import cv2

        if self.closed or self.full:
            return
        if len(self._items) >= self.max_frames:
            self.full = True
            return
        ok, buf = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
        if not ok:
            return
        if self._nbytes + len(buf) > self.max_bytes:
            self.full = True
            return
        self._items.append((t, buf.tobytes()))
        self._nbytes += len(buf)

    def __len__(self) -> int:
        return len(self._items)

    @property
    def nbytes(self) -> int:
        return self._nbytes

    def __iter__(self) -> Iterator[tuple[float, np.ndarray]]:
        import cv2

        for t, jpg in list(self._items):
            image = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
            if image is not None:
                yield t, image

    def clear(self) -> None:
        self.closed = True
        self._items = []
        self._nbytes = 0


class BufferSource(VideoSource):
    """Spielt den Bildpuffer als Videoquelle ab (für erneute Auswertung)."""

    is_file = True

    def __init__(self, buffer: FrameBuffer):
        self.buffer = buffer
        self._it: Optional[Iterator[tuple[float, np.ndarray]]] = None

    def open(self) -> None:
        self._it = iter(self.buffer)

    def read(self) -> Optional[Frame]:
        assert self._it is not None
        item = next(self._it, None)
        return None if item is None else Frame(item[1], item[0])

    def close(self) -> None:
        self._it = None


class Preview(Protocol):
    """Live-Bild für den Browser (``web.CalibrationWeb``)."""

    def show(self, image: np.ndarray, detections: list[Detection], pipe: VideoPipeline) -> None: ...

    def clear(self) -> None: ...


@dataclass
class Result:
    text: str
    toml: str
    files: list[Path] = field(default_factory=list)


class CalibrationSession:
    """Eine Kalibrierung. Die Weboberfläche ruft ``add_key``, ``undo`` und
    ``finish``; die Pipeline ruft ``hook`` für jedes Bild."""

    def __init__(self, config: Config, minutes: float, out_dir: Path, replay: bool = True):
        if not 0 < minutes <= MAX_MINUTES:
            raise ValueError(f"Dauer muss zwischen 0 und {MAX_MINUTES:.0f} Minuten liegen")
        self.config = config
        self.replay = replay
        self.minutes = minutes
        self.out_dir = out_dir
        v = config.video
        self.recorder = Recorder(v)
        fps = v.max_fps if v.max_fps > 0 else 30.0
        self.buffer = FrameBuffer(int(minutes * 60 * fps * 1.2) + 100)
        self.labels: list[Label] = []
        self.live: list[Count] = []
        self.lock = threading.Lock()
        self.stop_capture = threading.Event()
        self.state = "warmup"  # warmup, capture, analyse, done
        self.progress = ""
        self.result: Optional[Result] = None
        self.started: Optional[datetime] = None
        self._t0: Optional[float] = None
        self._t_now: Optional[float] = None
        self._pipe: Optional[VideoPipeline] = None
        self.preview: Optional[Preview] = None
        #: Hinweise zur Aufnahme für den Bericht
        self.notes: list[str] = []

    # ------------------------------------------------------------ Aufnahme

    def hook(self, image: np.ndarray, detections: list[Detection], pipe: VideoPipeline) -> None:
        with self.lock:
            if self.state not in ("warmup", "capture"):
                return  # Videothread läuft nach dem Ende der Aufnahme noch kurz
            self._pipe = pipe
            t = pipe.last_t
            assert t is not None
            if self._t0 is None:
                self._t0 = t
                self.started = datetime.now()
            self._t_now = t
            self.recorder(image, detections, pipe)
            self.buffer.add(t, image)
            if self.state == "warmup" and not pipe.detector.warming_up:
                self.state = "capture"
            if self.buffer.full and not self.stop_capture.is_set():
                note = f"Aufnahme nach {(t - self._t0) / 60:.1f} min beendet: Bildpuffer voll ({self.buffer.nbytes / 2**20:.0f} MB)."
                log.warning(note)
                self.notes.append(note)
            if t - self._t0 >= self.minutes * 60 or self.buffer.full:
                self._stop()
            # unter der Sperre, damit nach dem Ende der Aufnahme kein Bild mehr dazukommt
            elif self.preview is not None:
                self.preview.show(image, detections, pipe)

    def sink(self, ev: object) -> None:
        if isinstance(ev, VehicleEvent) and self._pipe is not None:
            names = self.config.video.counting.direction_names
            t = ev.wall_time - self._pipe.wall_clock(0.0)
            with self.lock:
                self.live.append(Count(t, names.index(ev.direction)))

    def clock(self, t: float) -> str:
        """Uhrzeit zum Zeitpunkt ``t`` der Bildzeitachse."""
        if self.started is None or self._t0 is None:
            return "–"
        return (self.started + timedelta(seconds=t - self._t0)).strftime("%H:%M:%S")

    @property
    def elapsed(self) -> float:
        return 0.0 if self._t0 is None or self._t_now is None else self._t_now - self._t0

    def add_key(self, key: str, t: Optional[float] = None) -> Optional[Label]:
        """Eingabe zum Zeitpunkt des zuletzt verarbeiteten Bildes (oder ``t``)."""
        with self.lock:
            if self.state != "capture":
                return None
            at = self._t_now if t is None else t
            if at is None:
                return None
            label = label_for_key(key, at)
            if label is not None:
                self.labels.append(label)
            return label

    def undo(self) -> Optional[Label]:
        with self.lock:
            return self.labels.pop() if self.labels else None

    def pipeline(self, source: Optional[VideoSource] = None, pace_files: bool = False) -> VideoPipeline:
        return VideoPipeline(
            self.config.video, self.sink, threading.Event(), source=source, frame_hook=self.hook, pace_files=pace_files
        )

    def capture(self, pipe: VideoPipeline) -> None:
        """Lässt die Pipeline laufen, bis die Zeit um ist, ``finish`` kommt
        oder die Videodatei endet."""
        th = threading.Thread(target=pipe.run, name="video", daemon=True)
        th.start()
        try:
            while th.is_alive() and not self.stop_capture.wait(0.2):
                pass
        finally:
            with self.lock:
                self._stop()
                if self.preview is not None:
                    self.preview.clear()
            pipe.stop.set()
            th.join(timeout=10)
            if th.is_alive():
                log.warning("Videothread hat nach 10 s noch nicht beendet.")

    def finish(self) -> None:
        with self.lock:
            self._stop()

    def _stop(self) -> None:
        """Ende der Aufnahme; ab hier keine Eingaben und Bilder mehr (unter ``lock``)."""
        if self.state in ("warmup", "capture"):
            self.state = "stopping"
        self.stop_capture.set()

    # ----------------------------------------------------------- Auswertung

    def _replay(self, changes: dict[str, Any], control: bool = False) -> Dataset:
        """Wertet die gepufferten Bilder mit anderen Einstellungen erneut aus.
        Drehen und Spiegeln sind schon angewendet, die Bildrate schon begrenzt."""
        cfg = with_changes(
            self.config,
            {
                **changes,
                "video.rotate": 0,
                "video.flip_horizontal": False,
                "video.flip_vertical": False,
                "video.max_fps": 0.0,
            },
        ).video
        # die gepufferten Bilder sind schon zugeschnitten
        cfg = in_view(cfg)
        rec = Recorder(cfg, self.recorder.levels)
        pipe = VideoPipeline(cfg, lambda _ev: None, threading.Event(), source=BufferSource(self.buffer), frame_hook=rec)
        pipe.run()
        return Dataset(rec.frames, rec.size, changes, control, rec.area_floor)

    def analyse(self) -> Result:
        with self.lock:
            self.state = "analyse"
            labels = list(self.labels)
        try:
            live = Dataset(self.recorder.frames, self.recorder.size, area_floor=self.recorder.area_floor)
            datasets = [live, *self._replays()]
            self.progress = "Einstellungen suchen …"
            groups = [[Recording(d, labels)] for d in datasets]
            result = analyse(self.config, groups, self.out_dir, self.started or datetime.now(), self.notes)
        except BaseException as e:
            self.progress = f"Auswertung gescheitert: {e!r}"
            self.state = "error"
            raise
        finally:
            self.buffer.clear()
        self.result = result
        self.progress = ""
        self.state = "done"
        return result

    def _replays(self) -> list[Dataset]:
        """Kontrolle und Varianten; danach wird der Bildpuffer gelöscht.
        Scheitert eine, entfallen alle: Varianten ohne Kontrolle wären nicht
        vergleichbar, und die Live-Daten reichen für die Auswertung."""
        if not self.replay:
            self.buffer.clear()
            return []
        base = self.config.video.detector.var_threshold
        runs = [None, *VAR_THRESHOLD_FACTORS]  # zuerst die Kontrolle mit unveränderten Einstellungen
        found: list[Dataset] = []
        try:
            for i, f in enumerate(runs, start=1):
                self.progress = f"Bilder erneut auswerten ({i}/{len(runs)}) …"
                if f is None:
                    found.append(self._replay({}, control=True))
                else:
                    found.append(self._replay({"video.detector.var_threshold": round(base * f, 1)}))
        except Exception as e:
            log.exception("Erneute Auswertung abgebrochen")
            self.notes.append(f"Erneute Auswertung abgebrochen ({e!r}); nur die Live-Daten ausgewertet.")
            found = []
        finally:
            self.buffer.clear()
            log.info("Bildpuffer der Kalibrierung gelöscht.")
        return found


def _describe(rec: Recording) -> list[str]:
    frames = rec.data.frames
    seconds = frames[-1].t - frames[0].t if len(frames) > 1 else 0.0
    night_share = sum(f.night for f in frames) / len(frames) if frames else 0.0
    fps = len(frames) / seconds if seconds > 0 else 0.0
    return [
        f"{seconds / 60:.1f} min, {len(frames)} Bilder ({fps:.1f} Bilder pro Sekunde), Nachtanteil {night_share:.0%}"
    ]


def analyse(
    config: Config,
    groups: list[list[Recording]],
    out_dir: Path,
    started: datetime,
    notes: Sequence[str] = (),
    save: bool = True,
) -> Result:
    """Stimmt ab, schlägt Tempo-Maßstab und Klassen vor, schreibt Bericht und
    Vorschlag nach ``out_dir``. ``groups[0]``: die Sitzungen (live oder aus
    Rohdatendateien); weitere Gruppen: dieselben, erneut ausgewertet.

    Mit ``save`` werden auch die Rohdaten der Live-Sitzung gespeichert, und
    zwar zuerst, damit sie erhalten bleiben, wenn die Auswertung scheitert."""
    names = config.video.counting.direction_names
    recordings = groups[0]
    stamp = started.strftime("%Y-%m-%d %H:%M")
    out_dir.mkdir(parents=True, exist_ok=True)
    base = out_dir / f"kalibrierung-{started.strftime('%Y-%m-%d-%H%M')}"
    files = [base.with_suffix(".txt"), base.with_suffix(".toml")]
    if save:
        files.append(Path(str(base) + "-daten.json.gz"))
        save_data(files[2], config, recordings[0].labels, recordings[0].data)

    joint = len(recordings) > 1
    if joint:
        lines = [f"Kalibrierung {stamp}, gemeinsame Auswertung von {len(recordings)} Sitzungen", *notes]
        for r in recordings:
            lines += ["", f"{r.name}: {_describe(r)[0]}", "Eingaben:", *report.label_summary(r.labels, names)]
    else:
        lines = [f"Kalibrierung {stamp}, {_describe(recordings[0])[0]}", *notes, "", "Eingaben:"]
        lines += report.label_summary(recordings[0].labels, names)
    changes: dict[str, tuple[Any, Any]] = {}
    # Ohne Eingaben wäre jede Zählung einer Sitzung ein Fehler
    keep = [i for i, r in enumerate(recordings) if r.labels]
    silent = [f"{r.name}: keine Eingaben, nicht abgestimmt." for r in recordings if not r.labels]
    if joint and silent:
        lines += ["", *silent]
    groups = [[g[i] for i in keep] for g in groups]
    recordings = groups[0]
    if keep:
        tuned = tune(config, groups)
        found, changes = _suggestions(config, tuned)
        coverage = coverage_notes(config, [r.data for r in recordings])
        if joint:
            lags = ", ".join(f"{r.name} {p.lag:.1f} s" for r, p in zip(recordings, tuned.after.parts, strict=True))
            lines += ["", f"Reaktionszeit (Median): {lags}", *coverage, ""]
        else:
            lines += [f"  Reaktionszeit (Median): {tuned.after.parts[0].lag:.1f} s", *coverage, ""]
        for title, ev in (
            ("Mit den bisherigen Einstellungen", tuned.before),
            ("Mit den vorgeschlagenen Einstellungen", tuned.after),
        ):
            if joint:
                for r, part in zip(recordings, ev.parts, strict=True):
                    lines += [f"{title}, {r.name}:", *report.matching_table(part.matching, names), ""]
            if len(recordings) > 1:
                lines += [f"{title}, alle zusammen:", *report.matching_table(ev.matching, names), ""]
            elif not joint:
                lines += [f"{title}:", *report.matching_table(ev.matching, names), ""]
        lines += [
            *found,
            "",
            "Geänderte Einstellungen:" if changes else "Keine Änderung nötig.",
            *(f"  {p}: {report.short(o)} -> {report.short(n)}" for p, (o, n) in changes.items()),
        ]
    else:
        lines += ["", "Keine Eingaben – nichts abzustimmen."]
    if save:
        lines += ["", "Die Bilder der Sitzung sind gelöscht."]
    text = "\n".join(lines)
    toml = report.suggestion_toml(
        changes,
        f"Vorschlag aus 'hupometer calibrate' vom {stamp}.\n"
        "Die Werte in die gleichnamigen Abschnitte der Standortdatei übernehmen;\n"
        "einen Abschnitt, den es dort schon gibt, nicht ein zweites Mal anlegen.",
    )
    files[0].write_text(text + "\n", "utf-8")
    files[1].write_text(toml, "utf-8")
    return Result(text, toml, files)


def _suggestions(config: Config, tuned: TuneResult) -> tuple[list[str], dict[str, tuple[Any, Any]]]:
    """Tempo-Maßstab und Klassen auf Basis der abgestimmten Einstellungen.
    Alle Sitzungen haben dieselbe Bildgröße (``check_joint``)."""
    size = tuned.recordings[0].data.size
    notes: list[str] = []
    final = tuned.config
    speed: Optional[Suggestion] = None
    try:
        speed = suggest_speed(final, tuned.after.matching, size)
        if speed is None:
            notes.append(f"Tempo: zu wenige markierte Autos für einen Maßstab (mindestens {MIN_CARS}).")
        else:
            notes.append("Tempo: " + speed.note)
            if speed.changes:
                final = with_changes(final, speed.changes)
    except (ValueError, ConfigError, np.linalg.LinAlgError) as e:
        log.exception("Tempo-Vorschlag gescheitert")
        speed = None
        notes.append(f"Tempo: Vorschlag nicht möglich ({e}).")
    classes: Optional[Suggestion] = None
    try:
        classes = suggest_classes(final, evaluate_all(final, tuned.recordings).matching, size)
        if classes is None:
            notes.append(
                f"Klassen: kein Vorschlag – zu wenige markierte Fahrzeuge je Typ bei Tag (je mindestens "
                f"{MIN_PER_CLASS}), oder die Typen sind nach Größe nicht zu trennen."
            )
        else:
            notes.append("Klassen: " + classes.note)
            final = with_changes(final, classes.changes)
    except (ValueError, ConfigError) as e:
        log.exception("Klassen-Vorschlag gescheitert")
        classes = None
        notes.append(f"Klassen: Vorschlag nicht möglich ({e}).")
    changes = dict(tuned.changes)
    for path in [*(speed.changes if speed else {}), *(classes.changes if classes else {})]:
        old, new = get(config, path), get(final, path)
        if old != new:
            changes[path] = (old, new)
    return notes, {p: (_plain(o), _plain(n)) for p, (o, n) in changes.items()}


def _plain(value: Any) -> Any:
    """Dataclasses (z. B. Klassen) als dict, damit sie als TOML darstellbar sind."""
    import dataclasses

    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.asdict(value)
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


# ------------------------------------------------ Rohdaten (nur Zahlen)


def save_data(path: Path, config: Config, labels: list[Label], data: Dataset) -> None:
    """Eingaben und mitgeschriebene Rahmen, für eine spätere Auswertung ohne Bilder."""
    doc = {
        "version": 1,
        "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "config": config.to_dict(),
        "size": list(data.size) if data.size else None,
        "labels": [[lb.t, lb.direction, lb.kind] for lb in labels],
        "frames": [
            {
                "t": f.t,
                "n": f.night,
                "b": [[d.x, d.y, d.w, d.h, d.area] for d in f.blobs],
                "s": {str(k): [list(s) for s in v] for k, v in f.spots.items()},
            }
            for f in data.frames
        ],
    }
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        json.dump(doc, fh, separators=(",", ":"))


def check_joint(configs: Sequence[Config], datasets: Sequence[Dataset]) -> None:
    """Mehrere Sitzungen lassen sich nur gemeinsam auswerten, wenn Bild,
    Auswertebereich und Zähllinie gleich sind; sonst ValueError."""
    first, size = configs[0].video, datasets[0].size
    for cfg, data in zip(configs[1:], datasets[1:], strict=True):
        v = cfg.video
        if data.size != size:
            raise ValueError(f"Bildgröße {data.size} statt {size}")
        for what, a, b in (
            ("Auswertebereich (video.roi)", v.roi.polygon, first.roi.polygon),
            ("Zähllinie (video.counting.line)", v.counting.line, first.counting.line),
            ("Drehung (video.rotate)", v.rotate, first.rotate),
            ("Spiegelung", (v.flip_horizontal, v.flip_vertical), (first.flip_horizontal, first.flip_vertical)),
            ("Zuschnitt (video.crop)", v.crop, first.crop),
        ):
            if a != b:
                raise ValueError(f"{what} unterscheidet sich zwischen den Sitzungen")


def differences(configs: Sequence[Config], names: Sequence[str], datasets: Sequence[Dataset]) -> list[str]:
    """Abgestimmte Einstellungen, mit denen die Sitzungen verschieden
    aufgenommen wurden, als Zeilen für den Bericht."""
    rows = []
    for path, _ in search_space(configs[-1], datasets):
        values = [get(c, path) for c in configs]
        if any(v != values[0] for v in values):
            rows.append(f"  {path}: " + ", ".join(f"{n} {report.short(v)}" for n, v in zip(names, values, strict=True)))
    return rows


def load_data(path: Path) -> tuple[dict[str, Any], list[Label], Dataset]:
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        doc = json.load(fh)
    labels = [Label(t, d, k) for t, d, k in doc["labels"]]
    frames = [
        FrameData(
            f["t"],
            f["n"],
            [Detection(*b[:4], float(b[4])) for b in f["b"]],
            {int(k): [Spot(*s) for s in v] for k, v in f["s"].items()},
        )
        for f in doc["frames"]
    ]
    size = (int(doc["size"][0]), int(doc["size"][1])) if doc["size"] else None
    floor = float(doc["config"]["video"]["detector"]["min_area_px"]) * AREA_FLOOR
    return doc["config"], labels, Dataset(frames, size, area_floor=floor)
