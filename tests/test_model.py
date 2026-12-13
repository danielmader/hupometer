"""Erkennungsmodell (YOLOX-nano) statt Bewegungserkennung bei Tag."""

import hashlib
import os

import numpy as np
import pytest

from hupometer.calibrate.labels import Label
from hupometer.config import ConfigError, load_config

SIZE = 416
ANCHORS = sum((SIZE // s) ** 2 for s in (8, 16, 32))  # 3549


def raw_output(*boxes):
    """Rohausgabe wie YOLOX (1, 3549, 85). ``boxes``: (Anker auf Schritt 8,
    Mitte x/y, Breite/Höhe im Modellbild, COCO-Klasse, Wert)."""
    out = np.zeros((1, ANCHORS, 85), np.float32)
    n = SIZE // 8
    for cx, cy, w, h, cls, score in boxes:
        gx, gy = int(cx // 8), int(cy // 8)
        i = gy * n + gx
        out[0, i, 0:2] = [cx / 8 - gx, cy / 8 - gy]
        out[0, i, 2:4] = [np.log(w / 8), np.log(h / 8)]
        out[0, i, 4] = 1.0
        out[0, i, 5 + cls] = score
    return out


#: Modell mit Lernphase von einem Bild, damit es ab dem zweiten Bild zählt
QUICK_WARMUP = {"method": "model", "warmup_frames": 1}


class FakeNet:
    def __init__(self, out):
        self.out = out
        self.blob = None

    def setInput(self, blob):  # noqa: N802 - Name wie in OpenCV
        self.blob = blob

    def forward(self):
        return self.out


def model_config(tmp_path, model=None, **video):
    path = tmp_path / "modell.onnx"
    path.write_bytes(b"x")
    return load_config(
        overrides={"video": {"detector": {"method": "model"}, "model": {"path": str(path), **(model or {})}, **video}}
    )


def detector(tmp_path, monkeypatch, out, **video):
    import cv2

    from hupometer.video.geometry import in_view
    from hupometer.video.model import ModelDetector

    net = FakeNet(out)
    monkeypatch.setattr(cv2.dnn, "readNetFromONNX", lambda _path: net)
    cfg = in_view(model_config(tmp_path, **video).video)
    return ModelDetector(cfg.model, cfg.roi.polygon), net


def test_method_is_motion_unless_set_and_must_be_known():
    assert load_config().video.detector.method == "motion"
    with pytest.raises(ConfigError, match="method"):
        load_config(overrides={"video": {"detector": {"method": "zauberei"}}})


def test_model_classes_must_be_classes_of_the_site():
    model = {"detector": {"method": "model"}}
    with pytest.raises(ConfigError, match="video.model.truck"):
        load_config(overrides={"video": {**model, "model": {"truck": "laster"}}})
    assert load_config(overrides={"video": {**model, "model": {"truck": ""}}}).video.model.truck == ""
    # Bewegungserkennung mit eigenen Klassen: die Klassen des Modells spielen keine Rolle
    own = {"classify": {"classes": [{"name": "klein", "max": 1500.0}, {"name": "gross"}]}}
    assert load_config(overrides={"video": own}).video.detector.method == "motion"


def test_boxes_come_back_in_image_pixels_with_the_class_of_the_site(tmp_path, monkeypatch):
    # Bild 320 x 240 -> Faktor 1,3 auf 416; Auto mit Mitte (84, 164), 40 x 24 im Modellbild
    det, net = detector(tmp_path, monkeypatch, raw_output((84, 164, 40, 24, 2, 0.9)))
    found = det.detect(np.zeros((240, 320, 3), np.uint8))
    assert net.blob.shape == (1, 3, SIZE, SIZE)
    assert len(found) == 1
    d = found[0]
    assert (d.x, d.y, d.w, d.h) == (round(64 / 1.3), round(152 / 1.3), round(40 / 1.3), round(24 / 1.3))
    assert d.label == "pkw" and d.area == d.w * d.h


def test_only_vehicles_above_the_threshold_count_once(tmp_path, monkeypatch):
    out = raw_output(
        (84, 164, 40, 24, 2, 0.9),  # Auto
        (92, 164, 40, 24, 2, 0.8),  # dasselbe Auto noch einmal (fällt durch NMS weg)
        (200, 100, 30, 60, 0, 0.9),  # Person: zählt nicht
        (300, 300, 30, 30, 7, 0.1),  # Lkw, zu unsicher
        (300, 200, 30, 20, 1, 0.7),  # Fahrrad
    )
    det, _ = detector(tmp_path, monkeypatch, out)
    labels = sorted(d.label for d in det.detect(np.zeros((240, 320, 3), np.uint8)))
    assert labels == ["pkw", "zweirad"]


def test_a_type_without_class_is_not_counted(tmp_path, monkeypatch):
    det, _ = detector(tmp_path, monkeypatch, raw_output((300, 200, 30, 20, 1, 0.7)), model={"bicycle": ""})
    assert det.detect(np.zeros((240, 320, 3), np.uint8)) == []


def test_only_objects_inside_the_evaluation_area(tmp_path, monkeypatch):
    # Auswertebereich: untere Bildhälfte; ein Auto oben (y 46), eines unten (y 192)
    out = raw_output((84, 60, 40, 24, 2, 0.9), (84, 250, 40, 24, 2, 0.9))
    det, _ = detector(tmp_path, monkeypatch, out, roi={"polygon": [[0, 0.5], [1, 0.5], [1, 1], [0, 1]]})
    found = det.detect(np.zeros((240, 320, 3), np.uint8))
    assert len(found) == 1 and found[0].y > 120


def test_missing_model_file_names_the_download_command(tmp_path):
    from hupometer.video.model import ModelDetector, ModelMissing

    cfg = load_config(overrides={"video": {"model": {"path": str(tmp_path / "fehlt.onnx")}}}).video
    with pytest.raises(ModelMissing, match="model-download"):
        ModelDetector(cfg.model, [])


def test_download_checks_the_checksum_and_leaves_nothing_behind(tmp_path):
    from hupometer.video.model import download

    source = tmp_path / "quelle.onnx"
    source.write_bytes(b"modell")
    good = hashlib.sha256(b"modell").hexdigest()
    target = tmp_path / "ziel" / "modell.onnx"
    download(source.as_uri(), good, target)
    assert target.read_bytes() == b"modell"
    with pytest.raises(ValueError, match="Prüfsumme"):
        download(source.as_uri(), "0" * 64, tmp_path / "falsch.onnx")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["quelle.onnx", "ziel"]


def test_track_class_is_the_most_frequent_model_class():
    from hupometer.video.counter import VehicleCounter
    from hupometer.video.detector import Detection
    from hupometer.video.tracker import Observation, Track

    counter = VehicleCounter(load_config().video, 320, 240, wall_clock=lambda t: t)
    tr = Track(1)
    for i, label in enumerate(["pkw", "lkw_bus", "pkw"]):
        tr.observations.append(Observation(float(i), Detection(10 * i, 10, 20, 10, 200.0, label), True))
    assert counter.track_class(tr, size=99999.0) == "pkw"
    tr.observations = [Observation(0.0, Detection(0, 0, 20, 10, 200.0), True)]
    assert counter.track_class(tr, size=99999.0) == "lkw_bus"  # ohne Modell nach Größe


def test_pipeline_counts_model_detections_by_day(tmp_path, monkeypatch):
    """Die Bewegungserkennung sieht nichts (gleichförmig graue Bilder), das Modell ein Auto."""
    _, cars = drive_model(tmp_path, monkeypatch)
    assert [c[2] for c in cars] == ["pkw"]


# ---------------------------------------------------------- Kalibrierung


class MovingCar(FakeNet):
    """Ein Auto fährt im Modellbild von links nach rechts durchs Bild."""

    def __init__(self):
        super().__init__(None)
        self.x = 20

    def forward(self):
        self.x += 12
        return raw_output((self.x, 200, 60, 30, 2, 0.9))


def drive_model(tmp_path, monkeypatch, frame_hook=None, n=40):
    """Pipeline mit dem Modell über ``n`` gleichförmig graue Bilder (die
    Bewegungserkennung sieht nichts). Rückgabe: Konfiguration und je
    Zählung (Zeit, Richtung, Klasse)."""
    import threading

    import cv2

    from hupometer.events import VehicleEvent
    from hupometer.video.pipeline import VideoPipeline
    from hupometer.video.source import Frame

    monkeypatch.setattr(cv2.dnn, "readNetFromONNX", lambda _path: MovingCar())
    config = model_config(tmp_path, night={"mode": "off"}, max_fps=0.0, detector=QUICK_WARMUP)
    events = []
    pipe = VideoPipeline(config.video, events.append, threading.Event(), source=object(), frame_hook=frame_hook)
    for i in range(n):
        pipe.process_frame(Frame(np.full((240, 320, 3), 90, np.uint8), i / 10))
    events += pipe.counter.finish()
    cars = [e for e in events if isinstance(e, VehicleEvent)]
    names = config.video.counting.direction_names
    return config, [
        (round(e.wall_time - pipe.wall_clock(0.0), 3), names.index(e.direction), e.vehicle_class) for e in cars
    ]


def test_recorded_model_boxes_replay_like_the_pipeline(tmp_path, monkeypatch):
    from hupometer.calibrate.replay import Recorder, simulate

    rec = Recorder(model_config(tmp_path).video)
    config, live = drive_model(tmp_path, monkeypatch, frame_hook=rec)
    assert rec.frames[0].blobs and rec.frames[0].blobs[0].label == "pkw"
    replayed = [(round(c.t, 3), c.direction, c.vehicle_class) for c in simulate(rec.frames, config.video, rec.size)]
    assert [c[2] for c in live] == ["pkw"]
    assert replayed == live


def test_saved_model_boxes_keep_their_class(tmp_path, monkeypatch):
    from hupometer.calibrate.replay import Dataset, Recorder
    from hupometer.calibrate.session import load_data, save_data

    rec = Recorder(model_config(tmp_path).video)
    config, _ = drive_model(tmp_path, monkeypatch, frame_hook=rec)
    path = tmp_path / "daten.json.gz"
    save_data(path, config, [Label(1.0, 0, "auto")], Dataset(rec.frames, rec.size))
    _, _, data = load_data(path)
    assert data.frames[5].blobs == rec.frames[5].blobs


def _comparison(tmp_path, monkeypatch, kind="auto"):
    """Live und Kontrolle mit Bewegungserkennung (sieht nichts), dazu die
    erneute Auswertung mit dem Modell; eine Eingabe 0,8 s nach dem Auto."""
    from dataclasses import replace

    from hupometer.calibrate.replay import Dataset, Recorder
    from hupometer.calibrate.tune import Recording

    rec = Recorder(model_config(tmp_path).video)
    config, live = drive_model(tmp_path, monkeypatch, frame_hook=rec)
    motion = with_motion(config)
    seen = Dataset(rec.frames, rec.size, {"video.detector.method": "model"})
    blind = [replace(f, blobs=[]) for f in rec.frames]
    labels = [Label(live[0][0] + 0.8, live[0][1], kind)]
    groups = [
        [Recording(Dataset(blind, rec.size), labels)],
        [Recording(Dataset(blind, rec.size, control=True), labels)],
        [Recording(seen, labels)],
    ]
    return motion, groups


def with_motion(config):
    from hupometer.calibrate.tune import with_changes

    return with_changes(config, {"video.detector.method": "motion"})


def test_tuning_takes_the_model_when_it_matches_the_human_better(tmp_path, monkeypatch):
    from hupometer.calibrate.tune import tune

    motion, groups = _comparison(tmp_path, monkeypatch)
    tuned = tune(motion, groups)
    assert tuned.changes["video.detector.method"] == ("motion", "model")
    assert [round(v.score, 2) for v in tuned.variants] == [0.0, 0.0, 1.0]


def test_report_compares_motion_and_model_and_checks_the_type(tmp_path, monkeypatch):
    from datetime import datetime

    from hupometer.calibrate.session import analyse

    motion, groups = _comparison(tmp_path, monkeypatch, kind="lkw_bus")
    text = analyse(motion, groups, tmp_path / "out", datetime(2026, 12, 12, 16, 0)).text
    assert "Erkennung im Vergleich" in text
    assert "Klassen: bei Tag vom Erkennungsmodell" in text
    assert "  Modell (erneut ausgewertet): 100%" in text
    assert "  Bewegung (live): 0%" in text
    assert "Typ richtig bei Tag: 0 von 1" in text


def test_calibration_compares_with_the_model_when_the_file_is_there(tmp_path, monkeypatch):
    import cv2

    from hupometer.calibrate.replay import Dataset
    from hupometer.calibrate.session import CalibrationSession

    monkeypatch.setattr(cv2.dnn, "readNetFromONNX", lambda _path: FakeNet(raw_output()))

    def runs(config):
        session = CalibrationSession(config, minutes=1, out_dir=tmp_path)
        session.buffer.add(0.0, np.zeros((8, 8, 3), np.uint8))
        seen = []
        monkeypatch.setattr(
            session, "_replay", lambda changes, control=False: seen.append(changes) or Dataset([], None, changes)
        )
        session._replays()
        return seen, session.notes

    seen, _ = runs(with_motion(model_config(tmp_path)))
    assert {"video.detector.method": "model"} in seen
    seen, notes = runs(load_config(overrides={"video": {"model": {"path": str(tmp_path / "fehlt.onnx")}}}))
    assert all("video.detector.method" not in c for c in seen)
    assert any("model-download" in n for n in notes)
    seen, _ = runs(model_config(tmp_path))
    assert {"video.detector.method": "motion"} in seen


# ------------------------------------------------------------ Kommandos


def fake_download(monkeypatch, content=b"modell"):
    """Download ohne Netz: schreibt ``content`` und merkt sich die Aufrufe;
    die Prüfsumme passt zu ``content``."""
    from hupometer.video import model

    calls = []

    def download(url, sha, target):
        calls.append((url, sha, target))
        target.write_bytes(content)

    monkeypatch.setattr(model, "download", download)
    monkeypatch.setattr(model, "MODEL_SHA256", hashlib.sha256(content).hexdigest())
    return calls


def test_model_download_loads_to_the_configured_place(tmp_path, monkeypatch):
    from hupometer import cli
    from hupometer.video import model

    calls = fake_download(monkeypatch)
    site = tmp_path / "standort.toml"
    site.write_text(f'[video.model]\npath = "{tmp_path / "m.onnx"}"\n', encoding="utf-8")
    assert cli.main(["-c", str(site), "model-download"]) == 0
    assert calls == [(model.MODEL_URL, model.MODEL_SHA256, tmp_path / "m.onnx")]


def test_model_download_enters_the_path_and_loads_only_once(tmp_path, monkeypatch, capsys):
    from hupometer import cli

    calls = fake_download(monkeypatch)
    site = tmp_path / "standort.toml"
    site.write_text('# Mein Standort\n[site]\nname = "Test"  # bleibt\n', encoding="utf-8")
    target = tmp_path / "x.onnx"
    assert cli.main(["-c", str(site), "model-download", "--to", str(target)]) == 0
    assert load_config(site).video.model.path == str(target)
    assert "# Mein Standort" in site.read_text("utf-8") and "# bleibt" in site.read_text("utf-8")
    assert "eingetragen" in capsys.readouterr().out
    # zweite Standortdatei: dieselbe Modelldatei, kein zweiter Download
    other = tmp_path / "zweiter.toml"
    other.write_text("", encoding="utf-8")
    assert cli.main(["-c", str(other), "model-download", "--to", str(target)]) == 0
    assert len(calls) == 1 and load_config(other).video.model.path == str(target)
    assert "schon vorhanden" in capsys.readouterr().out


def test_model_download_leaves_the_same_path_alone(tmp_path, monkeypatch, capsys):
    from hupometer import cli

    fake_download(monkeypatch)
    monkeypatch.chdir(tmp_path)
    site = tmp_path / "standort.toml"
    text = '[video.model]\npath = "modelle/m.onnx"\n'
    site.write_text(text, encoding="utf-8")
    (tmp_path / "modelle").mkdir()
    assert cli.main(["-c", str(site), "model-download", "--to", "modelle/m.onnx"]) == 0
    assert site.read_text("utf-8") == text and "eingetragen" not in capsys.readouterr().out


@pytest.mark.skipif(os.geteuid() == 0, reason="root darf auch in gesperrte Ordner schreiben")
def test_model_download_only_hints_when_it_cannot_enter_the_path(tmp_path, monkeypatch, capsys):
    from hupometer import cli

    fake_download(monkeypatch)
    monkeypatch.delenv(cli.ENV_CONFIG, raising=False)
    monkeypatch.setattr(cli, "DEFAULT_CONFIG", tmp_path / "fehlt.toml")
    target = tmp_path / "x.onnx"
    assert cli.main(["model-download", "--to", str(target)]) == 0
    assert f'path = "{target}"' in capsys.readouterr().out
    locked = tmp_path / "gesperrt"
    locked.mkdir()
    site = locked / "standort.toml"
    site.write_text("", encoding="utf-8")
    locked.chmod(0o555)
    try:
        assert cli.main(["-c", str(site), "model-download", "--to", str(target)]) == 0
    finally:
        locked.chmod(0o755)
    out = capsys.readouterr().out
    assert "nicht eintragen" in out and f'path = "{target}"' in out
    assert site.read_text("utf-8") == ""


def test_run_without_model_file_names_the_download_command(tmp_path, capsys):
    from hupometer import cli

    site = tmp_path / "standort.toml"
    site.write_text(
        f'[video.detector]\nmethod = "model"\n[video.model]\npath = "{tmp_path / "fehlt.onnx"}"\n', encoding="utf-8"
    )
    assert cli.main(["-c", str(site), "run", "--video-file", str(tmp_path / "v.avi"), "--db", str(tmp_path / "d")]) == 1
    assert "model-download" in capsys.readouterr().err


def test_check_names_the_model_and_its_time_per_image(tmp_path, monkeypatch, capsys):
    import cv2

    from hupometer.tools.check import Checker

    net = CountingNet()
    monkeypatch.setattr(cv2.dnn, "readNetFromONNX", lambda _path: net)
    checker = Checker(model_config(tmp_path), None)
    checker.check_model()
    out = capsys.readouterr().out
    assert "ms pro Bild" in out and "Prüfsumme weicht ab" in out and not checker.failed
    assert net.calls >= 6  # Probelauf beim Laden und die gemessenen Bilder, trotz Lernphase

    checker = Checker(
        load_config(overrides={"video": {"detector": {"method": "model"}, "model": {"path": "/x"}}}), None
    )
    checker.check_model()
    assert checker.failed and "model-download" in capsys.readouterr().out


def test_sessions_with_another_detection_are_not_tuned_together(tmp_path):
    from hupometer.calibrate.replay import Dataset
    from hupometer.calibrate.session import check_joint

    data = Dataset([], (320, 240))
    with pytest.raises(ValueError, match="video.detector.method"):
        check_joint([load_config(), model_config(tmp_path)], [data, data])


def test_an_unreadable_or_foreign_model_file_is_refused_with_a_message(tmp_path, monkeypatch, capsys):
    import cv2

    from hupometer import cli
    from hupometer.tools.check import Checker
    from hupometer.video.model import ModelDetector, ModelError

    cfg = model_config(tmp_path)
    with pytest.raises(ModelError, match="nicht lesbar"):
        ModelDetector(cfg.video.model, [])  # die Datei enthält nur "x"
    checker = Checker(cfg, None)
    checker.check_model()
    assert checker.failed
    # lesbar, aber kein YOLOX: andere Ausgabe
    monkeypatch.setattr(cv2.dnn, "readNetFromONNX", lambda _path: FakeNet(np.zeros((1, 10, 2), np.float32)))
    with pytest.raises(ModelError, match="YOLOX"):
        ModelDetector(cfg.video.model, [])
    site = tmp_path / "standort.toml"
    site.write_text(
        f'[video.detector]\nmethod = "model"\n[video.model]\npath = "{cfg.video.model.path}"\n', encoding="utf-8"
    )
    assert cli.main(["-c", str(site), "run", "--video-file", str(tmp_path / "v.avi"), "--db", str(tmp_path / "d")]) == 1
    assert "YOLOX" in capsys.readouterr().err


class CountingNet(FakeNet):
    def __init__(self):
        super().__init__(raw_output())
        self.calls = 0

    def forward(self):
        self.calls += 1
        return self.out


def test_by_night_the_lights_count_and_the_model_rests(tmp_path, monkeypatch):
    import threading

    import cv2

    from hupometer.video.pipeline import VideoPipeline
    from hupometer.video.source import Frame

    net = CountingNet()
    monkeypatch.setattr(cv2.dnn, "readNetFromONNX", lambda _path: net)
    config = model_config(tmp_path, night={"brightness_window_s": 0.01}, max_fps=0.0, detector=QUICK_WARMUP)
    pipe = VideoPipeline(config.video, lambda _ev: None, threading.Event(), source=object())
    at_start = net.calls
    modes = []
    for i, level in enumerate([90] * 5 + [10] * 5 + [90] * 5):
        pipe.process_frame(Frame(np.full((240, 320, 3), level, np.uint8), i / 10))
        modes.append(pipe.counter.night_mode)
    assert modes == [False] * 5 + [True] * 5 + [False] * 5
    assert net.calls - at_start == 10


def test_the_preview_says_it_learns_while_the_model_waits_for_the_warmup(tmp_path, monkeypatch):
    import threading

    import cv2

    from hupometer.video import overlay
    from hupometer.video.pipeline import VideoPipeline
    from hupometer.video.source import Frame

    monkeypatch.setattr(cv2.dnn, "readNetFromONNX", lambda _path: CountingNet())
    config = model_config(tmp_path, night={"mode": "off"}, max_fps=0.0, detector={**QUICK_WARMUP, "warmup_frames": 5})
    pipe = VideoPipeline(config.video, lambda _ev: None, threading.Event(), source=object())
    assert pipe.model is not None
    image = np.full((240, 320, 3), 90, np.uint8)
    pipe.process_frame(Frame(image, 0.0))
    texts = []
    monkeypatch.setattr(overlay._Canvas, "text", lambda _self, text, _org, _color=None: texts.append(text))
    overlay.draw_overlay(image.copy(), [], pipe)
    assert any("lerne Hintergrund" in t for t in texts)


def test_with_the_model_only_night_images_are_replayed_with_other_background_models(tmp_path, monkeypatch):
    from hupometer.calibrate.replay import Dataset, FrameData
    from hupometer.calibrate.session import CalibrationSession

    def runs(night):
        session = CalibrationSession(model_config(tmp_path), minutes=1, out_dir=tmp_path)
        session.buffer.add(0.0, np.zeros((8, 8, 3), np.uint8))
        session.recorder.frames = [FrameData(0.0, False), FrameData(0.1, night)]
        seen = []
        monkeypatch.setattr(
            session, "_replay", lambda changes, control=False: seen.append(changes) or Dataset([], None, changes)
        )
        session._replays()
        return seen

    assert not any("video.detector.var_threshold" in c for c in runs(night=False))
    assert sum("video.detector.var_threshold" in c for c in runs(night=True)) == 2


def test_a_model_slower_than_the_frame_rate_stops_early_and_is_not_suggested(tmp_path, monkeypatch):
    import cv2

    from hupometer.calibrate import session as session_module

    monkeypatch.setattr(cv2.dnn, "readNetFromONNX", lambda _path: FakeNet(raw_output()))
    session = session_with_frames(tmp_path, with_motion(model_config(tmp_path)), n=80, fps=10)
    clock = iter(range(0, 100_000, 200))  # jedes Bild braucht 200 ms
    monkeypatch.setattr(session_module, "_clock", lambda: next(clock) / 1000)
    found = session._replays()
    model = next(d for d in found if d.changes == {"video.detector.method": "model"})
    # mit "hybrid" läuft das Modell ebenso in jedem Bild
    assert {d.changes.get("video.detector.method") for d in found if d.too_slow} == {"model", "hybrid"}
    assert len(model.frames) < 80  # abgebrochen, ohne den ganzen Puffer abzuspielen
    assert any("200 ms" in n for n in session.notes)


def session_with_frames(tmp_path, config, n, fps, night=False):
    from hupometer.calibrate.replay import FrameData
    from hupometer.calibrate.session import CalibrationSession

    session = CalibrationSession(config, minutes=1, out_dir=tmp_path)
    for i in range(n):
        session.buffer.add(i / fps, np.full((240, 320, 3), 10 if night else 90, np.uint8))
    session.recorder.frames = [FrameData(i / fps, night) for i in range(n)]
    return session


def test_a_broken_model_file_leaves_the_other_replays(tmp_path, monkeypatch):
    from hupometer.calibrate.replay import Dataset

    config = with_motion(model_config(tmp_path))  # die Modelldatei enthält nur "x"
    session = session_with_frames(tmp_path, config, n=3, fps=10)
    seen = []
    monkeypatch.setattr(
        session, "_replay", lambda changes, control=False: seen.append(changes) or Dataset([], None, changes)
    )
    assert len(session._replays()) == 3
    assert all("video.detector.method" not in c for c in seen)
    assert any("nicht lesbar" in n for n in session.notes)


def test_calibration_waits_for_the_background_also_with_the_model(tmp_path, monkeypatch):
    """Sonst sähe der Vergleich mit der Bewegungserkennung Eingaben aus einer
    Zeit, in der sie noch nichts erkennen konnte."""
    import cv2

    from hupometer.calibrate.session import CalibrationSession
    from hupometer.video.source import Frame

    monkeypatch.setattr(cv2.dnn, "readNetFromONNX", lambda _path: FakeNet(raw_output()))
    config = model_config(tmp_path, max_fps=0.0, detector={"method": "model", "warmup_frames": 3})
    session = CalibrationSession(config, minutes=1, out_dir=tmp_path)
    pipe = session.pipeline(source=object())
    states = []
    for i in range(5):
        pipe.process_frame(Frame(np.full((240, 320, 3), 90, np.uint8), i / 10))
        states.append(session.state)
    assert states == ["warmup", "warmup", "capture", "capture", "capture"]
    # Eingaben aus dem Abspieler vor dem Ende der Lernphase zählen nicht
    session.labels = [Label(0.1, 0, "auto"), Label(0.3, 0, "auto")]
    assert session.counted_labels() == [Label(0.3, 0, "auto")]
    assert any("Lernphase" in n for n in session.notes)


def test_without_an_end_of_the_warmup_no_input_counts(tmp_path):
    from hupometer.calibrate.session import CalibrationSession

    session = CalibrationSession(load_config(), minutes=1, out_dir=tmp_path)
    session.labels = [Label(0.1, 0, "auto")]
    assert session.counted_labels() == []
    assert any("Lernphase" in n for n in session.notes)


def test_the_model_counts_only_after_the_warmup_like_the_motion(tmp_path, monkeypatch):
    import threading

    import cv2

    from hupometer.video.pipeline import VideoPipeline
    from hupometer.video.source import Frame

    net = CountingNet()
    monkeypatch.setattr(cv2.dnn, "readNetFromONNX", lambda _path: net)
    config = model_config(tmp_path, max_fps=0.0, detector={"method": "model", "warmup_frames": 3})
    pipe = VideoPipeline(config.video, lambda _ev: None, threading.Event(), source=object())
    at_start = net.calls
    for i in range(5):
        pipe.process_frame(Frame(np.full((240, 320, 3), 90, np.uint8), i / 10))
    assert net.calls - at_start == 3  # Bild 3, 4 und 5


def test_the_configured_model_is_not_judged_by_its_own_pace(tmp_path, monkeypatch):
    import cv2

    from hupometer.calibrate import session as session_module

    monkeypatch.setattr(cv2.dnn, "readNetFromONNX", lambda _path: FakeNet(raw_output()))
    session = session_with_frames(tmp_path, model_config(tmp_path), n=80, fps=10)
    clock = iter(range(0, 100_000, 200))
    monkeypatch.setattr(session_module, "_clock", lambda: next(clock) / 1000)
    assert not any(d.too_slow for d in session._replays())


def test_model_error_comes_without_numpy():
    import subprocess
    import sys

    from hupometer.config import ModelError
    from hupometer.video import model

    assert model.ModelError is ModelError and issubclass(model.ModelMissing, ModelError)
    code = "import sys, hupometer.cli; assert 'numpy' not in sys.modules"
    subprocess.run([sys.executable, "-c", code], check=True)


def test_a_too_slow_model_never_wins_but_is_listed(tmp_path, monkeypatch):
    from dataclasses import replace

    from hupometer.calibrate.report import variant_lines
    from hupometer.calibrate.tune import tune

    motion, groups = _comparison(tmp_path, monkeypatch)
    groups[2] = [replace(r, data=replace(r.data, too_slow=True)) for r in groups[2]]
    tuned = tune(motion, groups)
    assert "video.detector.method" not in tuned.changes
    line = next(x for x in variant_lines(tuned.variants, "live") if x.startswith("  Modell"))
    assert "zu langsam" in line and "%" not in line


def test_motion_can_win_over_the_model_with_its_own_settings(tmp_path, monkeypatch):
    from dataclasses import replace

    from hupometer.calibrate.replay import Dataset
    from hupometer.calibrate.tune import Recording, tune

    _, groups = _comparison(tmp_path, monkeypatch)
    model = model_config(tmp_path)
    seen = groups[2][0].data
    # Bewegung sieht dasselbe Auto, aber als kleine Fläche (unter min_area_px)
    small = [replace(f, blobs=[replace(b, label="") for b in f.blobs]) for f in seen.frames]
    area = min(b.area for f in small for b in f.blobs)
    labels = groups[0][0].labels
    motion = Dataset(small, seen.size, {"video.detector.method": "motion"}, area_floor=0.0)
    blind = Dataset([replace(f, blobs=[]) for f in seen.frames], seen.size)
    control = Dataset(blind.frames, seen.size, control=True)
    tuned = tune(
        replace_area(model, area * 1.5),
        [[Recording(blind, labels)], [Recording(control, labels)], [Recording(motion, labels)]],
    )
    assert tuned.changes["video.detector.method"] == ("model", "motion")
    assert "video.detector.min_area_px" in tuned.changes


def replace_area(config, area):
    from hupometer.calibrate.tune import with_changes

    return with_changes(config, {"video.detector.min_area_px": area})


def test_model_variant_is_left_out_when_the_classes_do_not_fit(tmp_path, monkeypatch):
    from hupometer.calibrate.replay import Dataset
    from hupometer.calibrate.session import CalibrationSession

    path = tmp_path / "m.onnx"
    path.write_bytes(b"x")
    own = {"classify": {"classes": [{"name": "klein", "max": 1500.0}, {"name": "gross"}]}, "model": {"path": str(path)}}
    session = CalibrationSession(load_config(overrides={"video": own}), minutes=1, out_dir=tmp_path)
    session.buffer.add(0.0, np.zeros((8, 8, 3), np.uint8))
    seen = []
    monkeypatch.setattr(
        session, "_replay", lambda changes, control=False: seen.append(changes) or Dataset([], None, changes)
    )
    assert len(session._replays()) == 3
    assert all("video.detector.method" not in c for c in seen)
    assert any("video.model" in n for n in session.notes)


@pytest.mark.skipif(os.geteuid() == 0, reason="root darf jede Datei lesen")
def test_model_download_reports_an_unreadable_model_file(tmp_path, capsys):
    from hupometer import cli

    target = tmp_path / "m.onnx"
    target.write_bytes(b"x")
    target.chmod(0o000)
    try:
        assert cli.main(["model-download", "--to", str(target)]) == 1
    finally:
        target.chmod(0o644)
    assert "Fehler" in capsys.readouterr().err


def test_model_download_only_hints_when_the_site_file_cannot_take_the_path(tmp_path, monkeypatch, capsys):
    from hupometer import cli
    from hupometer.tools import site_file

    def unreadable(*_args):
        raise ValueError("Wert in der Standortdatei endet nicht")

    fake_download(monkeypatch)
    monkeypatch.setattr(site_file, "set_value", unreadable)
    site = tmp_path / "standort.toml"
    site.write_text("", encoding="utf-8")
    target = tmp_path / "x.onnx"
    assert cli.main(["-c", str(site), "model-download", "--to", str(target)]) == 0
    assert "Konnte den Pfad nicht eintragen" in capsys.readouterr().out


def test_model_download_reports_a_broken_connection(tmp_path, monkeypatch, capsys):
    import http.client

    from hupometer import cli
    from hupometer.video import model

    def broken(*_args):
        raise http.client.IncompleteRead(b"")

    monkeypatch.setattr(model, "download", broken)
    assert cli.main(["model-download", "--to", str(tmp_path / "m.onnx")]) == 1
    assert "Fehler" in capsys.readouterr().err
