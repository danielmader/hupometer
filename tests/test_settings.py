"""Einstellungen der Standortdatei im Browser: Felder, Werte, Aktionen."""

import pytest

from hupometer.config import ConfigError, load_config
from hupometer.tools import settings

SITE = """# Mein Standort
[site]
name = "Test"

[video.detector]
min_area_px = 300  # aus der Kalibrierung
"""


def site_file(tmp_path):
    path = tmp_path / "standort.toml"
    path.write_text(SITE, "utf-8")
    return path


def field(path, dotted):
    return next(f for f in settings.state(path)["fields"] if f["path"] == dotted)


def test_every_default_value_is_a_field_with_its_comment_as_help():
    fields = {f.path: f for f in settings.FIELDS}
    default = load_config().to_dict()
    assert len(fields) > 80
    assert fields["video.detector.min_area_px"].group == "Erkennung"
    assert "Objektfläche" in fields["video.detector.min_area_px"].help
    # ohne eigenen Kommentar gilt der Kommentar der Zeile darüber
    assert fields["video.capture_height"].help == fields["video.capture_width"].help
    assert fields["video.detector.method"].choices == ["motion", "model", "hybrid"]
    for dotted in fields:
        node = default
        for part in dotted.split("."):
            node = node[part]


def test_state_shows_the_effective_value_and_what_the_site_file_sets(tmp_path):
    path = site_file(tmp_path)
    area = field(path, "video.detector.min_area_px")
    assert area["value"] == "300.0" and area["default"] == "150.0" and area["in_file"]
    assert area["kind"] == "float"
    fps = field(path, "video.capture_fps")
    assert fps["value"] == fps["default"] and not fps["in_file"]
    assert field(path, "site.name")["value"] == "Test"  # Text ohne Anführungszeichen


def test_set_and_default_write_the_site_file(tmp_path):
    path = site_file(tmp_path)
    settings.act(path, {"action": "set", "path": "site.name", "text": 'Fenster "Süd"'})
    settings.act(path, {"action": "set", "path": "video.detector.method", "text": "model"})
    settings.act(path, {"action": "set", "path": "video.counting.direction_names", "text": '["hin", "her"]'})
    settings.act(path, {"action": "set", "path": "video.detector.detect_shadows", "text": "false"})
    message = settings.act(path, {"action": "default", "path": "video.detector.min_area_px"})
    assert "Standard" in message
    cfg = load_config(path)
    assert cfg.site.name == 'Fenster "Süd"' and cfg.video.detector.method == "model"
    assert cfg.video.counting.direction_names == ["hin", "her"]
    assert cfg.video.detector.detect_shadows is False
    assert cfg.video.detector.min_area_px == 150


def test_wrong_input_changes_nothing(tmp_path):
    path = site_file(tmp_path)
    with pytest.raises(ValueError, match="kein gültiger Wert"):
        settings.act(path, {"action": "set", "path": "video.roi.polygon", "text": "[[0.1, 0.2"})
    with pytest.raises(ConfigError):
        settings.act(path, {"action": "set", "path": "video.detector.min_area_px", "text": '"viel"'})
    with pytest.raises(ValueError, match="Unbekannte Einstellung"):
        settings.act(path, {"action": "set", "path": "video.nichts", "text": "1"})
    with pytest.raises(ValueError, match="Unbekannte Aktion"):
        settings.act(path, {"action": "löschen"})
    assert path.read_text("utf-8") == SITE


def test_history_restore_and_reset_are_actions(tmp_path):
    path = site_file(tmp_path)
    settings.act(path, {"action": "set", "path": "video.rotate", "text": "180"})
    versions = settings.state(path)["history"]
    assert versions[0]["note"] == "Kamera: rotate"
    settings.act(path, {"action": "restore", "id": versions[0]["id"]})
    assert path.read_text("utf-8") == SITE
    settings.act(path, {"action": "reset"})
    assert load_config(path).video.detector.min_area_px == 150


def test_without_a_site_file_the_state_says_so():
    state = settings.state(None)
    assert state["file"] is None and state["fields"] and state["history"] == []
    with pytest.raises(ValueError, match="Standortdatei"):
        settings.act(None, {"action": "reset"})


# ------------------------------------------------------------------ über HTTP


def request(port, method, url, body=None, own=True):
    import http.client
    import json

    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Content-Type": "application/json", **({"X-Hupometer": "1"} if own else {})}
    conn.request(method, url, None if body is None else json.dumps(body).encode(), headers)
    r = conn.getresponse()
    data = json.loads(r.read() or b"null") if r.getheader("Content-Type") == "application/json" else None
    conn.close()
    return r.status, data


def test_preview_page_reads_and_writes_the_settings(tmp_path):
    import threading

    from hupometer.tools.preview_server import FrameStore, QuietHTTPServer, make_handler, page

    path = site_file(tmp_path)
    assert 'id="st"' in page({}, None)
    server = QuietHTTPServer(("127.0.0.1", 0), make_handler(FrameStore(), dict, site=path))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    try:
        status, state = request(port, "GET", "/settings")
        assert status == 200 and state["file"] == str(path)
        change = {"action": "set", "path": "video.rotate", "text": "180"}
        assert request(port, "POST", "/settings", change, own=False)[0] == 403
        status, answer = request(port, "POST", "/settings", change)
        assert status == 200 and answer["ok"], answer
        status, answer = request(port, "POST", "/settings", {"action": "set", "path": "video.rotate", "text": "45"})
        assert status == 400 and not answer["ok"] and "rotate" in answer["message"]
    finally:
        server.shutdown()
    assert load_config(path).video.rotate == 180


def test_calibration_report_applies_chosen_changes_and_class_limits(tmp_path):
    """Bericht von ``calibrate --data`` im Browser: angehakte Änderungen und
    die Klassengrenzen landen in der Standortdatei."""
    import threading

    from hupometer.calibrate.session import Result
    from hupometer.calibrate.web import CalibrationWeb

    path = site_file(tmp_path)
    result = Result(
        "Bericht",
        "",
        changes={
            "video.detector.min_area_px": (150.0, 300.0),
            "video.tracker.max_missed_frames": (6, 4),
        },
        classes={"mode": "area_px", "unit": "px", "digits": 0, "points": [["auto", 900.0]], "limits": None},
        stamp="2026-12-12 15:25",
    )
    web = CalibrationWeb(None, "127.0.0.1", 0, site=path, config=load_config(path), result=result)
    assert 'id="st"' in web.page()
    threading.Thread(target=web.server.serve_forever, daemon=True).start()
    port = web.port
    try:
        status, s = request(port, "GET", "/status")
        assert status == 200 and s["state"] == "done" and s["site"] == str(path)
        assert {c["path"]: c["new"] for c in s["result"]["changes"]}["video.detector.min_area_px"] == "300.0"
        assert s["result"]["classes"]["unit"] == "px"
        assert request(port, "GET", "/settings")[1]["file"] == str(path)

        status, answer = request(port, "POST", "/proposal", {"paths": ["video.tracker.max_missed_frames"]})
        assert status == 200 and answer["ok"], answer
        status, answer = request(port, "POST", "/proposal", {"classes": [250, 3600]})
        assert status == 200 and answer["ok"], answer
        status, answer = request(port, "POST", "/proposal", {"classes": [3600, 250]})
        assert status == 400 and not answer["ok"]
        status, answer = request(port, "POST", "/proposal", {"paths": ["video.roi.polygon"]})
        assert status == 400 and "nicht im Vorschlag" in answer["message"]
    finally:
        web.stop()
    cfg = load_config(path)
    assert cfg.video.tracker.max_missed_frames == 4
    assert cfg.video.detector.min_area_px == 300  # nicht angehakt: bleibt
    assert [(c.name, c.max) for c in cfg.video.classify.classes] == [("zweirad", 250), ("pkw", 3600), ("lkw_bus", None)]
    assert [v["note"] for v in settings.state(path)["history"]] == [
        "Kalibrierung 2026-12-12 15:25: Klassengrenzen",
        "Kalibrierung 2026-12-12 15:25: max_missed_frames",
    ]


def test_deeply_nested_input_gets_an_answer(tmp_path):
    path = site_file(tmp_path)
    for body in (
        b"[" * 50000 + b"]" * 50000,
        ('{"action": "set", "path": "video.roi.polygon", "text": "' + "[" * 5000 + '"}').encode(),
    ):
        ok, message = settings.http_post(path, body)
        assert not ok and message


def test_every_field_has_its_own_help_where_the_comment_says_so():
    fields = {f.path: f for f in settings.FIELDS}
    assert fields["video.enabled"].help and fields["audio.enabled"].help
    assert fields["audio.sample_rate"].help != fields["audio.device"].help


def test_class_limits_that_round_to_the_same_value_are_refused(tmp_path):
    from hupometer.calibrate.session import Result
    from hupometer.calibrate.web import CalibrationWeb

    path = site_file(tmp_path)
    editor = {"mode": "area_px", "unit": "px", "digits": 0, "points": [["auto", 900.0]], "limits": None}
    web = CalibrationWeb(
        None, "127.0.0.1", 0, site=path, config=load_config(path), result=Result("", "", classes=editor)
    )
    try:
        for limits in ([100.2, 100.4], [0.3, 500]):
            with pytest.raises(ValueError, match="Klassengrenzen"):
                web.apply_proposal({"classes": limits})
    finally:
        web.server.server_close()
    assert path.read_text("utf-8") == SITE


@pytest.mark.parametrize(
    ("dotted", "text"),
    [
        ("video.speed.min_track_length_m", "nan"),
        ("video.speed.min_track_length_m", "inf"),
        ("video.speed.min_track_length_m", "-inf"),
        ("video.roi.polygon", "[[nan, 0.0], [1.0, 0.0], [1.0, 1.0]]"),
    ],
)
def test_a_number_must_be_finite(tmp_path, dotted, text):
    path = site_file(tmp_path)
    with pytest.raises(ValueError, match="endliche Zahl"):
        settings.act(path, {"action": "set", "path": dotted, "text": text})


def test_preview_answers_deeply_nested_points(tmp_path):
    import http.client
    import threading
    from http.server import ThreadingHTTPServer

    from hupometer.tools.preview_server import FrameStore, make_handler

    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(FrameStore(), dict, apply=lambda k, p: "ok"))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
        # passt unter MAX_BODY; Python 3.11 stößt dabei an die Rekursionsgrenze
        conn.request("POST", "/apply", b"[" * 2040 + b"]" * 2040, {"X-Hupometer": "1"})
        assert conn.getresponse().status == 400
        conn.close()
    finally:
        server.shutdown()
