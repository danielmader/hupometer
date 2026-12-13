"""Ablauf einer Kalibrierung: aufnehmen, Eingaben sammeln, auswerten.

Datenschutz: Die Bilder der Sitzung liegen nur als JPEG im Arbeitsspeicher
(``FrameBuffer``), nie auf einem Datenträger. Nach der Aufnahme zeigt der
Abspieler sie im Browser, damit Eingaben nachgetragen werden können. Gelöscht
werden sie am Ende der Auswertung, beim Beenden des Programms oder, wenn
niemand die Auswertung startet, ``HOLD_HOURS`` nach dem Ende der Aufnahme. Gespeichert werden nur Zahlen:
Eingaben, Rahmen der erkannten Objekte und der Bericht.
"""

from __future__ import annotations

import bisect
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

from ..config import DETECTOR_METHODS, Config, ConfigError, ModelError, uses_model
from ..events import VehicleEvent
from ..video.detector import Detection
from ..video.geometry import in_view
from ..video.model import ModelDetector
from ..video.night import Spot
from ..video.pipeline import VideoPipeline
from ..video.source import Frame, VideoSource
from . import report
from .labels import KIND_NAMES, Count, Label, Matching, label_for_key
from .replay import AREA_FLOOR, Dataset, FrameData, Recorder
from .scale import MIN_CARS, MIN_PER_CLASS, Suggestion, class_editor, suggest_classes, suggest_speed
from .tune import Recording, TuneResult, coverage_notes, evaluate_all, get, search_space, tune, with_changes

log = logging.getLogger(__name__)

#: Weitere Einstellungen des Hintergrundmodells, mit denen die Bilder nach
#: der Sitzung erneut ausgewertet werden (Faktor auf var_threshold).
VAR_THRESHOLD_FACTORS = (0.6, 1.6)
#: Längste Sitzung: begrenzt, wie lange Bilder im Arbeitsspeicher liegen
MAX_MINUTES = 30.0
#: Höchstens so lange nach der Aufnahme bleiben die Bilder für den Abspieler
#: im Arbeitsspeicher, wenn niemand die Auswertung startet (Daniel, 2026-12-12)
HOLD_HOURS = 12.0
#: Nach so vielen Bildern bei Tag entscheidet sich, ob das Modell zu langsam ist
SPEED_PROBE_FRAMES = 30
#: Löschen im Abspieler trifft die nächste Eingabe in diesem Abstand
REMOVE_WINDOW_S = 2.0
#: Die Seite rundet Videozeiten auf 0,01 s; so weit außerhalb gilt noch als Rand
EDGE_S = 0.01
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

    def jpeg_at(self, t: float) -> Optional[bytes]:
        """Letztes Bild bis zum Zeitpunkt ``t`` (vor dem ersten: das erste)."""
        items = self._items  # eine Liste; ``clear`` ersetzt sie, ändert sie nicht
        if not items:
            return None
        i = bisect.bisect_right(items, t, key=lambda it: it[0])
        return items[max(i - 1, 0)][1]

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
    #: vorgeschlagene Änderungen: Einstellung -> (bisher, neu)
    changes: dict[str, tuple[Any, Any]] = field(default_factory=dict)
    #: Daten für die Klassengrenzen im Browser (``scale.class_editor``)
    classes: Optional[dict[str, Any]] = None
    #: Zeitpunkt der Sitzung, für den Verlauf der Standortdatei
    stamp: str = ""


class CalibrationSession:
    """Eine Kalibrierung. Die Weboberfläche ruft ``add_key``, ``undo`` und
    ``finish``, im Abspieler auch ``remove_label``, ``frame_at`` und
    ``start_analysis``; die Pipeline ruft ``hook`` für jedes Bild."""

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
        self.analyse_now = threading.Event()
        self.state = "warmup"  # warmup, capture, stopping, review, analyse, done, error
        self.progress = ""
        self.result: Optional[Result] = None
        self.started: Optional[datetime] = None
        self._t0: Optional[float] = None
        #: Ende der Lernphase (Bildzeit); Eingaben davor zählen nicht
        self._capture_t: Optional[float] = None
        self._t_now: Optional[float] = None
        self._pipe: Optional[VideoPipeline] = None
        #: wann der Abspieler die Bilder spätestens löscht
        self.delete_at: Optional[datetime] = None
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
            # auch mit dem Modell erst nach der Lernphase: Die Bewegungserkennung,
            # mit der verglichen wird, sieht vorher nichts
            if self.state == "warmup" and not pipe.detector.warming_up:
                self.state = "capture"
                self._capture_t = t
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

    #: Länge der Aufnahme in Sekunden (nach dem Ende der Aufnahme)
    duration = elapsed

    def add_key(self, key: str, at: Optional[float] = None) -> Optional[Label]:
        """Eingabe. Während der Aufnahme zum zuletzt verarbeiteten Bild, im
        Abspieler zur Videozeit ``at`` (Sekunden ab Beginn der Aufnahme)."""
        with self.lock:
            if self.state == "capture" and at is None:
                t = self._t_now
            elif self.state == "review" and at is not None and self._t0 is not None:
                if not -EDGE_S <= at <= self.elapsed + EDGE_S:
                    return None
                t = self._t0 + min(max(at, 0.0), self.elapsed)
            else:
                return None
            if t is None:
                return None
            label = label_for_key(key, t)
            if label is not None:
                self.labels.append(label)
            return label

    def remove_label(self, at: float) -> Optional[Label]:
        """Im Abspieler: löscht die Eingabe, die der Videozeit ``at`` am
        nächsten liegt, höchstens ``REMOVE_WINDOW_S`` entfernt."""
        with self.lock:
            if self.state != "review" or self._t0 is None or not self.labels:
                return None
            t = self._t0 + at
            nearest = min(self.labels, key=lambda lb: abs(lb.t - t))
            if abs(nearest.t - t) > REMOVE_WINDOW_S:
                return None
            self.labels.remove(nearest)
            return nearest

    def frame_at(self, at: float) -> Optional[bytes]:
        """Im Abspieler: gepuffertes Bild (JPEG) zur Videozeit ``at``."""
        with self.lock:
            if self.state != "review" or self._t0 is None:
                return None
            t = self._t0 + at
        return self.buffer.jpeg_at(t)

    def undo(self) -> Optional[Label]:
        """Nimmt die letzte Eingabe zurück, nur während der Aufnahme; im
        Abspieler löscht ``remove_label`` gezielt."""
        with self.lock:
            if self.state not in ("capture", "stopping") or not self.labels:
                return None
            return self.labels.pop()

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

    def review(self, hold_s: float = HOLD_HOURS * 3600) -> bool:
        """Abspieler: wartet nach der Aufnahme auf ``start_analysis``. Kommt
        sie nicht binnen ``hold_s``, werden die Bilder gelöscht; die Eingaben
        bleiben für die Auswertung. False, wenn es keine Bilder gibt."""
        with self.lock:
            if not len(self.buffer) or self._t0 is None:
                return False
            self.delete_at = datetime.now() + timedelta(seconds=hold_s)
            self.state = "review"
        log.info(
            "Aufnahme beendet. Eingaben im Browser nachtragen, dann 'Auswerten' (oder Strg+C). "
            "Ohne Auswertung werden die Bilder am %s gelöscht.",
            self.delete_at.strftime("%d.%m. um %H:%M Uhr"),
        )
        if not self.analyse_now.wait(hold_s):
            self.buffer.clear()
            log.info("Bildpuffer der Kalibrierung nach %.0f h ohne Auswertung gelöscht.", hold_s / 3600)
            self.notes.append(
                f"Die Bilder wurden nach {hold_s / 3600:g} Stunden ohne Auswertung gelöscht; "
                "nur die Live-Daten ausgewertet."
            )
        return True

    def start_analysis(self) -> None:
        """Knopf "Auswerten" im Abspieler."""
        self.analyse_now.set()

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
        interval = self._frame_interval()
        # nur wenn die Variante zum Modell wechselt; ein konfiguriertes Modell lief live schon in diesem Takt
        switches = uses_model(cfg.detector.method) and not uses_model(self.config.video.detector.method)
        probe = SpeedProbe(rec, interval) if switches and interval > 0 else None
        pipe = VideoPipeline(
            cfg, lambda _ev: None, threading.Event(), source=BufferSource(self.buffer), frame_hook=probe or rec
        )
        pipe.run()
        data = Dataset(rec.frames, rec.size, changes, control, rec.area_floor)
        if probe is not None and probe.slow:
            data.too_slow = True
            self.notes.append(
                f"Erkennungsmodell zu langsam ({DETECTOR_METHODS[cfg.detector.method]}): "
                f"{probe.seconds * 1000:.0f} ms je Bild bei Tag, die Aufnahme hatte "
                f"{interval * 1000:.0f} ms je Bild; nach {len(rec.frames)} Bildern abgebrochen."
            )
        return data

    def analyse(self) -> Result:
        with self.lock:
            self.state = "analyse"
        labels = self.counted_labels()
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

    def _runs(self) -> list[dict[str, Any]]:
        """Einstellungen der erneuten Auswertungen, zuerst die Kontrolle
        (unverändert), dann die anderen Erkennungen. Mit dem Erkennungsmodell
        allein wirkt das Hintergrundmodell nur nachts; ohne Nachtbilder
        entfallen dann seine Varianten."""
        v = self.config.video
        runs: list[dict[str, Any]] = [{}]
        if v.detector.method != "model" or any(f.night for f in self.recorder.frames):
            runs += [
                {"video.detector.var_threshold": round(v.detector.var_threshold * f, 1)} for f in VAR_THRESHOLD_FACTORS
            ]
        others = [{"video.detector.method": m} for m in DETECTOR_METHODS if m != v.detector.method]
        if uses_model(v.detector.method):
            return runs + others  # das Modell lief schon live
        try:
            # vorab laden: Scheitert erst die erneute Auswertung, entfielen alle
            ModelDetector(with_changes(self.config, {"video.detector.method": "model"}).video.model, [])
        except (ConfigError, ModelError) as e:
            self.notes.append(f"Erkennungsmodell nicht verglichen (für Pi 4/5 oder PC): {e}")
            return runs
        return runs + others

    def _frame_interval(self) -> float:
        """Mittlerer Abstand der aufgenommenen Bilder (Sekunden), 0 ohne Bilder."""
        frames = self.recorder.frames
        return (frames[-1].t - frames[0].t) / (len(frames) - 1) if len(frames) > 1 else 0.0

    def counted_labels(self) -> list[Label]:
        """Eingaben ab dem Ende der Lernphase. Davor erkennt die Bewegung
        nichts; Eingaben aus dem Abspieler in dieser Zeit wären für jede
        Einstellung verpasst und verzerrten den Vergleich mit dem Modell."""
        with self.lock:
            start = self._capture_t
            labels = list(self.labels)
        kept = [lb for lb in labels if start is not None and lb.t >= start]
        if len(kept) < len(labels):
            ended = "" if start is not None else " (sie endete nicht vor dem Ende der Aufnahme)"
            self.notes.append(f"{len(labels) - len(kept)} Eingaben aus der Lernphase am Anfang nicht gewertet{ended}.")
        return kept

    def _replays(self) -> list[Dataset]:
        """Kontrolle und Varianten; danach wird der Bildpuffer gelöscht.
        Scheitert eine, entfallen alle: Varianten ohne Kontrolle wären nicht
        vergleichbar, und die Live-Daten reichen für die Auswertung."""
        if not self.replay or self.buffer.closed:
            self.buffer.clear()
            return []
        runs = self._runs()
        found: list[Dataset] = []
        try:
            for i, changes in enumerate(runs, start=1):
                self.progress = f"Bilder erneut auswerten ({i}/{len(runs)}) …"
                found.append(self._replay(changes, control=not changes))
        except Exception as e:
            log.exception("Erneute Auswertung abgebrochen")
            self.notes.append(f"Erneute Auswertung abgebrochen ({e!r}); nur die Live-Daten ausgewertet.")
            found = []
        finally:
            self.buffer.clear()
            log.info("Bildpuffer der Kalibrierung gelöscht.")
        return found


def _clock() -> float:
    return time.monotonic()


class SpeedProbe:
    """``frame_hook``-Hülle für die erneute Auswertung mit dem Modell: misst
    bei Tag die Zeit je Bild (Lesen, Bewegung, Modell) und bricht ab, sobald
    sie im Mittel über ``limit`` Sekunden liegt. Dann sähe das Modell im
    Betrieb weniger Bilder als bei der Aufnahme."""

    def __init__(self, hook: Any, limit: float):
        self.hook = hook
        self.limit = limit
        self.total = 0.0
        self.n = 0
        self.slow = False
        self._last: Optional[float] = None

    @property
    def seconds(self) -> float:
        return self.total / self.n if self.n else 0.0

    def __call__(self, image: np.ndarray, detections: list[Detection], pipe: VideoPipeline) -> None:
        now = _clock()
        assert pipe.counter is not None
        if self._last is not None and not pipe.counter.night_mode:
            self.total += now - self._last
            self.n += 1
        self.hook(image, detections, pipe)
        if self.n >= SPEED_PROBE_FRAMES and self.seconds > self.limit:
            self.slow = True
            pipe.stop.set()
        self._last = _clock()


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
    editor: Optional[dict[str, Any]] = None
    # Ohne Eingaben wäre jede Zählung einer Sitzung ein Fehler
    keep = [i for i, r in enumerate(recordings) if r.labels]
    silent = [f"{r.name}: keine Eingaben, nicht abgestimmt." for r in recordings if not r.labels]
    if joint and silent:
        lines += ["", *silent]
    groups = [[g[i] for i in keep] for g in groups]
    recordings = groups[0]
    if keep:
        tuned = tune(config, groups)
        found, changes, editor = _suggestions(config, tuned)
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
        if len(tuned.variants) > 1:
            lines += [*report.variant_lines(tuned.variants, "live" if save else "Rohdaten"), ""]
        lines += [
            *found,
            *lost_kinds(tuned.before.matching, tuned.after.matching),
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
    return Result(text, toml, files, changes, editor, stamp)


def lost_kinds(before: Matching, after: Matching) -> list[str]:
    """Warnung je Typ, den die vorgeschlagenen Einstellungen höchstens noch
    halb so oft erkennen wie die bisherigen (z. B. Fahrräder unter einer
    größeren Mindestfläche)."""
    notes = []
    for kind, name in KIND_NAMES.items():
        was = sum(p.label.kind == kind for p in before.pairs)
        now = sum(p.label.kind == kind for p in after.pairs)
        if was >= 2 and now <= was / 2:
            notes.append(
                f"Achtung: {name} erkennt hupometer mit den vorgeschlagenen Einstellungen {now} statt {was} Mal. "
                "Im Browser lassen sich einzelne Änderungen abwählen."
            )
    return notes


def _suggestions(
    config: Config, tuned: TuneResult
) -> tuple[list[str], dict[str, tuple[Any, Any]], Optional[dict[str, Any]]]:
    """Tempo-Maßstab auf Basis der abgestimmten Einstellungen, Klassen auf
    Basis der bisherigen mit dem Tempo-Maßstab: Die Abstimmung kann kleine
    Fahrzeuge verlieren (größere Mindestfläche), ihre Größe braucht es für die
    Grenzen trotzdem. Alle Sitzungen haben dieselbe Bildgröße (``check_joint``)."""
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
    editor: Optional[dict[str, Any]] = None
    try:
        if final.video.detector.method == "model":
            notes.append("Klassen: bei Tag vom Erkennungsmodell (video.model), daher keine Grenzen nach Größe.")
        else:
            # gemessen mit den Einstellungen des Nutzers samt Tempo-Vorschlag, nicht mit den getunten
            measured = with_changes(config, speed.changes) if speed is not None and speed.changes else config
            matching = evaluate_all(measured, tuned.recordings).matching
            classes = suggest_classes(measured, matching, size)
            if classes is None:
                notes.append(
                    f"Klassen: kein Vorschlag – zu wenige markierte Fahrzeuge je Typ bei Tag (je mindestens "
                    f"{MIN_PER_CLASS}), oder die Typen sind nach Größe nicht zu trennen."
                )
            else:
                notes.append("Klassen: " + classes.note)
                final = with_changes(final, classes.changes)
            editor = class_editor(measured, matching, size, classes)
    except (ValueError, ConfigError) as e:
        log.exception("Klassen-Vorschlag gescheitert")
        classes = None
        notes.append(f"Klassen: Vorschlag nicht möglich ({e}).")
    changes = dict(tuned.changes)
    for path in [*(speed.changes if speed else {}), *(classes.changes if classes else {})]:
        old, new = get(config, path), get(final, path)
        if old != new:
            changes[path] = (old, new)
    return notes, {p: (_plain(o), _plain(n)) for p, (o, n) in changes.items()}, editor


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
                "b": [[d.x, d.y, d.w, d.h, d.area, *([d.label] if d.label else [])] for d in f.blobs],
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
            ("Erkennung (video.detector.method)", v.detector.method, first.detector.method),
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
            [Detection(*b[:4], area=float(b[4]), label=b[5] if len(b) > 5 else "") for b in f["b"]],
            {int(k): [Spot(*s) for s in v] for k, v in f["s"].items()},
        )
        for f in doc["frames"]
    ]
    size = (int(doc["size"][0]), int(doc["size"][1])) if doc["size"] else None
    floor = float(doc["config"]["video"]["detector"]["min_area_px"]) * AREA_FLOOR
    return doc["config"], labels, Dataset(frames, size, area_floor=floor)
