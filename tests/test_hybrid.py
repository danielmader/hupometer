"""Dritte Erkennung "hybrid": Bewegung zählt, das Modell nennt den Typ; und
das Umschalten der Erkennung in der Vorschau ohne Neustart."""

import threading

import numpy as np
import pytest

from hupometer.config import ConfigError, load_config

from .test_model import FakeNet, MovingCar, model_config, raw_output


class FollowingNet(FakeNet):
    """Modell, das das dunkle Rechteck im Modellbild als Auto erkennt."""

    def __init__(self):
        super().__init__(None)

    def forward(self):
        dark = np.argwhere(self.blob[0, 0] < 50) if self.blob is not None else np.empty((0, 2))
        if not len(dark):
            return raw_output()
        (y0, x0), (y1, x1) = dark.min(0), dark.max(0)
        return raw_output(((x0 + x1) / 2, (y0 + y1) / 2, x1 - x0 + 1, y1 - y0 + 1, 2, 0.9))


def frames_with_a_dark_car(n_still=8, n_moving=40):
    """Graues Bild, dann fährt ein dunkles Rechteck von links nach rechts
    über die Zähllinie (Mitte des Bildes)."""
    from hupometer.video.source import Frame

    t = 0.0
    for _ in range(n_still):
        yield Frame(np.full((240, 320, 3), 90, np.uint8), t)
        t += 0.1
    for k in range(n_moving):
        img = np.full((240, 320, 3), 90, np.uint8)
        x = 10 + 7 * k
        img[140:170, x : x + 50] = 20
        yield Frame(img, t)
        t += 0.1


def pipeline(config, monkeypatch, net):
    import cv2

    from hupometer.video.pipeline import VideoPipeline

    monkeypatch.setattr(cv2.dnn, "readNetFromONNX", lambda _path: net)
    events = []
    pipe = VideoPipeline(config.video, events.append, threading.Event(), source=object())
    return pipe, events


def hybrid_config(tmp_path, **detector):
    return model_config(
        tmp_path, night={"mode": "off"}, max_fps=0.0, detector={"method": "hybrid", "warmup_frames": 5, **detector}
    )


def counted(events):
    from hupometer.events import VehicleEvent

    return [e.vehicle_class for e in events if isinstance(e, VehicleEvent)]


def test_method_hybrid_is_known():
    assert load_config(overrides={"video": {"detector": {"method": "hybrid"}}}).video.detector.method == "hybrid"
    with pytest.raises(ConfigError, match="hybrid"):
        load_config(overrides={"video": {"detector": {"method": "zauberei"}}})


def test_a_motion_box_takes_the_class_of_the_model_box_it_overlaps():
    from hupometer.video.detector import Detection
    from hupometer.video.model import label_by_model

    moving = [Detection(100, 100, 60, 30, 1500.0), Detection(10, 10, 20, 10, 200.0)]
    found = [Detection(105, 102, 50, 26, 1300.0, "pkw"), Detection(200, 200, 40, 40, 1600.0, "lkw_bus")]
    named = label_by_model(moving, found)
    assert [d.label for d in named] == ["pkw", ""]
    assert (named[0].x, named[0].y, named[0].w, named[0].h, named[0].area) == (100, 100, 60, 30, 1500.0)


def test_a_small_motion_box_inside_a_large_model_box_keeps_no_type():
    """Ein Radfahrer vor einem parkenden Auto, das das Modell sieht, ist kein Auto."""
    from hupometer.video.detector import Detection
    from hupometer.video.model import label_by_model

    cyclist = Detection(120, 110, 20, 30, 500.0)
    parked = Detection(80, 90, 120, 60, 7200.0, "pkw")
    assert label_by_model([cyclist], [parked])[0].label == ""


def test_a_motion_box_with_a_long_shadow_keeps_the_type_of_the_vehicle_in_it():
    """Hartes Licht: der Schatten gehört zur bewegten Fläche, der Rahmen ist
    doppelt so breit und hoch wie das Auto, das das Modell sieht. Ein
    Nachbarrahmen mit etwas Überdeckung nimmt ihm den Typ nicht."""
    from hupometer.video.detector import Detection
    from hupometer.video.model import label_by_model

    with_shadow = Detection(100, 100, 80, 40, 3200.0)
    car = Detection(105, 105, 40, 20, 800.0, "pkw")
    neighbour = Detection(140, 90, 60, 40, 2400.0, "lkw_bus")
    assert label_by_model([with_shadow], [car])[0].label == "pkw"
    assert label_by_model([with_shadow], [neighbour, car])[0].label == "pkw"


def test_a_model_box_inside_counts_down_to_15_percent_of_the_motion_box():
    from hupometer.video.detector import Detection
    from hupometer.video.model import label_by_model

    moving = Detection(100, 100, 100, 50, 5000.0)
    assert label_by_model([moving], [Detection(130, 115, 40, 20, 800.0, "pkw")])[0].label == "pkw"  # 16 %
    assert label_by_model([moving], [Detection(130, 115, 40, 18, 720.0, "pkw")])[0].label == ""  # 14,4 %


def test_a_small_parked_vehicle_inside_a_passing_truck_gives_no_type():
    """Das Modell übersieht den Lkw, sieht aber ein parkendes Auto, das ganz
    in dessen bewegtem Rahmen liegt."""
    from hupometer.video.detector import Detection
    from hupometer.video.model import label_by_model

    truck = Detection(50, 80, 200, 70, 14000.0)
    parked = Detection(120, 110, 40, 20, 800.0, "pkw")
    assert label_by_model([truck], [parked])[0].label == ""


def test_hybrid_counts_what_moves_and_names_its_type(tmp_path, monkeypatch):
    pipe, events = pipeline(hybrid_config(tmp_path), monkeypatch, FollowingNet())
    for frame in frames_with_a_dark_car():
        pipe.process_frame(frame)
    assert pipe.counter is not None
    events += pipe.counter.finish()
    assert counted(events) == ["pkw"]


def test_hybrid_counts_only_what_also_moves(tmp_path, monkeypatch):
    """Das Modell sieht ein fahrendes Auto, die Bewegungserkennung nichts
    (gleichförmig graue Bilder): Mit "model" zählt es, mit "hybrid" nicht."""
    from hupometer.calibrate.tune import with_changes

    config = hybrid_config(tmp_path)
    found = {}
    for method in ("model", "hybrid"):
        pipe, events = pipeline(with_changes(config, {"video.detector.method": method}), monkeypatch, MovingCar())
        for frame in frames_with_a_dark_car(n_still=48, n_moving=0):
            pipe.process_frame(frame)
        assert pipe.counter is not None
        found[method] = counted(events + pipe.counter.finish())
    assert found == {"model": ["pkw"], "hybrid": []}


def test_switching_the_method_keeps_the_counts_of_each_apart(tmp_path, monkeypatch):
    from hupometer.calibrate.tune import with_changes
    from hupometer.video.source import Frame

    config = with_changes(hybrid_config(tmp_path), {"video.detector.method": "motion"})
    pipe, events = pipeline(config, monkeypatch, FollowingNet())
    frames = list(frames_with_a_dark_car())
    for frame in frames[:4]:
        pipe.process_frame(frame)
    assert pipe.model is None  # erst beim Umschalten geladen
    pipe.set_method("hybrid")
    for frame in frames[4:]:
        pipe.process_frame(frame)
    pipe.set_method("motion")
    pipe.process_frame(Frame(np.full((240, 320, 3), 90, np.uint8), frames[-1].t + 0.1))  # schließt die Spur ab
    stats = {s.method: s for s in pipe.method_stats()}
    assert sum(stats["hybrid"].totals.values()) == 1 and sum(stats["motion"].totals.values()) == 0
    assert stats["hybrid"].seconds == pytest.approx(4.4)  # 44 Bilder im Abstand 0,1 s
    assert stats["motion"].seconds == pytest.approx(0.4)
    assert pipe.counter is not None and pipe.counter.totals == stats["motion"].totals


def test_switching_to_the_model_without_its_file_is_refused(tmp_path, monkeypatch):
    from hupometer.config import ModelError

    config = load_config(
        overrides={"video": {"model": {"path": str(tmp_path / "fehlt.onnx")}, "night": {"mode": "off"}}}
    )
    pipe, _ = pipeline(config, monkeypatch, FakeNet(raw_output()))
    with pytest.raises(ModelError, match="model-download"):
        pipe.set_method("model")
    assert pipe.method == "motion"
    with pytest.raises(ValueError, match="zauberei"):
        pipe.set_method("zauberei")


def test_recorded_hybrid_boxes_replay_like_the_pipeline(tmp_path, monkeypatch):
    from hupometer.calibrate.replay import Recorder, simulate

    config = hybrid_config(tmp_path)
    rec = Recorder(config.video)
    pipe, events = pipeline(config, monkeypatch, FollowingNet())
    pipe.frame_hook = rec
    for frame in frames_with_a_dark_car():
        pipe.process_frame(frame)
    assert pipe.counter is not None
    events += pipe.counter.finish()
    assert any(b.label == "pkw" for f in rec.frames for b in f.blobs)
    assert [c.vehicle_class for c in simulate(rec.frames, config.video, rec.size)] == counted(events) == ["pkw"]


def test_calibration_compares_hybrid_when_the_model_file_is_there(tmp_path, monkeypatch):
    import cv2

    from hupometer.calibrate.replay import Dataset
    from hupometer.calibrate.session import CalibrationSession
    from hupometer.calibrate.tune import with_changes

    monkeypatch.setattr(cv2.dnn, "readNetFromONNX", lambda _path: FakeNet(raw_output()))

    def runs(config):
        session = CalibrationSession(config, minutes=1, out_dir=tmp_path)
        session.buffer.add(0.0, np.zeros((8, 8, 3), np.uint8))
        seen = []
        monkeypatch.setattr(
            session, "_replay", lambda changes, control=False: seen.append(changes) or Dataset([], None, changes)
        )
        session._replays()
        return [c.get("video.detector.method") for c in seen if "video.detector.method" in c]

    model = model_config(tmp_path)
    assert sorted(runs(with_changes(model, {"video.detector.method": "motion"}))) == ["hybrid", "model"]
    assert sorted(runs(model)) == ["hybrid", "motion"]
    assert sorted(runs(with_changes(model, {"video.detector.method": "hybrid"}))) == ["model", "motion"]


def test_the_preview_switches_the_method_and_shows_the_counts_of_each(tmp_path):
    import http.client
    import json
    from http.server import ThreadingHTTPServer

    from hupometer.tools.preview_server import FrameStore, make_handler

    switched = []

    def switch(method):
        if method == "model":
            raise ValueError("Modelldatei fehlt")
        switched.append(method)
        return f"Erkennung: {method}"

    state = {"active": "motion", "methods": [{"method": "motion", "name": "Bewegung", "seconds": 3.0, "totals": {}}]}
    handler = make_handler(FrameStore(), dict, methods=lambda: state, switch=switch)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def call(method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
        conn.request(method, path, body, headers or {})
        r = conn.getresponse()
        raw = r.read()
        data = json.loads(raw) if r.getheader("Content-Type") == "application/json" else raw
        conn.close()
        return r.status, data

    try:
        assert call("GET", "/methods") == (200, state)
        hdr = {"X-Hupometer": "1"}
        assert call("POST", "/method", json.dumps({"method": "hybrid"}).encode(), hdr)[0] == 200
        status, answer = call("POST", "/method", json.dumps({"method": "model"}).encode(), hdr)
        assert status == 400 and "Modelldatei" in answer["message"]
        assert call("POST", "/method", json.dumps({"method": "hybrid"}).encode())[0] == 403
    finally:
        server.shutdown()
    assert switched == ["hybrid"]


def test_the_preview_keeps_the_chosen_method_when_a_video_starts_again(tmp_path, monkeypatch):
    from hupometer.tools.preview_server import Preview

    preview = Preview(load_config, None, "127.0.0.1", 0)
    with pytest.raises(ValueError, match="startet"):
        preview._switch("motion")  # noch keine Pipeline
    pipe, _ = pipeline(hybrid_config(tmp_path), monkeypatch, FollowingNet())
    preview.pipe = pipe
    preview._switch("motion")
    again, _ = pipeline(hybrid_config(tmp_path), monkeypatch, FollowingNet())
    preview._take_chosen_method(again)
    assert again.method == "motion"
    preview._forget_chosen_method()  # die Standortdatei hat sich geändert: sie gilt
    fresh, _ = pipeline(hybrid_config(tmp_path), monkeypatch, FollowingNet())
    preview._take_chosen_method(fresh)
    assert fresh.method == "hybrid"
