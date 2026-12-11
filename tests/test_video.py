import threading

import pytest

from verkehrszaehler.config import load_config
from verkehrszaehler.events import OperationTick, VehicleEvent
from verkehrszaehler.video.detector import Detection
from verkehrszaehler.video.pipeline import VideoPipeline
from verkehrszaehler.video.source import OpenCVSource
from verkehrszaehler.video.tracker import CentroidTracker

from .synth import IMAGE_POINTS, WORLD_POINTS, Car, make_video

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
