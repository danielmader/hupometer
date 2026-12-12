"""Punkte aus der Vorschau direkt in die Standortdatei schreiben."""

import pytest

from hupometer.config import ConfigError, load_config
from hupometer.tools.site_file import apply_points, set_value

SITE = """# Mein Standort
[site]
name = "Test"   # Kommentar bleibt

[video.roi]
# geklickt
polygon = [[0.0, 0.3],
           [1.0, 0.4], [1.0, 0.7]]

[video.counting]
direction_names = ["a", "b"]
"""


def test_replaces_a_value_over_several_lines_and_keeps_comments():
    out = set_value(SITE, "video.roi", "polygon", [[0.1, 0.2], [0.9, 0.2], [0.9, 0.8]])
    assert "polygon = [[0.1, 0.2], [0.9, 0.2], [0.9, 0.8]]\n" in out
    assert "[1.0, 0.4]" not in out
    assert "# geklickt" in out and 'name = "Test"   # Kommentar bleibt' in out


def test_adds_a_missing_key_to_its_section_and_a_missing_section_at_the_end():
    out = set_value(SITE, "video.counting", "line", [[0.5, 0.0], [0.5, 1.0]])
    assert '[video.counting]\nline = [[0.5, 0.0], [0.5, 1.0]]\ndirection_names = ["a", "b"]' in out
    out = set_value(SITE, "video.speed", "image_points", [[0.1, 0.5], [0.9, 0.5], [0.9, 0.9], [0.1, 0.9]])
    assert out.endswith("\n[video.speed]\nimage_points = [[0.1, 0.5], [0.9, 0.5], [0.9, 0.9], [0.1, 0.9]]\n")


def test_apply_writes_a_valid_site_file(tmp_path):
    site = tmp_path / "standort.toml"
    site.write_text(SITE, "utf-8")
    message = apply_points(site, "line", [[0.5, 0.2], [0.5, 0.9]])
    assert "Zähllinie" in message
    assert load_config(site).video.counting.line == [[0.5, 0.2], [0.5, 0.9]]


def test_apply_refuses_what_the_configuration_would_refuse(tmp_path):
    site = tmp_path / "standort.toml"
    site.write_text(SITE, "utf-8")
    with pytest.raises(ConfigError):
        apply_points(site, "roi", [[0.1, 0.2], [0.9, 0.2]])  # zu wenige Punkte
    with pytest.raises(ValueError, match="Art"):
        apply_points(site, "himmel", [[0.1, 0.2]])
    assert site.read_text("utf-8") == SITE  # unverändert


def test_preview_writes_only_on_request_of_its_own_page(tmp_path):
    import http.client
    import json
    import threading
    from http.server import ThreadingHTTPServer

    from hupometer.tools.preview_server import FrameStore, make_handler

    calls = []

    def apply(kind, points):
        calls.append((kind, points))
        return "ok"

    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(FrameStore(), dict, apply=apply))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:

        def post(headers):
            body = json.dumps({"kind": "line", "points": [[0.5, 0.2], [0.5, 0.9]]}).encode()
            conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
            conn.request("POST", "/apply", body, {"Content-Type": "application/json", **headers})
            status = conn.getresponse().status
            conn.close()
            return status

        assert post({}) == 403
        assert post({"X-Hupometer": "1"}) == 200
    finally:
        server.shutdown()
    assert calls == [("line", [[0.5, 0.2], [0.5, 0.9]])]


def test_apply_refuses_empty_points_instead_of_clearing_the_value(tmp_path):
    site = tmp_path / "standort.toml"
    site.write_text(SITE, "utf-8")
    with pytest.raises(ValueError, match="Punkte"):
        apply_points(site, "roi", [])
    assert site.read_text("utf-8") == SITE


def test_speed_points_must_be_four_even_while_speed_is_off(tmp_path):
    site = tmp_path / "standort.toml"
    site.write_text(SITE, "utf-8")
    with pytest.raises(ValueError, match="4"):
        apply_points(site, "speed", [[0.1, 0.5], [0.9, 0.5]])
    assert site.read_text("utf-8") == SITE


def test_finds_a_key_after_a_value_with_bracketed_lines():
    text = "[video.speed]\nworld_points = [\n  [0.0, 0.0],\n  [0.0, 6.0],\n]\nimage_points = []\n\n[site]\n"
    out = set_value(text, "video.speed", "image_points", [[0.1, 0.2]])
    assert out.count("image_points") == 1
    assert "image_points = [[0.1, 0.2]]\n\n[site]" in out


def test_a_line_clicked_the_other_way_round_keeps_the_direction_names(tmp_path):
    """2026-12-12: unten nach oben geklickt, und „nach rechts“ stand am Pfeil nach links."""
    site = tmp_path / "standort.toml"
    site.write_text(SITE, "utf-8")  # Standardlinie: von oben nach unten
    message = apply_points(site, "line", [[0.5, 0.9], [0.5, 0.2]])
    assert load_config(site).video.counting.line == [[0.5, 0.2], [0.5, 0.9]]
    assert "umgedreht" in message
    message = apply_points(site, "line", [[0.4, 0.1], [0.6, 0.8]])  # gleiche Richtung: bleibt
    assert load_config(site).video.counting.line == [[0.4, 0.1], [0.6, 0.8]]
    assert "umgedreht" not in message


def test_a_line_needs_exactly_two_points(tmp_path):
    site = tmp_path / "standort.toml"
    site.write_text(SITE, "utf-8")
    for points in ([[0.5, 0.2]], [[0.5, 0.2], [0.5, 0.5], [0.5, 0.9]]):
        with pytest.raises(ValueError, match="genau 2 Punkte"):
            apply_points(site, "line", points)


def test_a_line_of_one_point_is_refused_with_a_message(tmp_path):
    site = tmp_path / "standort.toml"
    site.write_text(SITE, "utf-8")
    with pytest.raises(ConfigError, match="verschieden"):
        apply_points(site, "line", [[0.5, 0.5], [0.5001, 0.5001]])  # gerundet derselbe Punkt
    assert site.read_text("utf-8") == SITE


def test_the_button_repairs_a_broken_line(tmp_path):
    site = tmp_path / "standort.toml"
    site.write_text(SITE.replace('direction_names = ["a", "b"]', "line = [[0.5, 0.5], [0.5, 0.5]]"), "utf-8")
    apply_points(site, "line", [[0.5, 0.9], [0.5, 0.2]])
    assert load_config(site).video.counting.line == [[0.5, 0.9], [0.5, 0.2]]


def test_the_direction_is_judged_in_image_pixels_and_not_guessed_across(tmp_path):
    site = tmp_path / "standort.toml"
    wide = "[video]\ncapture_width = 1920\ncapture_height = 1080\n[video.counting]\nline = [[0.2, 0.2], [0.8, 0.8]]\n"
    site.write_text(wide, "utf-8")
    # normiert fast quer, in Pixeln entgegen der alten Linie
    apply_points(site, "line", [[0.75, 0.25], [0.3, 0.75]])
    assert load_config(site).video.counting.line == [[0.3, 0.75], [0.75, 0.25]]
    # quer zur alten Linie: nicht raten, sondern auf die Pfeile verweisen
    message = apply_points(site, "line", [[0.35, 0.1], [0.63, 0.9]])
    assert load_config(site).video.counting.line == [[0.35, 0.1], [0.63, 0.9]]
    assert "Pfeile" in message


def test_writing_keeps_a_link_to_the_site_file(tmp_path):
    real = tmp_path / "echt.toml"
    real.write_text(SITE, "utf-8")
    link = tmp_path / "standort.toml"
    link.symlink_to(real)
    apply_points(link, "line", [[0.5, 0.2], [0.5, 0.9]])
    assert link.is_symlink() and load_config(real).video.counting.line == [[0.5, 0.2], [0.5, 0.9]]


def test_writing_keeps_windows_line_endings(tmp_path):
    site = tmp_path / "standort.toml"
    site.write_bytes(SITE.replace("\n", "\r\n").encode())
    apply_points(site, "line", [[0.5, 0.2], [0.5, 0.9]])
    raw = site.read_bytes()
    assert raw.count(b"\r\n") == raw.count(b"\n")
