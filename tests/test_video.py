import threading

import pytest

from hupometer.config import load_config
from hupometer.events import OperationTick, VehicleEvent
from hupometer.video.detector import Detection
from hupometer.video.pipeline import VideoPipeline
from hupometer.video.source import OpenCVSource
from hupometer.video.tracker import CentroidTracker

from .synth import IMAGE_POINTS, WORLD_POINTS, Car, make_night_video, make_video

OVERRIDES = {
    "video": {
        "max_fps": 0.0,
        "detector": {"warmup_frames": 30, "history": 200},
        "speed": {"enabled": True, "image_points": IMAGE_POINTS, "world_points": WORLD_POINTS},
        "classify": {
            "mode": "length_m",
            "classes": [{"name": "zweirad", "max": 2.6}, {"name": "pkw", "max": 6.5}, {"name": "lkw_bus"}],
        },
        "counting": {"direction_names": ["nach_rechts", "nach_links"]},
    }
}


def test_tracker_follows_two_objects():
    cfg = load_config().video.tracker
    tr = CentroidTracker(cfg)
    for i in range(10):
        dets = [Detection(10 + 10 * i, 50, 20, 10, 200), Detection(300 - 10 * i, 150, 20, 10, 200)]
        tr.update(dets, i / 10, [True, True])
    assert len(tr.tracks) == 2
    assert all(len(t.observations) == 10 for t in tr.tracks.values())


def light_group_entering(tr: CentroidTracker) -> None:
    """Ein Scheinwerfer fährt nach rechts; ab Bild 5 ist auch das Rücklicht
    im Bild, die Gruppe wird links 60 px breiter und ihr Schwerpunkt
    springt um 30 px zurück."""
    for i in range(10):
        x = 100 + 5 * i
        det = Detection(x, 50, 6, 4, 24) if i < 5 else Detection(x - 60, 50, 66, 4, 48)
        tr.update([det], i / 10, [True])


def test_tracker_keeps_light_group_when_rear_light_joins():
    tr = CentroidTracker(load_config().video.tracker)
    tr.match_overlap = True
    light_group_entering(tr)
    assert [len(t.observations) for t in tr.tracks.values()] == [10]


def test_tracker_matches_by_distance_only_by_default():
    tr = CentroidTracker(load_config().video.tracker)
    light_group_entering(tr)
    assert len(tr.tracks) == 2


def run_video(path, overrides=OVERRIDES):
    cfg = load_config(overrides=overrides)
    events = []
    src = OpenCVSource(cfg.video.__class__(**{**cfg.video.__dict__, "source": str(path)}))
    pipe = VideoPipeline(cfg.video, events.append, threading.Event(), source=src)
    pipe.run()
    return [e for e in events if isinstance(e, VehicleEvent)], [e for e in events if isinstance(e, OperationTick)]


@pytest.fixture(scope="module")
def scene_video(tmp_path_factory):
    cars = [
        Car(start_frame=40, speed_kmh=50, length_m=4.5, direction=+1, lane_y_m=0.5),
        Car(start_frame=110, speed_kmh=30, length_m=4.2, direction=-1, lane_y_m=2.5, gray=60),
        Car(start_frame=200, speed_kmh=40, length_m=10.0, direction=+1, lane_y_m=0.5, height_m=3.0, gray=30),
        Car(start_frame=300, speed_kmh=20, length_m=1.8, direction=-1, lane_y_m=2.5, height_m=1.6, gray=20),
    ]
    path = tmp_path_factory.mktemp("video") / "szene.avi"
    return make_video(path, cars, n_frames=420), cars


def test_counts_directions_speed_and_class(scene_video):
    path, cars = scene_video
    vehicles, ticks = run_video(path)
    assert len(vehicles) == len(cars), vehicles
    vehicles.sort(key=lambda e: e.wall_time)
    for ev, car in zip(vehicles, cars):
        assert ev.direction == ("nach_rechts" if car.direction > 0 else "nach_links")
        assert ev.speed_kmh is not None
        assert ev.speed_kmh == pytest.approx(car.speed_kmh, rel=0.08), (ev, car)
    assert [e.vehicle_class for e in vehicles] == ["pkw", "pkw", "lkw_bus", "zweirad"]
    assert sum(t.frames for t in ticks) == 420


def test_frame_rate_limit_still_counts(scene_video):
    """Mit 8 fps (wie auf einem ausgelasteten Pi 2) muss es noch funktionieren."""
    path, cars = scene_video
    ov = {"video": {**OVERRIDES["video"], "max_fps": 8.0, "detector": {"warmup_frames": 15, "history": 100}}}
    vehicles, _ = run_video(path, ov)
    assert len(vehicles) == len(cars)
    for ev in vehicles:
        assert ev.speed_kmh is not None


def test_encounter_and_handover_at_border(tmp_path):
    """Gegenverkehr: Ein Auto verlässt das Bild rechts, während das nächste
    rechts hereinkommt, und beide begegnen sich in der Bildmitte."""
    cars = [
        Car(start_frame=30, speed_kmh=50, length_m=4.5, direction=+1, lane_y_m=0.5),
        Car(start_frame=60, speed_kmh=30, length_m=4.2, direction=-1, lane_y_m=2.5, gray=60),
        Car(start_frame=75, speed_kmh=45, length_m=4.0, direction=+1, lane_y_m=0.5, gray=90),
    ]
    path = make_video(tmp_path / "begegnung.avi", cars, n_frames=200)
    ov = {"video": {**OVERRIDES["video"], "max_fps": 12.0, "detector": {"warmup_frames": 20, "history": 200}}}
    vehicles, _ = run_video(path, ov)
    vehicles.sort(key=lambda e: e.wall_time)
    assert [e.direction for e in vehicles] == ["nach_rechts", "nach_links", "nach_rechts"]
    for ev, car in zip(vehicles, cars):
        assert ev.speed_kmh == pytest.approx(car.speed_kmh, rel=0.08)


def test_night_counts_cars_by_their_lights_not_by_the_cone(tmp_path):
    """Nachts zählt jedes Fahrzeug genau einmal, obwohl ihm ein Lichtkegel
    vorausläuft; die Größe ist nachts nicht messbar."""
    cars = [
        Car(start_frame=40, speed_kmh=40, length_m=4.5, direction=+1, lane_y_m=0.5),
        Car(start_frame=150, speed_kmh=30, length_m=4.2, direction=-1, lane_y_m=2.5),
    ]
    path = make_night_video(tmp_path / "nacht.avi", cars, n_frames=300)
    ov = {"video": {**OVERRIDES["video"], "max_fps": 12.0, "detector": {"warmup_frames": 20, "history": 200}}}
    vehicles, _ = run_video(path, ov)
    vehicles.sort(key=lambda e: e.wall_time)
    assert [e.direction for e in vehicles] == ["nach_rechts", "nach_links"], vehicles
    assert {e.vehicle_class for e in vehicles} == {"unbekannt"}


@pytest.mark.parametrize(
    ("source", "v4l2"),
    [
        ("0", True),
        ("/dev/video0", True),
        ("/dev/v4l/by-id/usb-DICOTA_Webcam-video-index0", True),
        ("/dev/v4l/by-path/platform-3f980000.usb-usb-0:1.3:1.0-video-index0", True),
        ("rtsp://kamera/stream", False),
    ],
)
def test_cameras_open_with_v4l2_also_by_their_stable_name(source, v4l2):
    """Nur mit V4L2 wirken Format, Auflösung und Puffergröße sicher; die
    Wahl soll nicht vom OpenCV-Build abhängen."""
    from hupometer.video.source import uses_v4l2

    assert uses_v4l2(int(source) if source.isdigit() else source) is v4l2


def test_a_jump_back_over_the_line_does_not_count_the_opposite_direction():
    """Nachts springt eine Spur zwischen einem einzelnen Licht und der ganzen
    Lichtgruppe; ihr Mittelpunkt hüpft dabei zurück über die Zähllinie
    (Aufnahme 2026-12-11 20:28, 83 s und 183 s). Gezählt wird die Richtung,
    in die das Fahrzeug fährt."""
    from hupometer.video.counter import VehicleCounter
    from hupometer.video.tracker import Observation, Track

    cfg = load_config(overrides={"video": {"counting": {"line": [[0.5, 0.0], [0.5, 1.0]]}}}).video
    counter = VehicleCounter(cfg, 320, 240, wall_clock=lambda t: t)
    tr = Track(id=1)
    # Mittelpunkte wie Spur 16 der Aufnahme; Zähllinie bei x = 160
    for k, x in enumerate([171, 177, 154, 157, 165, 171, 179, 184]):
        tr.observations.append(Observation(k / 15, Detection(x - 3, 120, 6, 6, 30), True))
        counter._check_crossing(tr)
    events = counter._finalize([tr])
    assert [ev.direction for ev in events] == [cfg.counting.direction_names[0]]
    assert events[0].wall_time == pytest.approx(4 / 15)
