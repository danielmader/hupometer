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


# ------------------------------------------------------ mehrere Werte, Verlauf


def test_remove_value_drops_a_key_over_several_lines_and_keeps_the_rest():
    from hupometer.tools.site_file import remove_value

    out = remove_value(SITE, "video.roi", "polygon")
    assert "polygon" not in out and "[1.0, 0.4]" not in out
    assert "[video.roi]\n# geklickt\n" in out and 'name = "Test"   # Kommentar bleibt' in out
    assert remove_value(SITE, "video.speed", "enabled") == SITE  # fehlt schon


def test_write_values_checks_only_the_result_of_all_changes(tmp_path):
    from hupometer.tools.site_file import write_values

    site = tmp_path / "standort.toml"
    site.write_text(SITE, "utf-8")
    # einzeln wäre "enabled = true" ohne Punkte ungültig
    write_values(
        site,
        {
            "video.speed.enabled": True,
            "video.speed.image_points": [[0.1, 0.5], [0.9, 0.5], [0.9, 0.9], [0.1, 0.9]],
            "video.speed.world_points": [[0.0, 0.0], [20.0, 0.0], [20.0, 3.0], [0.0, 3.0]],
            "video.roi.polygon": None,  # zurück auf den Standard
        },
        "Tempo",
    )
    cfg = load_config(site)
    assert cfg.video.speed.enabled and cfg.video.roi.polygon == []
    assert "# Mein Standort" in site.read_text("utf-8")


def test_every_write_keeps_the_previous_version_and_restores_it(tmp_path):
    from hupometer.tools.site_file import history, restore, write_value

    site = tmp_path / "standort.toml"
    site.write_text(SITE, "utf-8")
    write_value(site, "video.detector", "min_area_px", 300, "Mindestfläche")
    changed = site.read_text("utf-8")
    versions = history(site)
    assert [v.note for v in versions] == ["Mindestfläche"]
    message = restore(site, versions[0].id)
    assert site.read_text("utf-8") == SITE
    assert "wiederhergestellt" in message
    # auch das Wiederherstellen lässt sich zurücknehmen
    newest = history(site)[0]
    assert "Wiederherstellung" in newest.note
    restore(site, newest.id)
    assert site.read_text("utf-8") == changed


def test_a_refused_write_changes_nothing_and_keeps_no_version(tmp_path):
    from hupometer.tools.site_file import history, write_values

    site = tmp_path / "standort.toml"
    site.write_text(SITE, "utf-8")
    with pytest.raises(ConfigError):
        write_values(site, {"video.roi.polygon": [[0.1, 0.2]]}, "kaputt")
    assert site.read_text("utf-8") == SITE
    assert history(site) == []


def test_history_keeps_the_newest_versions_only(tmp_path):
    from hupometer.tools import site_file

    site = tmp_path / "standort.toml"
    site.write_text(SITE, "utf-8")
    for area in range(site_file.MAX_VERSIONS + 3):
        site_file.write_value(site, "video.detector", "min_area_px", 100 + area, f"Fläche {area}")
    versions = site_file.history(site)
    assert len(versions) == site_file.MAX_VERSIONS
    assert versions[0].note == f"Fläche {site_file.MAX_VERSIONS + 2}"
    stored = list(site_file.history_dir(site).glob("*.toml"))
    assert len(stored) == site_file.MAX_VERSIONS


def test_reset_keeps_camera_microphone_and_database(tmp_path):
    from hupometer.tools.site_file import history, reset

    site = tmp_path / "standort.toml"
    site.write_text(
        SITE
        + '[video]\nsource = "/dev/video2"\ncapture_fps = 10\nrotate = 180\n'
        + '[video.detector]\nmin_area_px = 300\n[audio]\ndevice = "plughw:1,0"\n'
        + '[storage]\ndatabase = "/tmp/x.sqlite"\ninterval_minutes = 5\n',
        "utf-8",
    )
    reset(site)
    cfg = load_config(site)
    default = load_config()
    assert cfg.video.source == "/dev/video2" and cfg.video.capture_fps == 10
    assert cfg.audio.device == "plughw:1,0" and cfg.storage.database == "/tmp/x.sqlite"
    assert cfg.site.name == "Test"
    assert cfg.video.detector.min_area_px == default.video.detector.min_area_px
    assert cfg.video.roi.polygon == []
    assert history(site)[0].note == "Alles zurückgesetzt"


def test_a_key_written_in_another_form_is_refused_not_reported_as_changed(tmp_path):
    """``remove_value`` und ``set_value`` kennen nur ``[abschnitt] schlüssel = …``."""
    from hupometer.tools.site_file import write_values

    site = tmp_path / "standort.toml"
    dotted = SITE + "\n[video]\nspeed.min_track_length_m = 5.0\n"
    site.write_text(dotted, "utf-8")
    with pytest.raises(ValueError, match="im Editor"):
        write_values(site, {"video.speed.min_track_length_m": None}, "Standard")
    assert site.read_text("utf-8") == dotted
    # ein Abschnittskopf in einer mehrzeiligen Zeichenkette ist kein Abschnitt
    tricky = '[site]\nname = """Test\n[video]\nrotate = 90\n"""\n'
    site.write_text(tricky, "utf-8")
    with pytest.raises(ValueError, match="im Editor"):
        write_values(site, {"video.rotate": 180}, "Drehung")
    assert site.read_text("utf-8") == tricky


def test_history_belongs_to_the_owner_of_the_site_file(tmp_path, monkeypatch):
    """Mit sudo angelegt, darf der Verlauf spätere Änderungen ohne sudo nicht sperren."""
    from hupometer.tools import site_file

    site = tmp_path / "standort.toml"
    site.write_text(SITE, "utf-8")
    owned = []
    monkeypatch.setattr(site_file.os, "chown", lambda p, uid, gid: owned.append(str(p)))
    site_file.write_value(site, "video.detector", "min_area_px", 300, "Fläche")
    folder = site_file.history_dir(site)
    assert str(folder) in owned
    assert str(folder / ".verlauf.json.neu") in owned  # wird zu verlauf.json
    assert any(p.endswith(".toml") and str(folder) in p for p in owned)


def test_reset_keeps_how_the_camera_is_mounted_and_the_interval(tmp_path):
    from hupometer.tools.site_file import reset

    site = tmp_path / "standort.toml"
    site.write_text(
        SITE + "[video]\nrotate = 180\nflip_horizontal = true\n[video.crop]\ntop = 0.2\n"
        "[storage]\ninterval_minutes = 5\n",
        "utf-8",
    )
    reset(site)
    cfg = load_config(site)
    assert cfg.video.rotate == 180 and cfg.video.flip_horizontal and cfg.video.crop.top == 0.2
    assert cfg.storage.interval_minutes == 5


def _write_many(path, start, n):
    from hupometer.tools.site_file import write_value

    for i in range(n):
        write_value(path, "video.detector", "min_area_px", start + i, "parallel")


def test_two_processes_writing_at_once_keep_a_valid_file(tmp_path):
    import multiprocessing

    from hupometer.tools.site_file import history

    site = tmp_path / "standort.toml"
    site.write_text(SITE, "utf-8")
    ctx = multiprocessing.get_context("spawn")
    procs = [ctx.Process(target=_write_many, args=(site, start, 25)) for start in (1000, 2000)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(60)
    assert [p.exitcode for p in procs] == [0, 0]
    assert load_config(site).video.detector.min_area_px in (1024, 2024)
    assert len(history(site)) == 30
    assert not list(tmp_path.glob(".*.neu"))


def test_a_broken_history_index_is_ignored(tmp_path):
    from hupometer.tools.site_file import history, history_dir, write_value

    site = tmp_path / "standort.toml"
    site.write_text(SITE, "utf-8")
    write_value(site, "video.detector", "min_area_px", 300, "Fläche")
    index = history_dir(site) / "verlauf.json"
    for broken in ("17", '[{"id": "20261213-120000-000000"}]', "kaputt"):
        index.write_text(broken, "utf-8")
        assert history(site) == []
    write_value(site, "video.detector", "min_area_px", 400, "neu")
    assert [v.note for v in history(site)] == ["neu", "(Notiz verloren)"]  # die Fassung von vorher bleibt


def test_a_line_separator_in_a_value_does_not_block_later_writes(tmp_path):
    """TOML erlaubt U+2028 & Co. in Zeichenketten; ``str.splitlines`` trennt dort."""
    from hupometer.tools.site_file import write_value

    site = tmp_path / "standort.toml"
    site.write_text(SITE + "# Notiz mit Trenner\x85und mehr\n", "utf-8")
    write_value(site, "site", "name", "A B\x85C\nD\x7f")
    write_value(site, "video.detector", "min_area_px", 300)
    cfg = load_config(site)
    assert cfg.site.name == "A B\x85C\nD\x7f" and cfg.video.detector.min_area_px == 300
    assert "# Notiz mit Trenner\x85und mehr" in site.read_text("utf-8")


def test_a_lost_history_index_keeps_the_stored_versions(tmp_path):
    """Ein Stromausfall kann ``verlauf.json`` leeren; die Fassungen bleiben."""
    from hupometer.tools.site_file import history, history_dir, write_value

    site = tmp_path / "standort.toml"
    site.write_text(SITE, "utf-8")
    for area in range(100, 105):
        write_value(site, "video.detector", "min_area_px", area, f"Fläche {area}")
    (history_dir(site) / "verlauf.json").write_text("", "utf-8")
    write_value(site, "video.detector", "min_area_px", 200, "danach")
    notes = [v.note for v in history(site)]
    assert len(notes) == 6 and notes[0] == "danach"


def test_reset_keeps_the_microphone_calibration_and_the_speed_limit(tmp_path):
    from hupometer.tools.site_file import reset

    site = tmp_path / "standort.toml"
    site.write_text(
        SITE.replace('name = "Test"', 'name = "Test"\nspeed_limit_kmh = 30')
        + "[audio]\nsample_rate = 48000\ncalibration_offset_db = 3.5\n",
        "utf-8",
    )
    reset(site)
    cfg = load_config(site)
    assert cfg.audio.sample_rate == 48000 and cfg.audio.calibration_offset_db == 3.5
    assert cfg.site.speed_limit_kmh == 30


def test_the_history_is_as_private_as_the_site_file(tmp_path):
    from hupometer.tools.site_file import history_dir, write_value

    site = tmp_path / "standort.toml"
    site.write_text(SITE, "utf-8")
    site.chmod(0o600)
    write_value(site, "video.detector", "min_area_px", 300)
    folder = history_dir(site)
    for p in [folder, *folder.iterdir()]:
        assert p.stat().st_mode & 0o077 == 0, p


def test_a_change_that_breaks_toml_gets_the_message_for_the_editor(tmp_path):
    from hupometer.tools.site_file import write_values

    site = tmp_path / "standort.toml"
    inline = "[video]\nroi = { polygon = [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0]] }\n"
    site.write_text(inline, "utf-8")
    with pytest.raises(ValueError, match="im Editor"):
        write_values(site, {"video.roi.polygon": [[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]]}, "Bereich")
    assert site.read_text("utf-8") == inline


def test_a_refused_write_names_the_site_file_not_its_temporary_copy(tmp_path):
    from hupometer.tools.site_file import write_value

    site = tmp_path / "standort.toml"
    site.write_text(SITE + "[audio\n", "utf-8")  # schon vorher kaputt
    with pytest.raises(ConfigError) as refused:
        write_value(site, "video.detector", "min_area_px", 300)
    assert str(site) in str(refused.value) and ".neu" not in str(refused.value)


def test_a_clock_set_back_keeps_the_newest_version_on_top(tmp_path, monkeypatch):
    """Der Pi 2 hat keine Uhr mit Batterie: nach einem Stromausfall kann die Zeit zurückspringen."""
    from datetime import datetime

    from hupometer.tools import site_file

    site = tmp_path / "standort.toml"
    site.write_text(SITE, "utf-8")
    monkeypatch.setattr(site_file, "MAX_VERSIONS", 3)
    for area in range(100, 103):
        site_file.write_value(site, "video.detector", "min_area_px", area, f"Fläche {area}")

    class Back(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(1970, 1, 1, 0, 0, 5)

    monkeypatch.setattr(site_file, "datetime", Back)
    site_file.write_value(site, "video.detector", "min_area_px", 200, "zurück")
    assert [v.note for v in site_file.history(site)] == ["zurück", "Fläche 102", "Fläche 101"]


def test_a_read_only_site_file_still_gets_a_history(tmp_path):
    import os

    from hupometer.tools.site_file import history, write_value

    if os.geteuid() == 0:
        pytest.skip("root darf alles")
    site = tmp_path / "standort.toml"
    site.write_text(SITE, "utf-8")
    site.chmod(0o444)
    write_value(site, "video.detector", "min_area_px", 300, "Fläche")
    assert load_config(site).video.detector.min_area_px == 300 and len(history(site)) == 1


def test_a_file_with_old_mac_line_endings_can_be_changed(tmp_path):
    """``load_config`` liest mit universellen Zeilenenden, also auch ein einzelnes CR."""
    from hupometer.tools.site_file import write_value

    site = tmp_path / "standort.toml"
    site.write_bytes(SITE.replace("\n", "\r").encode())
    write_value(site, "site", "name", "Neu")
    assert load_config(site).site.name == "Neu"


def test_a_stray_file_in_the_history_does_not_block_writes(tmp_path):
    from hupometer.tools.site_file import history_dir, write_value

    site = tmp_path / "standort.toml"
    site.write_text(SITE, "utf-8")
    write_value(site, "video.detector", "min_area_px", 300)
    (history_dir(site) / "20261399-000000-000000.toml").write_text("", "utf-8")
    write_value(site, "video.detector", "min_area_px", 400)
    assert load_config(site).video.detector.min_area_px == 400


def test_a_leftover_read_only_index_copy_does_not_block_writes(tmp_path):
    """Stromausfall zwischen Schreiben und Umbenennen des Verzeichnisses."""
    import os

    from hupometer.tools.site_file import history, history_dir, write_value

    if os.geteuid() == 0:
        pytest.skip("root darf alles")
    site = tmp_path / "standort.toml"
    site.write_text(SITE, "utf-8")
    site.chmod(0o444)
    write_value(site, "video.detector", "min_area_px", 300)
    leftover = history_dir(site) / ".verlauf.json.neu"
    leftover.write_text("[]", "utf-8")
    leftover.chmod(0o444)
    write_value(site, "video.detector", "min_area_px", 400)
    assert len(history(site)) == 2


def test_a_new_section_in_a_file_with_old_mac_line_endings_gets_lf(tmp_path):
    from hupometer.tools.site_file import write_value

    site = tmp_path / "standort.toml"
    site.write_bytes(b'[site]\rname = "x"\r')
    write_value(site, "video.detector", "min_area_px", 300)
    assert b"\r" not in site.read_bytes()
    assert load_config(site).video.detector.min_area_px == 300


def test_two_versions_stored_at_the_same_moment_are_both_kept(tmp_path, monkeypatch):
    from datetime import datetime

    from hupometer.tools import site_file

    class Stuck(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 13, 12, 0, 0, 5)

    site = tmp_path / "standort.toml"
    site.write_text(SITE, "utf-8")
    monkeypatch.setattr(site_file, "datetime", Stuck)
    site_file.write_value(site, "video.detector", "min_area_px", 300, "erste")
    site_file.write_value(site, "video.detector", "min_area_px", 400, "zweite")
    versions = site_file.history(site)
    assert [v.note for v in versions] == ["zweite", "erste"] and versions[0].id != versions[1].id
    folder = site_file.history_dir(site)
    assert "min_area_px = 300" in (folder / f"{versions[0].id}.toml").read_text("utf-8")


def test_points_must_be_finite_numbers(tmp_path):
    site = tmp_path / "standort.toml"
    site.write_text(SITE, "utf-8")
    with pytest.raises(ValueError, match="endliche"):
        apply_points(site, "roi", [[float("nan"), 0.0], [1.0, 0.0], [1.0, 1.0]])
