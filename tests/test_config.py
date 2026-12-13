from pathlib import Path

import pytest

from hupometer.config import ConfigError, load_config

ROOT = Path(__file__).resolve().parents[1]


def write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "standort.toml"
    p.write_text(text, encoding="utf-8")
    return p


def test_defaults_load():
    cfg = load_config()
    assert cfg.video.process_width == 320
    assert cfg.audio.horn.harmonics == 5
    assert cfg.video.classify.classes[-1].max is None


def test_example_config_is_valid():
    cfg = load_config(ROOT / "config" / "standort.example.toml")
    assert cfg.video.speed.enabled
    assert cfg.video.classify.mode == "length_m"
    assert cfg.site.speed_limit_kmh == 30


def test_override_merges_tables(tmp_path):
    cfg = load_config(write(tmp_path, "[video.detector]\nmin_area_px = 300\n"))
    assert cfg.video.detector.min_area_px == 300
    assert cfg.video.detector.history == 500  # Rest bleibt Standard


def test_unknown_key_with_suggestion(tmp_path):
    with pytest.raises(ConfigError, match="min_area_px"):
        load_config(write(tmp_path, "[video.detector]\nmin_aera_px = 300\n"))


def test_type_error(tmp_path):
    with pytest.raises(ConfigError, match="ganze Zahl"):
        load_config(write(tmp_path, "[video]\nprocess_width = 'breit'\n"))


def test_length_mode_requires_speed(tmp_path):
    with pytest.raises(ConfigError, match="length_m"):
        load_config(write(tmp_path, "[video.classify]\nmode = 'length_m'\n"))


def test_speed_requires_four_points(tmp_path):
    text = "[video.speed]\nenabled = true\nimage_points = [[0.1,0.1],[0.2,0.2]]\n"
    with pytest.raises(ConfigError, match="genau 4"):
        load_config(write(tmp_path, text))


def test_normalized_coordinates_checked(tmp_path):
    with pytest.raises(ConfigError, match="zwischen 0 und 1"):
        load_config(write(tmp_path, "[video.counting]\nline = [[160, 0], [160, 240]]\n"))


def test_horn_band_checked(tmp_path):
    with pytest.raises(ConfigError, match="f_min_hz"):
        load_config(write(tmp_path, "[audio.horn]\nf_min_hz = 900.0\n"))


def test_defaults_are_read_once_so_a_running_program_keeps_them(monkeypatch):
    """Eine lange Kalibrierung lief weiter, während default.toml einen neuen
    Abschnitt bekam; danach scheiterte jedes with_changes an 'Unbekannter
    Schlüssel' (2026-12-12)."""
    from importlib import resources

    from hupometer.config import load_config, load_default_dict

    first = load_default_dict()
    first["site"]["name"] = "verändert"  # eine Kopie, nicht der gemerkte Stand

    def changed(_package):
        raise AssertionError("default.toml erneut gelesen")

    monkeypatch.setattr(resources, "files", changed)
    assert load_default_dict()["site"]["name"] != "verändert"
    assert load_config().site.name
