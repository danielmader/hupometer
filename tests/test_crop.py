"""Zuschnitt des Kamerabilds (``[video.crop]``): abgeschnittene Bereiche
werden nie verarbeitet; Koordinaten beziehen sich weiter auf das ganze Bild."""

import numpy as np
import pytest

from hupometer.config import ConfigError, load_config
from hupometer.video.detector import Preprocessor
from hupometer.video.geometry import full_points, in_view, view_points

from .synth import Car, make_video
from .test_video import OVERRIDES

CROP = {"top": 0.25, "bottom": 0.0, "left": 0.0, "right": 0.0}


def cropped(crop=CROP, **video):
    return load_config(overrides={"video": {**OVERRIDES["video"], **video, "crop": crop}}).video


def test_preprocessor_cuts_the_bars_before_scaling():
    cfg = cropped({"top": 0.25, "bottom": 0.25, "left": 0.0, "right": 0.0})
    image = np.zeros((480, 640, 3), np.uint8)
    image[:120] = 255  # oberer Balken hell
    out = Preprocessor(cfg)(image)
    assert out.shape[:2] == (120, 320)
    assert out.max() == 0  # vom hellen Balken ist nichts übrig


def test_coordinates_stay_relative_to_the_whole_camera_image():
    crop = {"top": 0.2, "bottom": 0.2, "left": 0.1, "right": 0.3}
    cfg = cropped(crop, roi={"polygon": [[0.1, 0.2], [0.7, 0.2], [0.7, 0.8]]})
    view = in_view(cfg)
    np.testing.assert_allclose(view.roi.polygon, [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0]], atol=1e-9)
    assert view.crop.top == view.crop.left == 0.0
    assert in_view(view) == view  # zweimal angewendet ändert nichts
    pts = [[0.3, 0.5], [0.65, 0.25]]
    np.testing.assert_allclose(full_points(view_points(pts, cfg.crop), cfg.crop), pts)


def test_crop_must_leave_most_of_the_image():
    with pytest.raises(ConfigError, match="video.crop"):
        cropped({"top": 0.5, "bottom": 0.45, "left": 0.0, "right": 0.0})
    with pytest.raises(ConfigError, match="video.crop"):
        cropped({"top": -0.1, "bottom": 0.0, "left": 0.0, "right": 0.0})


def test_cropped_video_counts_like_the_whole_image(tmp_path):
    """Die Testszene liegt in der unteren Bildhälfte; oben ein Viertel
    abschneiden ändert weder Zählung noch Tempo."""
    import threading

    from hupometer.events import VehicleEvent
    from hupometer.video.pipeline import VideoPipeline
    from hupometer.video.source import OpenCVSource

    cars = [Car(40, 40, 4.5, +1, 0.5), Car(150, 30, 4.2, -1, 2.5)]
    path = make_video(tmp_path / "v.avi", cars, n_frames=300)

    def run(cfg):
        events = []
        src = OpenCVSource(cfg.__class__(**{**cfg.__dict__, "source": str(path)}))
        VideoPipeline(cfg, events.append, threading.Event(), source=src).run()
        return [(e.direction, round(e.speed_kmh or 0)) for e in events if isinstance(e, VehicleEvent)]

    plain = run(load_config(overrides=OVERRIDES).video)
    assert len(plain) == 2
    assert run(cropped()) == plain


def test_rough_speed_scale_is_given_in_whole_image_coordinates():
    from hupometer.calibrate.scale import CAR_LENGTH_M, _CarSample, _rough

    config = load_config(overrides={"video": {"crop": {"top": 0.5, "bottom": 0.0, "left": 0.0, "right": 0.0}}})
    # Autos in der Mitte des zugeschnittenen Bildes (320 x 120 px)
    cars = [_CarSample(160, y, 20 * CAR_LENGTH_M, CAR_LENGTH_M, 0.0) for y in (50, 55, 60, 65, 70)]
    image = _rough(config, cars, (320, 120)).changes["video.speed.image_points"]
    assert all(0.5 <= y <= 1.0 for _, y in image)


def test_preview_clicks_are_converted_to_whole_image_coordinates():
    """Die Vorschau zeigt das zugeschnittene Bild; ihre Klickwerte sollen
    sich trotzdem auf das ganze Kamerabild beziehen."""
    from hupometer.tools.preview_server import page

    html = page({}, cropped({"top": 0.2, "bottom": 0.1, "left": 0.05, "right": 0.0}).crop)
    assert "const CROP={top:0.2,bottom:0.1,left:0.05,right:0.0};" in html


@pytest.mark.parametrize("rotate, size", [(0, (320, 240)), (90, (320, 427)), (270, (320, 427))])
def test_check_computes_the_size_the_detection_works_with(rotate, size):
    """Gedreht um 90° ist das Kamerabild hochkant (2026-12-12: check rechnete quer)."""
    from hupometer.config import load_config
    from hupometer.tools.check import _process_size

    assert _process_size(load_config(overrides={"video": {"rotate": rotate}}).video) == size
