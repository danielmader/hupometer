import numpy as np
import pytest

from hupometer.config import ConfigError, load_config
from hupometer.video.counter import VehicleCounter
from hupometer.video.detector import Detection
from hupometer.video.night import CrossingMerger, LightDetector, NightSwitch, group_lights


def night_cfg(**overrides):
    return load_config(overrides={"video": {"night": overrides}}).video.night


# --------------------------------------------------------------- Gruppieren


def test_front_and_rear_lights_of_one_car_form_one_detection():
    dets = group_lights([(100, 50, 6, 4), (166, 52, 5, 4)], gap_x=70, gap_y=20)
    assert len(dets) == 1
    d = dets[0]
    assert (d.x, d.y, d.x + d.w, d.y + d.h) == (100, 50, 171, 56)


def test_lights_of_two_cars_in_a_row_stay_separate():
    dets = group_lights([(10, 50, 6, 4), (200, 50, 6, 4)], gap_x=70, gap_y=20)
    assert len(dets) == 2


def test_lights_on_different_lanes_stay_separate():
    dets = group_lights([(100, 50, 6, 4), (100, 90, 6, 4)], gap_x=70, gap_y=20)
    assert len(dets) == 2


def test_grouping_is_transitive():
    """Scheinwerfer, Spiegelung und Rücklicht hintereinander: eine Gruppe,
    auch wenn erstes und letztes Licht weiter als gap_x auseinander liegen."""
    dets = group_lights([(0, 50, 5, 4), (60, 50, 5, 4), (120, 50, 5, 4)], gap_x=70, gap_y=20)
    assert len(dets) == 1


# ------------------------------------------------------------------ Lichter


def test_only_bright_moving_spots_count_as_lights():
    img = np.full((240, 320, 3), 20, np.uint8)
    img[100:104, 50:56] = 255  # Scheinwerfer, bewegt
    img[100:104, 110:115] = (0, 0, 255)  # Rücklicht (rot, BGR), bewegt
    img[150:200, 150:260] = 90  # Lichtkegel: bewegt, aber nicht hell
    img[20:24, 300:305] = 255  # Laterne: hell, aber nicht bewegt
    motion = np.zeros((240, 320), np.uint8)
    motion[90:110, 40:125] = 255
    motion[145:205, 145:265] = 255

    dets = LightDetector(night_cfg()).detect(img, motion)

    assert len(dets) == 1
    d = dets[0]
    assert (d.x, d.x + d.w) == (50, 115)


def test_tiny_bright_specks_are_ignored():
    img = np.full((240, 320, 3), 20, np.uint8)
    img[100, 50] = 255  # einzelnes Pixel: Rauschen
    motion = np.full((240, 320), 255, np.uint8)
    assert LightDetector(night_cfg(min_light_area_px=3)).detect(img, motion) == []


# ------------------------------------------------- Doppelzählungen vermeiden


def merger():
    return CrossingMerger(night_cfg(vehicle_length_px=100.0, group_gap_y_px=20.0))


def test_second_light_of_the_same_car_is_not_counted_again():
    """Rücklicht 80 px hinter dem Scheinwerfer, bei 50 px/s also 1,6 s später."""
    m = merger()
    assert not m.is_duplicate(t=10.0, direction=0, y=120.0, vx=50.0)
    assert m.is_duplicate(t=11.6, direction=0, y=125.0, vx=50.0)


def test_lights_are_merged_regardless_of_finishing_order():
    m = merger()
    assert not m.is_duplicate(t=11.2, direction=0, y=125.0, vx=50.0)
    assert m.is_duplicate(t=10.0, direction=0, y=120.0, vx=50.0)


def test_next_car_in_the_same_lane_counts():
    """Bei 80 px/s ist der Vordermann nach 2 s schon 160 px weiter."""
    m = merger()
    assert not m.is_duplicate(t=10.0, direction=0, y=120.0, vx=80.0)
    assert not m.is_duplicate(t=12.0, direction=0, y=120.0, vx=80.0)


def test_oncoming_car_and_other_lane_count():
    m = merger()
    assert not m.is_duplicate(t=10.0, direction=0, y=120.0, vx=50.0)
    assert not m.is_duplicate(t=10.2, direction=1, y=120.0, vx=-50.0)
    assert not m.is_duplicate(t=10.4, direction=0, y=150.0, vx=50.0)


def test_crawling_car_merges_at_most_three_seconds():
    m = merger()
    assert not m.is_duplicate(t=10.0, direction=0, y=120.0, vx=5.0)
    assert m.is_duplicate(t=12.9, direction=0, y=120.0, vx=5.0)
    assert not m.is_duplicate(t=13.2, direction=0, y=120.0, vx=5.0)


def test_counter_counts_a_long_car_with_two_light_tracks_once():
    """Scheinwerfer und Rücklicht 80 px auseinander: zu weit zum Gruppieren
    (70 px), also zwei Spuren, aber ein Fahrzeug."""
    cfg = load_config(overrides={"video": {"night": {"mode": "on"}}}).video
    counter = VehicleCounter(cfg, 320, 240, wall_clock=lambda t: t)
    counter.night_mode = True
    events = []
    for i in range(40):
        x = 100 + 5 * i
        dets = [Detection(x, 120, 6, 4, 24), Detection(x - 80, 121, 6, 4, 24)]
        events += counter.process(dets, [True, True], i / 10)
    events += counter.finish()
    assert len(events) == 1


# ---------------------------------------------------------------- Umschalten


def feed(sw: NightSwitch, brightness: float, seconds: float, t0: float, fps: float = 10.0) -> tuple[bool, float]:
    t = t0
    night = False
    for _ in range(int(seconds * fps)):
        night = sw.update(brightness, t)
        t += 1 / fps
    return night, t


def test_auto_switches_at_dusk_and_back_only_when_clearly_bright():
    sw = NightSwitch(night_cfg(mode="auto", enter_below=50.0, leave_above=70.0, brightness_window_s=10.0))
    night, t = feed(sw, 120, 30, 0.0)
    assert not night
    night, t = feed(sw, 20, 60, t)
    assert night
    night, t = feed(sw, 60, 60, t)  # zwischen den Schwellen: bleibt Nacht
    assert night
    night, t = feed(sw, 120, 60, t)
    assert not night


def test_short_headlight_flash_does_not_end_night():
    sw = NightSwitch(night_cfg(mode="auto", enter_below=50.0, leave_above=70.0, brightness_window_s=10.0))
    night, t = feed(sw, 20, 60, 0.0)
    assert night
    night, t = feed(sw, 200, 1, t)
    assert night


def test_fixed_modes_ignore_brightness():
    assert NightSwitch(night_cfg(mode="on")).update(200.0, 0.0)
    assert not NightSwitch(night_cfg(mode="off")).update(0.0, 0.0)


# ------------------------------------------------------------- Konfiguration


def test_night_thresholds_must_leave_a_gap():
    with pytest.raises(ConfigError, match="enter_below"):
        night_cfg(enter_below=70.0, leave_above=60.0)


def test_vehicle_length_must_be_positive():
    with pytest.raises(ConfigError, match="vehicle_length_px"):
        night_cfg(vehicle_length_px=0.0)


def test_unknown_night_mode_is_rejected():
    with pytest.raises(ConfigError, match="video.night.mode"):
        night_cfg(mode="nachts")
