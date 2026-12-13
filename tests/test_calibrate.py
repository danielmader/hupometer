import pytest

from hupometer.calibrate.labels import Count, Label, estimate_lag, label_for_key, match

# ------------------------------------------------------------------ Eingabe


def test_left_hand_keys_mean_direction_0_and_right_hand_keys_direction_1():
    """Zeigefinger auf Auto, dann Lkw/Bus, Fahrrad, Motorrad nach außen;
    Ziffernreihe oder Grundreihe (Daniel, 2026-12-12)."""
    rows = {
        "auto": ("4", "f", "7", "j"),
        "lkw_bus": ("3", "d", "8", "k"),
        "rad": ("2", "s", "9", "l"),
        "motorrad": ("1", "a", "0", "ö"),
    }
    for kind, (digit0, letter0, digit1, letter1) in rows.items():
        for key in (digit0, letter0):
            assert label_for_key(key, t=5.0) == Label(5.0, 0, kind), key
        for key in (digit1, letter1):
            assert label_for_key(key, t=5.0) == Label(5.0, 1, kind), key
    assert label_for_key("F", t=5.0) == Label(5.0, 0, "auto")  # Feststelltaste
    assert label_for_key("Ö", t=5.0) == Label(5.0, 1, "motorrad")


def test_other_keys_are_no_label():
    assert label_for_key("5", t=1.0) is None
    assert label_for_key("g", t=1.0) is None


# -------------------------------------------------------------- Zuordnen


def c(t, d=0):
    return Count(t=t, direction=d)


def lab(t, d=0, kind="auto"):
    return Label(t, d, kind)


def test_each_label_matches_the_nearest_count_of_its_direction():
    m = match([lab(10.8), lab(20.9, 1)], [c(10.0), c(20.0, 1), c(20.2, 0)], window=2.0)
    assert [(p.label.t, p.count.t) for p in m.pairs] == [(10.8, 10.0), (20.9, 20.0)]
    assert m.missed == []
    assert [x.t for x in m.extra] == [20.2]


def test_counts_outside_the_window_are_missed_and_extra():
    m = match([lab(10.0)], [c(13.0)], window=2.0)
    assert m.pairs == []
    assert [x.t for x in m.missed] == [10.0]
    assert [x.t for x in m.extra] == [13.0]


def test_one_count_serves_only_one_label():
    m = match([lab(10.0), lab(10.5)], [c(10.2)], window=2.0)
    assert len(m.pairs) == 1
    assert len(m.missed) == 1


def test_lag_shifts_labels_back_before_matching():
    """Der Mensch drückt im Mittel 1 s nach der Überquerung."""
    m = match([lab(11.0), lab(13.0)], [c(10.0), c(12.0)], window=0.5, lag=1.0)
    assert len(m.pairs) == 2


def test_lag_is_the_median_reaction_time():
    labels = [lab(t + 0.9) for t in (10, 20, 30)] + [lab(40 + 1.5)]
    counts = [c(t) for t in (10, 20, 30, 40)]
    assert estimate_lag(labels, counts, window=3.0) == pytest.approx(0.9, abs=0.01)


def test_score_rewards_hits_and_punishes_misses_and_extras():
    perfect = match([lab(1.0)], [c(1.0)], window=1.0)
    worse = match([lab(1.0), lab(5.0)], [c(1.0), c(9.0)], window=1.0)
    assert perfect.score == 1.0
    assert worse.score == pytest.approx(2 * 1 / (2 * 1 + 1 + 1))


# ------------------------------------------- Mitschreiben und Nachspielen


def record_pipeline(path, overrides):
    """Lässt die echte Pipeline laufen und schreibt dabei die Rohdaten mit.
    Rückgabe: Konfiguration, Recorder, Zählungen der Pipeline als (t, Richtung)."""
    import threading

    from hupometer.calibrate.replay import Recorder
    from hupometer.config import load_config
    from hupometer.events import VehicleEvent
    from hupometer.video.pipeline import VideoPipeline
    from hupometer.video.source import OpenCVSource

    config = load_config(overrides=overrides)
    cfg = config.video
    rec = Recorder(cfg)
    events = []
    src = OpenCVSource(cfg.__class__(**{**cfg.__dict__, "source": str(path)}))
    pipe = VideoPipeline(cfg, events.append, threading.Event(), source=src, frame_hook=rec)
    pipe.run()
    names = cfg.counting.direction_names
    live = [
        (round(e.wall_time - pipe.wall_clock(0.0), 3), names.index(e.direction))
        for e in events
        if isinstance(e, VehicleEvent)
    ]
    return config, rec, live


@pytest.mark.parametrize("night", [False, True], ids=["tag", "nacht"])
def test_replay_of_recorded_data_counts_like_the_pipeline(tmp_path, night):
    from hupometer.calibrate.replay import simulate

    from .synth import Car, make_night_video, make_video
    from .test_video import OVERRIDES

    cars = [
        Car(start_frame=40, speed_kmh=40, length_m=4.5, direction=+1, lane_y_m=0.5),
        Car(start_frame=150, speed_kmh=30, length_m=4.2, direction=-1, lane_y_m=2.5),
    ]
    make = make_night_video if night else make_video
    path = make(tmp_path / "v.avi", cars, n_frames=300)
    ov = {"video": {**OVERRIDES["video"], "max_fps": 12.0, "detector": {"warmup_frames": 20, "history": 200}}}
    config, rec, live = record_pipeline(path, ov)
    replayed = [(round(c.t, 3), c.direction) for c in simulate(rec.frames, config.video, rec.size)]
    assert len(live) == 2
    assert replayed == live


# --------------------------------------------------------------- Abstimmen


@pytest.fixture(scope="module")
def night_recording(tmp_path_factory):
    from .synth import Car, make_night_video
    from .test_video import OVERRIDES

    cars = [
        Car(start_frame=40, speed_kmh=40, length_m=4.5, direction=+1, lane_y_m=0.5),
        Car(start_frame=150, speed_kmh=30, length_m=4.2, direction=-1, lane_y_m=2.5),
    ]
    path = make_night_video(tmp_path_factory.mktemp("n") / "v.avi", cars, n_frames=300)
    ov = {"video": {**OVERRIDES["video"], "max_fps": 12.0, "detector": {"warmup_frames": 20, "history": 200}}}
    return record_pipeline(path, ov)


def test_tuning_finds_settings_that_match_the_human(night_recording):
    """Mit zu großer Mindestfläche für Lichter zählt hupometer nichts; die
    Abstimmung findet einen Wert, mit dem beide Autos gezählt werden."""
    from hupometer.calibrate.replay import Dataset, simulate
    from hupometer.calibrate.tune import Recording, tune, with_changes

    config, rec, live = night_recording
    labels = [Label(t + 0.8, d, "auto") for t, d in live]
    bad = with_changes(config, {"video.night.min_light_area_px": 50})
    assert simulate(rec.frames, bad.video, rec.size) == []

    result = tune(bad, [[Recording(Dataset(rec.frames, rec.size), labels)]])

    assert result.before.score == 0.0
    assert result.after.score == 1.0
    assert result.config.video.night.min_light_area_px <= 8
    assert result.changes["video.night.min_light_area_px"] == (50, result.config.video.night.min_light_area_px)
    assert result.after.parts[0].lag == pytest.approx(0.8, abs=0.01)


# ------------------------------------------------- Tempo-Maßstab, Klassen

DAY_CARS = [
    # (Start, km/h, Länge, Richtung, Spur)
    (30, 40, 4.6, +1, 0.5),
    (90, 30, 4.3, -1, 2.5),
    (150, 50, 4.4, +1, 0.5),
    (210, 35, 4.7, -1, 2.5),
    (270, 45, 4.5, +1, 0.5),
    (330, 25, 1.9, -1, 2.5),
    (390, 40, 1.8, +1, 0.5),
    (450, 30, 2.0, -1, 2.5),
    (510, 35, 11.0, +1, 0.5),
    (570, 30, 12.0, -1, 2.5),
    (630, 40, 10.5, +1, 0.5),
]


@pytest.fixture(scope="module")
def day_recording(tmp_path_factory):
    """Tagszene ohne Tempo-Kalibrierung, dazu passende Eingaben."""
    from .synth import Car, make_video
    from .test_video import OVERRIDES

    cars = [Car(s, v, length, d, lane, height_m=3.0 if length > 8 else 1.5) for s, v, length, d, lane in DAY_CARS]
    path = make_video(tmp_path_factory.mktemp("d") / "v.avi", cars, n_frames=760)
    video = {k: v for k, v in OVERRIDES["video"].items() if k not in ("speed", "classify")}
    ov = {"video": {**video, "max_fps": 12.0, "detector": {"warmup_frames": 20, "history": 200}}}
    config, rec, live = record_pipeline(path, ov)
    kinds = ["rad" if length < 3 else "auto" if length < 6 else "lkw_bus" for _, _, length, _, _ in DAY_CARS]
    assert len(live) == len(DAY_CARS), live
    labels = [Label(t + 0.7, d, kind) for (t, d), kind in zip(live, kinds, strict=True)]
    return config, rec, labels


def test_speed_scale_from_car_lengths_without_calibration(day_recording):
    """Ohne vermessene Punkte: Maßstab aus den als Auto markierten Fahrzeugen.
    Die Testszene hat Autos von 4,3–4,7 m, angenommen werden 4,5 m."""
    from hupometer.calibrate.replay import Dataset
    from hupometer.calibrate.scale import suggest_speed
    from hupometer.calibrate.tune import evaluate, with_changes

    config, rec, labels = day_recording
    data = Dataset(rec.frames, rec.size)
    ev = evaluate(config, data, labels)
    suggestion = suggest_speed(config, ev.matching, rec.size)
    assert suggestion is not None and suggestion.changes["video.speed.enabled"] is True

    calibrated = with_changes(config, suggestion.changes)
    speeds = {round(c.t): c.speed_kmh for c in evaluate(calibrated, data, labels).counts}
    truth = [v for _, v, _, _, _ in DAY_CARS]
    measured = [speeds[k] for k in sorted(speeds)]
    for m, v in zip(measured, truth, strict=True):
        assert m is not None and abs(m - v) / v < 0.2, (measured, truth)


def test_existing_calibration_with_wrong_scale_gets_a_correction(day_recording):
    from hupometer.calibrate.replay import Dataset
    from hupometer.calibrate.scale import suggest_speed
    from hupometer.calibrate.tune import evaluate, with_changes

    from .synth import IMAGE_POINTS, WORLD_POINTS

    config, rec, labels = day_recording
    wrong = [[x * 0.7, y * 0.7] for x, y in WORLD_POINTS]
    calibrated = with_changes(
        config,
        {"video.speed.enabled": True, "video.speed.image_points": IMAGE_POINTS, "video.speed.world_points": wrong},
    )
    ev = evaluate(calibrated, Dataset(rec.frames, rec.size), labels)
    suggestion = suggest_speed(calibrated, ev.matching, rec.size)
    assert suggestion is not None
    fixed = suggestion.changes["video.speed.world_points"]
    assert fixed[1][0] == pytest.approx(20.0, rel=0.1)


def test_class_limits_lie_between_the_marked_types(day_recording):
    from hupometer.calibrate.replay import Dataset
    from hupometer.calibrate.scale import suggest_classes
    from hupometer.calibrate.tune import evaluate, with_changes

    from .synth import IMAGE_POINTS, WORLD_POINTS

    config, rec, labels = day_recording
    calibrated = with_changes(
        config,
        {
            "video.speed.enabled": True,
            "video.speed.image_points": IMAGE_POINTS,
            "video.speed.world_points": WORLD_POINTS,
        },
    )
    ev = evaluate(calibrated, Dataset(rec.frames, rec.size), labels)
    suggestion = suggest_classes(calibrated, ev.matching, rec.size)
    assert suggestion is not None
    classes = suggestion.changes["video.classify.classes"]
    assert suggestion.changes["video.classify.mode"] == "length_m"
    assert [c["name"] for c in classes] == ["zweirad", "pkw", "lkw_bus"]
    assert 2.0 < classes[0]["max"] < 4.3
    assert 4.7 < classes[1]["max"] < 10.5


def test_report_carries_the_changes_and_the_sizes_for_the_class_editor(day_recording, tmp_path):
    """Der Browser zeigt die Änderungen mit Häkchen und die Größen der
    eingegebenen Fahrzeuge für die Klassengrenzen."""
    from datetime import datetime

    from hupometer.calibrate import session as S
    from hupometer.calibrate.replay import Dataset
    from hupometer.calibrate.tune import Recording

    config, rec, labels = day_recording
    recording = Recording(Dataset(rec.frames, rec.size), labels, "tag")
    result = S.analyse(config, [[recording]], tmp_path, datetime(2026, 12, 13, 14, 0), save=False)
    assert result.changes and all(new != old for old, new in result.changes.values())
    for path in result.changes:
        assert f"{path.rpartition('.')[2]} = " in result.toml
    editor = result.classes
    assert editor is not None and editor["unit"] == "m"  # Tempo-Maßstab kam mit
    assert {kind for kind, _ in editor["points"]} == {"rad", "auto", "lkw_bus"}
    low, high = editor["limits"]
    sizes = {kind: [s for k, s in editor["points"] if k == kind] for kind in ("rad", "auto", "lkw_bus")}
    assert max(sizes["rad"]) < low < min(sizes["auto"]) and max(sizes["auto"]) < high < min(sizes["lkw_bus"])


def test_report_warns_when_the_suggestion_loses_a_type():
    from hupometer.calibrate.labels import Count, Label, Matching, Pair
    from hupometer.calibrate.session import lost_kinds

    def pairs(kinds):
        return Matching([Pair(Label(float(i), 0, k), Count(float(i), 0)) for i, k in enumerate(kinds)])

    before = pairs(["auto"] * 10 + ["rad"] * 3 + ["lkw_bus"] * 2)
    after = pairs(["auto"] * 10 + ["rad"] * 1 + ["lkw_bus"] * 2)
    (note,) = lost_kinds(before, after)
    assert "Fahrrad" in note and "1 statt 3" in note
    assert lost_kinds(before, before) == []


# ------------------------------------------------------------------ Bericht


def test_suggestion_toml_is_a_valid_site_file(tmp_path):
    import tomllib

    from hupometer.calibrate.report import suggestion_toml
    from hupometer.config import load_config

    changes = {
        "video.night.light_threshold": (200, 180),
        "video.speed.enabled": (False, True),
        "video.speed.image_points": ([], [[0.1, 0.5], [0.9, 0.5], [0.9, 0.9], [0.1, 0.9]]),
        "video.speed.world_points": ([], [[0.0, 0.0], [20.0, 0.0], [20.0, 3.0], [0.0, 3.0]]),
        "video.classify.classes": (
            None,
            [{"name": "zweirad", "max": 2.4}, {"name": "pkw", "max": 6.1}, {"name": "lkw_bus"}],
        ),
    }
    text = suggestion_toml(changes, header="Test")
    path = tmp_path / "vorschlag.toml"
    path.write_text(text, "utf-8")
    assert tomllib.loads(text)["video"]["night"]["light_threshold"] == 180
    cfg = load_config(path)
    assert cfg.video.speed.enabled
    assert cfg.video.classify.classes[1].max == 6.1
    assert "vorher 200" in text


# ------------------------------------------------------------------ Sitzung


def test_session_from_video_to_report_keeps_only_numbers(tmp_path):
    """Ganze Sitzung an der synthetischen Nachtszene: Eingaben kommen 0,8 s
    nach jeder Überquerung. Danach ist der Bildpuffer leer, und es liegen
    nur Bericht, Vorschlag und Rohdaten (Zahlen) vor."""
    from dataclasses import replace

    from hupometer.calibrate.session import CalibrationSession, load_data
    from hupometer.config import load_config
    from hupometer.video.source import OpenCVSource

    from .synth import Car, make_night_video
    from .test_video import OVERRIDES

    cars = [
        Car(start_frame=40, speed_kmh=40, length_m=4.5, direction=+1, lane_y_m=0.5),
        Car(start_frame=150, speed_kmh=30, length_m=4.2, direction=-1, lane_y_m=2.5),
    ]
    path = make_night_video(tmp_path / "v.avi", cars, n_frames=300)
    ov = {"video": {**OVERRIDES["video"], "max_fps": 12.0, "detector": {"warmup_frames": 20, "history": 200}}}
    config = load_config(overrides=ov)
    session = CalibrationSession(config, minutes=15, out_dir=tmp_path / "out")
    session.capture(session.pipeline(OpenCVSource(replace(config.video, source=str(path)))))
    assert len(session.live) == 2 and len(session.buffer) > 200
    # Eingaben wie von einem Menschen, 0,8 s nach jeder Überquerung
    session.labels = [Label(c.t + 0.8, c.direction, "auto") for c in session.live]

    result = session.analyse()

    assert len(session.buffer) == 0
    assert "Übereinstimmung (F1): 100%" in result.text
    assert sorted(p.suffixes[-1] for p in result.files) == [".gz", ".toml", ".txt"]
    _, labels, data = load_data(next(p for p in result.files if p.name.endswith(".json.gz")))
    assert len(labels) == 2 and len(data.frames) == len(session.recorder.frames)


def test_web_accepts_keys_and_undo(tmp_path):
    """Eingaben über HTTP wie vom Browser; Richtung nach der Zähllinie."""
    import json
    import urllib.request

    from hupometer.calibrate.session import CalibrationSession
    from hupometer.calibrate.web import CalibrationWeb, direction_arrows
    from hupometer.config import load_config

    session = CalibrationSession(load_config(), minutes=1, out_dir=tmp_path)
    session.state, session._t_now = "capture", 12.5
    web = CalibrationWeb(session, "127.0.0.1", 0)
    web.start()
    try:
        base = f"http://127.0.0.1:{web.port}"

        def post(path, body=b""):
            with urllib.request.urlopen(
                urllib.request.Request(base + path, data=body, method="POST", headers={"X-Hupometer": "1"})
            ) as r:
                return json.load(r)

        assert post("/key", b"key=4")["ok"]
        assert post("/key", "key=ö".encode())["ok"]
        assert not post("/key", b"key=5")["ok"]
        assert post("/undo")["ok"]
        with urllib.request.urlopen(base + "/status") as r:
            status = json.load(r)
    finally:
        web.stop()
    assert session.labels == [Label(12.5, 0, "auto")]  # Taste 4; ö zurückgenommen
    assert status["human"] == [1, 0]
    assert direction_arrows([[0.5, 0.3], [0.5, 0.72]]) == ["→", "←"]


# ------------------------------------------------- Befunde aus dem Review


def test_rough_scale_on_a_tilted_road_measures_cars_alike_everywhere():
    """Schräge Straße weit unten im Bild: Das Trapez bleibt im Bild, und ein
    Auto ist links, in der Mitte und rechts gleich lang."""
    import numpy as np

    from hupometer.calibrate.scale import CAR_LENGTH_M, _CarSample, _rough
    from hupometer.config import load_config
    from hupometer.video.geometry import GroundPlane, to_pixels

    config = load_config()
    for slope in (0.15, 0.3):
        cars = [_CarSample(160, y, 20 * CAR_LENGTH_M, CAR_LENGTH_M, slope) for y in (200, 210, 215, 220, 225)]
        sp = _rough(config, cars, (320, 240)).changes
        ground = GroundPlane(
            to_pixels(sp["video.speed.image_points"], 320, 240), np.array(sp["video.speed.world_points"]), [1, 0]
        )
        for x in (60, 160, 260):
            y = 212 + slope * (x - 160)
            length = ground.extent_along_axis(np.array([[x - 45, y]]), np.array([[x + 45, y]]))[0]
            assert length == pytest.approx(CAR_LENGTH_M, rel=0.1), (slope, x, length)


def test_rough_scale_lies_where_the_cars_touch_the_road():
    """Gemessen wird die Länge an der Unterkante der Rahmen; dort muss auch der
    Maßstab liegen, nicht auf Höhe der Karosserie (Mitte der Rahmen)."""
    import numpy as np

    from hupometer.calibrate.labels import Count, Label, Matching, Pair
    from hupometer.calibrate.scale import CAR_LENGTH_M, suggest_speed
    from hupometer.config import load_config
    from hupometer.video.detector import Detection
    from hupometer.video.geometry import GroundPlane, to_pixels
    from hupometer.video.tracker import Observation, Track

    config = load_config()
    d = config.video.detector
    pad = d.dilate_iterations * (d.morph_kernel // 2)  # die Maske ist je Seite so viel größer
    lanes = {120: 10.0, 170: 15.0}  # Bodenhöhe im Bild (px) -> px je Meter
    pairs = []
    for i in range(8):
        ground_y, px_per_m = list(lanes.items())[i % 2]
        length = round(CAR_LENGTH_M * px_per_m)
        height = round(0.6 * length)  # ein Auto ist im Bild auch hoch
        obs = [
            Observation(i + k / 10, Detection(40 + 20 * k, ground_y - height, length + 2 * pad, height, 1.0), True)
            for k in range(10)
        ]
        tr = Track(id=i + 1, observations=obs)
        pairs.append(Pair(Label(i + 0.5, 0, "auto"), Count(i + 0.5, 0, track=tr)))
    sp = suggest_speed(config, Matching(pairs=pairs), (320, 240))
    assert sp is not None
    ground = GroundPlane(
        to_pixels(sp.changes["video.speed.image_points"], 320, 240),
        np.array(sp.changes["video.speed.world_points"]),
        [1, 0],
    )
    for ground_y, px_per_m in lanes.items():
        half = CAR_LENGTH_M * px_per_m / 2
        measured = ground.extent_along_axis(np.array([[160 - half, ground_y]]), np.array([[160 + half, ground_y]]))[0]
        assert measured == pytest.approx(CAR_LENGTH_M, rel=0.05), (ground_y, measured)


def test_two_tracks_counted_in_the_same_frame_keep_their_own_track():
    from hupometer.calibrate.replay import _Counter
    from hupometer.config import load_config
    from hupometer.video.detector import Detection
    from hupometer.video.tracker import Observation, Track

    cfg = load_config().video
    counter = _Counter(cfg, 320, 240, wall_clock=lambda t: t)
    tracks = []
    for i, y in enumerate((60, 180)):
        tr = Track(
            id=i + 1,
            observations=[Observation(k / 10, Detection(100 + 10 * k, y, 20, 10, 200), True) for k in range(8)],
        )
        tr.crossed_direction, tr.crossed_t = 0, 0.5
        tracks.append(tr)
    counter._finalize(tracks)
    assert [tr.id for _, tr, _ in counter.counted] == [1, 2]


def test_buffer_takes_no_images_after_it_was_cleared():
    import numpy as np

    from hupometer.calibrate.session import FrameBuffer

    buf = FrameBuffer(max_frames=10, max_bytes=10**6)
    buf.add(0.0, np.zeros((24, 32, 3), np.uint8))
    buf.clear()
    buf.add(0.1, np.zeros((24, 32, 3), np.uint8))
    assert len(buf) == 0


def test_buffer_stops_at_its_byte_limit():
    import numpy as np

    from hupometer.calibrate.session import FrameBuffer

    buf = FrameBuffer(max_frames=1000, max_bytes=2000)
    noise = np.random.default_rng(1).integers(0, 255, (48, 64, 3), dtype=np.uint8)
    for i in range(20):
        buf.add(i / 10, noise)
    assert buf.full and buf.nbytes <= 2000


def test_counts_outside_the_labelled_period_are_not_held_against_the_settings():
    from hupometer.calibrate.tune import MATCH_WINDOW_S, labelled_period

    labels = [lab(100.8), lab(200.8)]
    counts = [c(10.0), c(100.0), c(150.0), c(200.0), c(400.0)]
    kept = labelled_period(counts, labels, lag=0.8)
    assert [x.t for x in kept] == [100.0, 150.0, 200.0]
    assert MATCH_WINDOW_S > 0


def test_report_and_data_are_written_even_if_a_suggestion_fails(tmp_path, monkeypatch, night_recording):
    from datetime import datetime

    from hupometer.calibrate import session as S
    from hupometer.calibrate.replay import Dataset

    config, rec, live = night_recording
    labels = [Label(t + 0.8, d, "auto") for t, d in live]

    def broken(*_args):
        raise ValueError("Homographie ist entartet")

    monkeypatch.setattr(S, "suggest_speed", broken)
    recording = S.Recording(Dataset(rec.frames, rec.size), labels)
    result = S.analyse(config, [[recording]], tmp_path, datetime(2026, 12, 11, 22, 0))
    assert any(p.name.endswith("-daten.json.gz") for p in result.files)
    assert "Tempo: Vorschlag nicht möglich" in result.text


def test_class_limits_that_do_not_rise_are_no_suggestion():
    from hupometer.calibrate.scale import _class_cuts

    assert _class_cuts({"zweirad": [5, 5, 5], "pkw": [1, 1, 1], "lkw_bus": [3, 3, 3]}) is None
    assert _class_cuts({"zweirad": [1, 1, 1], "pkw": [3, 3, 3], "lkw_bus": [5, 5, 5]}) == [2, 4]


def _worse(frames, after):
    """Kopie der Nachtdaten, in der ab ``after`` keine Lichter mehr erkannt werden."""
    from dataclasses import replace

    return [replace(f, spots={}) if f.t >= after else f for f in frames]


def test_a_replayed_variant_must_beat_the_replayed_control(night_recording):
    """Gleich gut wie die erneute Auswertung mit unveränderten Einstellungen
    ist kein Gewinn: Dann liegt der Vorteil an der Wiederholung, nicht an der
    Einstellung, und die Live-Daten bleiben maßgeblich."""
    from hupometer.calibrate.replay import Dataset
    from hupometer.calibrate.tune import Recording, tune

    config, rec, live = night_recording
    labels = [Label(t + 0.8, d, "auto") for t, d in live]
    worse = _worse(rec.frames, live[0][0] + 2)
    variant = {"video.detector.var_threshold": 9.0}

    def groups(*datasets):
        return [[Recording(d, labels)] for d in datasets]

    same = tune(
        config,
        groups(
            Dataset(worse, rec.size),
            Dataset(rec.frames, rec.size, control=True),
            Dataset(rec.frames, rec.size, variant),
        ),
    )
    better = tune(
        config,
        groups(
            Dataset(worse, rec.size), Dataset(worse, rec.size, control=True), Dataset(rec.frames, rec.size, variant)
        ),
    )
    assert "video.detector.var_threshold" not in same.changes
    assert better.changes["video.detector.var_threshold"][1] == 9.0


def test_capture_stops_the_video_thread_on_ctrl_c(tmp_path, monkeypatch):
    from dataclasses import replace

    from hupometer.calibrate.session import CalibrationSession
    from hupometer.config import load_config
    from hupometer.video.source import OpenCVSource

    from .synth import Car, make_night_video
    from .test_video import OVERRIDES

    path = make_night_video(tmp_path / "v.avi", [Car(40, 40, 4.5, +1, 0.5)], n_frames=300)
    config = load_config(overrides={"video": {**OVERRIDES["video"], "detector": {"warmup_frames": 20}}})
    session = CalibrationSession(config, minutes=15, out_dir=tmp_path)
    pipe = session.pipeline(OpenCVSource(replace(config.video, source=str(path))), pace_files=True)

    def interrupted(_timeout):
        raise KeyboardInterrupt

    monkeypatch.setattr(session.stop_capture, "wait", interrupted)
    with pytest.raises(KeyboardInterrupt):
        session.capture(pipe)
    assert pipe.stop.is_set()
    assert not any(t.name == "video" and t.is_alive() for t in __import__("threading").enumerate())


def _night_session(tmp_path, n_frames=300):
    from dataclasses import replace

    from hupometer.calibrate.session import CalibrationSession
    from hupometer.config import load_config
    from hupometer.video.source import OpenCVSource

    from .synth import Car, make_night_video
    from .test_video import OVERRIDES

    path = make_night_video(tmp_path / "v.avi", [Car(40, 40, 4.5, +1, 0.5)], n_frames=n_frames)
    ov = {"video": {**OVERRIDES["video"], "max_fps": 12.0, "detector": {"warmup_frames": 20, "history": 200}}}
    config = load_config(overrides=ov)
    session = CalibrationSession(config, minutes=15, out_dir=tmp_path / "out", replay=False)
    return session, OpenCVSource(replace(config.video, source=str(path)))


def test_full_buffer_ends_the_capture_and_is_named_in_the_report(tmp_path):
    from hupometer.calibrate.session import FrameBuffer

    session, source = _night_session(tmp_path)
    session.buffer = FrameBuffer(max_frames=60, max_bytes=10**9)
    session.capture(session.pipeline(source))
    assert len(session.buffer) == 60
    result = session.analyse()
    assert "Bildpuffer voll" in result.text
    assert "Bilder pro Sekunde" in result.text


def test_web_shows_no_image_after_the_capture(tmp_path):
    from hupometer.calibrate.web import CalibrationWeb

    session, source = _night_session(tmp_path)
    web = CalibrationWeb(session, "127.0.0.1", 0)
    web.viewers = 1  # als wäre ein Browser verbunden
    session.capture(session.pipeline(source))
    assert web.store.seq > 0
    assert web.store.frames == {}


def test_web_stays_quiet_when_the_browser_cancels_a_request(tmp_path, capsys, caplog):
    """Der Browser bricht ``/status`` ab, während die Auswertung den Rechner
    auslastet (Strg+C, 2026-12-13): kein Traceback im Terminal."""
    import socket
    import struct
    import threading
    import time

    from hupometer.calibrate.session import CalibrationSession
    from hupometer.calibrate.web import CalibrationWeb
    from hupometer.config import load_config

    session = CalibrationSession(load_config(), minutes=1, out_dir=tmp_path)
    web = CalibrationWeb(session, "127.0.0.1", 0)
    asked, answer, done = threading.Event(), threading.Event(), threading.Event()
    status = web.status

    def slow_status():
        asked.set()
        answer.wait(5)
        return status()

    web.status = slow_status
    close = web.server.shutdown_request

    def shutdown_request(request):  # läuft als Letztes, nach handle_error
        close(request)
        done.set()

    web.server.shutdown_request = shutdown_request
    caplog.set_level("DEBUG", logger="hupometer.tools.preview_server")
    web.start()
    try:
        with socket.create_connection(("127.0.0.1", web.port), timeout=5) as client:
            client.sendall(b"GET /status HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            assert asked.wait(5)
            # sofort mit RST schließen, wie ein abgebrochener Abruf
            client.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        time.sleep(0.1)
        answer.set()
        assert done.wait(5)
    finally:
        web.stop()
    assert "Traceback" not in capsys.readouterr().err
    assert "hat die Verbindung getrennt" in caplog.text  # der Abbruch kam wirklich an


def test_web_encodes_no_preview_without_a_viewer(tmp_path):
    from hupometer.calibrate.web import CalibrationWeb

    session, source = _night_session(tmp_path, n_frames=60)
    web = CalibrationWeb(session, "127.0.0.1", 0)
    session.capture(session.pipeline(source))
    assert web.store.seq <= 1  # höchstens das Leeren am Ende


def test_web_refuses_posts_from_other_pages_and_bad_lengths(tmp_path):
    import http.client

    from hupometer.calibrate.session import CalibrationSession
    from hupometer.calibrate.web import CalibrationWeb
    from hupometer.config import load_config

    session = CalibrationSession(load_config(), minutes=1, out_dir=tmp_path)
    session.state, session._t_now = "capture", 12.5
    web = CalibrationWeb(session, "127.0.0.1", 0)
    web.start()
    try:

        def post(headers, body=b"key=1"):
            conn = http.client.HTTPConnection("127.0.0.1", web.port, timeout=5)
            conn.putrequest("POST", "/key")
            for k, v in headers.items():
                conn.putheader(k, v)
            conn.endheaders()
            conn.send(body)
            status = conn.getresponse().status
            conn.close()
            return status

        assert post({"Content-Length": "5"}) == 403
        assert post({"Content-Length": "abc", "X-Hupometer": "1"}) == 400
        assert post({"Content-Length": "5", "X-Hupometer": "1"}) == 200
    finally:
        web.stop()
    assert len(session.labels) == 1


def test_page_keeps_direction_names_out_of_the_script(tmp_path):
    from hupometer.calibrate.session import CalibrationSession
    from hupometer.calibrate.web import CalibrationWeb
    from hupometer.config import load_config

    names = ["</script><b>x", "nach links"]
    session = CalibrationSession(
        load_config(overrides={"video": {"counting": {"direction_names": names}}}), 1, tmp_path
    )
    page = CalibrationWeb(session, "127.0.0.1", 0).page()
    assert "</script><b>" not in page


# ------------------------------------------------- Befunde aus dem zweiten Review


def test_rough_scale_with_cars_at_the_image_edge_stays_inside_the_image():
    from hupometer.calibrate.scale import CAR_LENGTH_M, _CarSample, _rough
    from hupometer.calibrate.tune import with_changes
    from hupometer.config import load_config

    config = load_config()
    for y in (2, 237):
        cars = [_CarSample(160, y, 20 * CAR_LENGTH_M, CAR_LENGTH_M, 0.0) for _ in range(5)]
        changes = _rough(config, cars, (320, 240)).changes
        if changes:
            with_changes(config, changes)  # wirft bei Punkten außerhalb des Bildes


def test_class_limits_that_round_to_the_same_value_are_no_suggestion():
    from hupometer.calibrate.scale import _class_cuts

    sizes = {"zweirad": [1.88] * 3, "pkw": [1.92] * 3, "lkw_bus": [1.94] * 3}
    assert _class_cuts(sizes, digits=1) is None


def test_failed_replay_keeps_the_report_and_the_raw_data(tmp_path, monkeypatch):
    session, source = _night_session(tmp_path)
    session.replay = True
    session.capture(session.pipeline(source))

    def broken(*_args, **_kwargs):
        raise MemoryError

    monkeypatch.setattr(session, "_replay", broken)
    result = session.analyse()
    assert any(p.name.endswith("-daten.json.gz") for p in result.files)
    assert "Erneute Auswertung abgebrochen" in result.text
    assert len(session.buffer) == 0 and session.state == "done"


def test_no_keys_are_taken_after_finish(tmp_path):
    from hupometer.calibrate.session import CalibrationSession
    from hupometer.config import load_config

    session = CalibrationSession(load_config(), minutes=1, out_dir=tmp_path)
    session.state, session._t_now = "capture", 12.5
    session.finish()
    assert session.state == "stopping"
    assert session.add_key("1") is None


def test_stream_ends_when_the_capture_is_over(tmp_path):
    import urllib.request

    from hupometer.calibrate.session import CalibrationSession
    from hupometer.calibrate.web import CalibrationWeb
    from hupometer.config import load_config

    session = CalibrationSession(load_config(), minutes=1, out_dir=tmp_path)
    web = CalibrationWeb(session, "127.0.0.1", 0)
    web.start()
    try:
        web.clear()
        with urllib.request.urlopen(f"http://127.0.0.1:{web.port}/stream.mjpg", timeout=3) as r:
            assert r.read() == b""
    finally:
        web.stop()
    assert web.viewers == 0


# ------------------------------------------------- Tag und Nacht gemeinsam


def _day_and_night(night_recording, day_recording):
    from hupometer.calibrate.replay import Dataset
    from hupometer.calibrate.tune import Recording

    night_cfg, nrec, nlive = night_recording
    day_cfg, drec, dlabels = day_recording
    nlabels = [Label(t + 0.8, d, "auto") for t, d in nlive]
    return (
        night_cfg,
        day_cfg,
        [
            Recording(Dataset(nrec.frames, nrec.size), nlabels, "nacht.json.gz"),
            Recording(Dataset(drec.frames, drec.size), dlabels, "tag.json.gz"),
        ],
    )


def test_day_and_night_sessions_are_tuned_together(night_recording, day_recording):
    """Je eine Einstellung nur für die Nacht und nur für den Tag ist falsch;
    die gemeinsame Abstimmung korrigiert beide in einem Vorschlag."""
    from hupometer.calibrate.tune import tune, with_changes

    night_cfg, _, recordings = _day_and_night(night_recording, day_recording)
    bad = with_changes(
        night_cfg,
        {"video.night.min_light_area_px": 50, "video.detector.min_area_px": night_cfg.video.detector.min_area_px * 6},
    )

    result = tune(bad, [recordings])

    assert result.before.parts[0].score == 0.0 and result.before.parts[1].score < 1.0
    assert result.after.score == 1.0
    assert [p.score for p in result.after.parts] == [1.0, 1.0]
    assert {"video.night.min_light_area_px", "video.detector.min_area_px"} <= set(result.changes)


def test_cli_evaluates_several_data_files_together(tmp_path, monkeypatch, night_recording, day_recording):
    import json
    import urllib.request

    from hupometer import cli
    from hupometer.calibrate.session import save_data
    from hupometer.cli import main

    night_cfg, day_cfg, (night, day) = _day_and_night(night_recording, day_recording)
    save_data(tmp_path / "nacht.json.gz", night_cfg, night.labels, night.data)
    save_data(tmp_path / "tag.json.gz", day_cfg, day.labels, day.data)
    out = tmp_path / "out"

    args = ["calibrate", "--data", str(tmp_path / "nacht.json.gz"), "--data", str(tmp_path / "tag.json.gz")]
    shown = []

    def look(web):  # statt auf Strg+C zu warten: die Seite einmal abrufen
        with urllib.request.urlopen(f"http://127.0.0.1:{web.port}/status", timeout=5) as r:
            shown.append(json.loads(r.read()))

    monkeypatch.setattr(cli, "wait_for_ctrl_c", look)
    assert main([*args, "--host", "127.0.0.1", "--port", "0", "--out", str(out)]) == 0
    (status,) = shown
    assert status["state"] == "done" and "gemeinsame Auswertung" in status["result"]["text"]

    written = sorted(p.suffix for p in out.iterdir())
    assert written == [".toml", ".txt"]  # Rohdaten gibt es schon
    text = next(out.glob("*.txt")).read_text("utf-8")
    assert "gemeinsame Auswertung von 2 Sitzungen" in text
    assert "nacht.json.gz" in text and "tag.json.gz" in text and "alle zusammen" in text


def test_cli_names_a_busy_port_after_saving_the_result(tmp_path, night_recording, day_recording, caplog):
    import socket

    from hupometer.calibrate.session import save_data
    from hupometer.cli import main

    night_cfg, _, (night, _) = _day_and_night(night_recording, day_recording)
    save_data(tmp_path / "nacht.json.gz", night_cfg, night.labels, night.data)
    out = tmp_path / "out"
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        args = ["calibrate", "--data", str(tmp_path / "nacht.json.gz"), "--host", "127.0.0.1", "--port", str(port)]
        assert main([*args, "--out", str(out)]) == 1
    assert "--no-web" in caplog.text and str(port) in caplog.text
    assert sorted(p.suffix for p in out.iterdir()) == [".toml", ".txt"]


def test_cli_refuses_sessions_with_another_counting_line(tmp_path, night_recording, day_recording, capsys):
    from hupometer.calibrate.session import save_data
    from hupometer.calibrate.tune import with_changes
    from hupometer.cli import main

    night_cfg, day_cfg, (night, day) = _day_and_night(night_recording, day_recording)
    moved = with_changes(day_cfg, {"video.counting.line": [[0.4, 0.0], [0.4, 1.0]]})
    save_data(tmp_path / "nacht.json.gz", night_cfg, night.labels, night.data)
    save_data(tmp_path / "tag.json.gz", moved, day.labels, day.data)

    args = ["calibrate", "--data", str(tmp_path / "nacht.json.gz"), "--data", str(tmp_path / "tag.json.gz")]
    assert main([*args, "--out", str(tmp_path / "out")]) == 2
    assert "Zähllinie" in capsys.readouterr().err


def test_a_session_without_input_is_left_out_of_the_joint_tuning(tmp_path, night_recording, day_recording):
    """Ohne Eingaben wäre jede Zählung dieser Sitzung ein Fehler."""
    from datetime import datetime

    from hupometer.calibrate import session as S

    night_cfg, _, (night, day) = _day_and_night(night_recording, day_recording)
    silent = S.Recording(day.data, [], "ohne.json.gz")
    result = S.analyse(night_cfg, [[night, silent]], tmp_path, datetime(2026, 12, 11, 23, 0), save=False)
    assert "ohne.json.gz: keine Eingaben, nicht abgestimmt" in result.text
    assert "Übereinstimmung (F1): 100%" in result.text
    assert "alle zusammen" not in result.text  # nur die Nachtsitzung wurde verglichen


def test_search_stays_above_what_every_session_recorded():
    """Kleine Flächen schreibt eine Sitzung erst ab der halben Mindestfläche
    ihrer Aufnahme mit; darunter lässt sich nichts nachspielen."""
    from hupometer.calibrate.replay import Dataset, FrameData
    from hupometer.calibrate.tune import coverage_notes, search_space, with_changes
    from hupometer.config import load_config

    config = with_changes(load_config(), {"video.detector.min_area_px": 150})
    day = Dataset([FrameData(0.0, False)], (320, 240), area_floor=112.5)
    values = dict(search_space(config, [day]))["video.detector.min_area_px"]
    assert min(values) >= 112.5 and 150 in values
    assert coverage_notes(config, [day]) == []
    low = with_changes(config, {"video.detector.min_area_px": 100})
    assert "min_area_px" in coverage_notes(low, [day])[0]


def test_light_levels_come_from_the_sessions_that_recorded_lights():
    from hupometer.calibrate.replay import Dataset, FrameData
    from hupometer.calibrate.tune import search_space
    from hupometer.config import load_config

    lights = Dataset([FrameData(0.0, True, spots={160: [], 200: []})], (320, 240))
    warmup_only = Dataset([FrameData(0.0, True)], (320, 240))
    values = dict(search_space(load_config(), [lights, warmup_only]))["video.night.light_threshold"]
    assert values == [160, 200]


def test_each_session_keeps_its_own_reaction_time(night_recording, day_recording):
    from dataclasses import replace

    from hupometer.calibrate.tune import tune

    night_cfg, _, (night, day) = _day_and_night(night_recording, day_recording)
    slow = replace(day, labels=[Label(lb.t + 1.8, lb.direction, lb.kind) for lb in day.labels])  # 2,5 s statt 0,7 s
    result = tune(night_cfg, [[night, slow]])
    assert [round(p.lag, 1) for p in result.after.parts] == [0.8, 2.5]
    assert result.after.score == 1.0


def _save_pair(tmp_path, night_recording, day_recording, day_changes=None):
    from hupometer.calibrate.session import save_data
    from hupometer.calibrate.tune import with_changes

    night_cfg, day_cfg, (night, day) = _day_and_night(night_recording, day_recording)
    if day_changes:
        day_cfg = with_changes(day_cfg, day_changes)
    save_data(tmp_path / "nacht.json.gz", night_cfg, night.labels, night.data)
    save_data(tmp_path / "tag.json.gz", day_cfg, day.labels, day.data)
    return ["calibrate", "--data", str(tmp_path / "nacht.json.gz"), "--data", str(tmp_path / "tag.json.gz")]


def test_joint_run_starts_from_the_last_file_and_names_differences(tmp_path, night_recording, day_recording):
    from hupometer.cli import main

    args = _save_pair(tmp_path, night_recording, day_recording, {"video.tracker.max_missed_frames": 7})
    assert main([*args, "--no-web", "--out", str(tmp_path / "out")]) == 0
    text = next((tmp_path / "out").glob("*.txt")).read_text("utf-8")
    assert "Ausgangspunkt: Einstellungen von tag.json.gz" in text
    assert "video.tracker.max_missed_frames" in text.split("Eingaben:")[0]


def test_cli_refuses_unreadable_or_repeated_data_files(tmp_path, night_recording, day_recording, capsys):
    from hupometer.cli import main

    args = _save_pair(tmp_path, night_recording, day_recording)
    (tmp_path / "kaputt.json.gz").write_bytes(b"kein gzip")
    out = ["--out", str(tmp_path / "out")]
    assert main([*args, "--data", str(tmp_path / "kaputt.json.gz"), *out]) == 2
    assert "nicht lesbar" in capsys.readouterr().err
    assert main([*args, "--data", args[2], *out]) == 2
    assert "doppelt" in capsys.readouterr().err


def test_sessions_with_another_image_size_or_rotation_are_refused(night_recording):
    from hupometer.calibrate.replay import Dataset
    from hupometer.calibrate.session import check_joint
    from hupometer.calibrate.tune import with_changes

    config, rec, _ = night_recording
    data = Dataset(rec.frames, rec.size)
    with pytest.raises(ValueError, match="Bildgröße"):
        check_joint([config, config], [data, Dataset(rec.frames, (640, 480))])
    with pytest.raises(ValueError, match="Drehung"):
        check_joint([config, with_changes(config, {"video.rotate": 180})], [data, data])
