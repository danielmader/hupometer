"""Nachträgliche Eingabe: Abspieler der Kalibrierung nach der Aufnahme."""

import json
import threading
import time
import urllib.error
import urllib.request

from hupometer.calibrate.labels import Label

from .test_calibrate import _night_session


def _captured(tmp_path, n_frames=120):
    session, source = _night_session(tmp_path, n_frames=n_frames)
    session.capture(session.pipeline(source))
    assert session._t0 is not None and len(session.buffer) > 50
    return session


def _wait_for(condition, timeout=5.0):
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end, "Zeit abgelaufen"
        time.sleep(0.01)


def test_review_takes_keys_at_video_time_and_deletes_the_nearest(tmp_path):
    session = _captured(tmp_path)
    t0 = session._t0
    session.state = "review"

    assert session.add_key("4", at=3.0) == Label(t0 + 3.0, 0, "auto")
    assert session.add_key("j", at=5.0) == Label(t0 + 5.0, 1, "auto")
    assert session.add_key("1") is None  # im Abspieler zählt die Videozeit
    assert session.add_key("1", at=-1.0) is None
    assert session.add_key("1", at=session.duration + 1.0) is None

    assert session.remove_label(at=4.6) == Label(t0 + 5.0, 1, "auto")
    assert session.remove_label(at=9.0) is None  # nichts in der Nähe
    assert session.labels == [Label(t0 + 3.0, 0, "auto")]


def test_review_serves_the_stored_frame_at_a_video_time(tmp_path):
    session = _captured(tmp_path)
    assert session.frame_at(1.0) is None  # nur im Abspieler
    session.state = "review"
    first, later = session.frame_at(0.0), session.frame_at(2.0)
    assert first is not None and later is not None
    assert first[:2] == b"\xff\xd8" and first != later
    assert session.frame_at(-5.0) == first
    assert session.frame_at(10**6) == session.frame_at(session.duration)

    session.analyse()
    assert session.frame_at(0.0) is None


def test_images_are_deleted_when_nobody_analyses_within_the_hold_time(tmp_path):
    session = _captured(tmp_path)
    session.replay = True
    session.labels = [Label(c.t + 0.8, c.direction, "auto") for c in session.live]

    session.review(hold_s=0.05)

    assert len(session.buffer) == 0 and session.buffer.closed
    result = session.analyse()
    assert "ohne Auswertung gelöscht" in result.text
    assert "Erneute Auswertung" not in result.text  # ohne Bilder keine erneute Auswertung
    assert any(p.name.endswith("-daten.json.gz") for p in result.files)


def test_review_needs_frames(tmp_path):
    session, _ = _night_session(tmp_path)
    assert not session.review(hold_s=60)  # kehrt sofort zurück: keine Bilder
    assert session.state != "review"


def test_web_plays_back_takes_keys_and_starts_the_analysis(tmp_path):
    from hupometer.calibrate.web import CalibrationWeb

    session = _captured(tmp_path)
    web = CalibrationWeb(session, "127.0.0.1", 0)
    web.start()
    base = f"http://127.0.0.1:{web.port}"

    def post(path, body=b""):
        req = urllib.request.Request(base + path, data=body, method="POST", headers={"X-Hupometer": "1"})
        with urllib.request.urlopen(req) as r:
            return json.load(r)

    def status():
        with urllib.request.urlopen(base + "/status") as r:
            return json.load(r)

    reviewer = threading.Thread(target=session.review, kwargs={"hold_s": 60})
    try:
        try:
            urllib.request.urlopen(base + "/frame?t=1")
            raise AssertionError("Bild vor dem Abspieler ausgeliefert")
        except urllib.error.HTTPError as e:
            assert e.code == 404
        reviewer.start()
        _wait_for(lambda: session.state == "review")

        with urllib.request.urlopen(base + "/frame?t=1.5") as r:
            assert r.headers["Content-Type"] == "image/jpeg"
            assert r.read() == session.frame_at(1.5)
        assert post("/key", b"key=9&t=2.5")["ok"]
        assert post("/key", "key=ö&t=4.0".encode())["ok"]
        assert post("/delete", b"t=4.2")["ok"]
        s = status()
        assert s["state"] == "review"
        assert s["marks"] == [[2.5, 1, "rad"]]
        assert s["duration"] > 5 and s["delete_at"]

        assert post("/analyse")["ok"]
        reviewer.join(timeout=5)
        assert not reviewer.is_alive()
    finally:
        web.stop()
        session.start_analysis()
        if reviewer.is_alive():
            reviewer.join(timeout=5)


def test_undo_works_only_while_recording(tmp_path):
    session = _captured(tmp_path)
    session.state = "review"
    session.add_key("1", at=3.0)
    assert session.undo() is None  # im Abspieler löscht die Rücktaste gezielt
    session.state = "analyse"
    assert session.undo() is None
    assert len(session.labels) == 1


def test_a_key_at_the_very_end_of_the_video_is_taken(tmp_path):
    session = _captured(tmp_path)
    session.state = "review"
    end = round(session.duration, 2) + 0.004  # so rundet die Seite die Länge
    label = session.add_key("1", at=end)
    assert label is not None and label.t == session._t0 + session.duration


def test_web_player_requests_outside_the_player_or_without_time_are_refused(tmp_path):
    from hupometer.calibrate.web import CalibrationWeb

    session = _captured(tmp_path)
    session.state = "capture"
    session._t_now = session._t0 + 1.0
    web = CalibrationWeb(session, "127.0.0.1", 0)
    web.start()
    base = f"http://127.0.0.1:{web.port}"

    def post(path, body=b""):
        req = urllib.request.Request(base + path, data=body, method="POST", headers={"X-Hupometer": "1"})
        with urllib.request.urlopen(req) as r:
            return json.load(r)

    def status_of(path):
        try:
            with urllib.request.urlopen(base + path) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    try:
        assert not post("/key", b"key=1&t=2.0")["ok"]  # Videozeit gilt nur im Abspieler
        assert not post("/analyse")["ok"]
        assert not session.analyse_now.is_set()
        session.state = "review"
        assert status_of("/frame") == 404
        assert status_of("/frame?t=nan") == 404
        assert status_of("/frame?t=1") == 200
    finally:
        web.stop()


def test_pages_refuse_foreign_host_names(tmp_path):
    """Schutz gegen DNS-Rebinding: Eine fremde Seite, deren Name auf den Pi
    zeigt, bekommt weder Bilder noch Seite."""
    import http.client

    from hupometer.calibrate.web import CalibrationWeb
    from hupometer.tools.preview_server import FrameStore, make_handler

    session, _ = _night_session(tmp_path)
    web = CalibrationWeb(session, "127.0.0.1", 0)
    web.start()
    from http.server import ThreadingHTTPServer

    preview = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(FrameStore(), lambda: {}))
    threading.Thread(target=preview.serve_forever, daemon=True).start()
    try:
        for port in (web.port, preview.server_address[1]):

            def get(host, port=port):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.putrequest("GET", "/", skip_host=True)
                conn.putheader("Host", host)
                conn.endheaders()
                status = conn.getresponse().status
                conn.close()
                return status

            assert get("boese.example:8080") == 403
            assert get(f"127.0.0.1:{port}") == 200
            assert get("localhost") == 200
            assert get("[::1]:8080") == 200
    finally:
        web.stop()
        preview.shutdown()


def test_host_check_accepts_the_names_of_this_computer_and_refuses_others(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from hupometer.tools import preview_server

    # wie auf einem Pi mit "127.0.1.1 raspberrypi" in /etc/hosts: getfqdn kennt nur den kurzen Namen
    monkeypatch.setattr(preview_server.socket, "gethostname", lambda: "raspberrypi")
    monkeypatch.setattr(preview_server.socket, "getfqdn", lambda: "raspberrypi")
    resolv = tmp_path / "resolv.conf"
    resolv.write_text("nameserver 192.168.178.1\nsearch fritz.box\n", "utf-8")
    monkeypatch.setattr(preview_server, "RESOLV_CONF", resolv)
    monkeypatch.setattr(preview_server, "_refuse", lambda *_args: None)

    def allowed(host):
        return preview_server.host_allowed(SimpleNamespace(headers={"Host": host}))

    preview_server.own_names.cache_clear()
    try:
        for host in ("raspberrypi.local.", "raspberrypi.fritz.box:8080", "localhost.", "RASPBERRYPI:8080", "[::1]"):
            assert allowed(host), host
        for host in ("raspberrypi.boese.example", "fritz.box", "boese.example."):
            assert not allowed(host), host
    finally:
        preview_server.own_names.cache_clear()  # keine Testnamen für spätere Tests


def test_posts_to_a_foreign_host_name_are_refused(tmp_path):
    import http.client

    from hupometer.calibrate.web import CalibrationWeb

    session, _ = _night_session(tmp_path)
    session.state, session._t_now = "capture", 12.5
    web = CalibrationWeb(session, "127.0.0.1", 0)
    web.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", web.port, timeout=5)
        conn.request("POST", "/key", body=b"key=1", headers={"Host": "boese.example", "X-Hupometer": "1"})
        assert conn.getresponse().status == 403
        conn.close()
    finally:
        web.stop()
    assert session.labels == []


def test_overlay_labels_stay_inside_the_image():
    import numpy as np

    from hupometer.video.overlay import _Canvas

    for size in ((240, 320), (10, 20)):
        canvas = _Canvas(np.full((*size, 3), 200, np.uint8))
        for org in ((-50, -50), (10_000, 10_000), (5, 30)):
            canvas.text("nach links", org)
        assert canvas.img.shape[:2] == (size[0] * canvas.s, size[1] * canvas.s)
    canvas = _Canvas(np.full((240, 320, 3), 200, np.uint8))
    canvas.text("nach links", (10_000, 10_000))
    assert canvas.img[-3, -3].max() < 200  # Feld am rechten unteren Rand abgedunkelt


def test_search_domains_of_the_home_network_name_the_pi_too():
    from hupometer.tools.preview_server import search_domains

    text = "# von der Fritzbox\nnameserver 192.168.178.1\nsearch fritz.box lan\ndomain heim.example\n"
    assert search_domains(text) == ["fritz.box", "lan", "heim.example"]
    assert search_domains("nameserver 1.1.1.1\n") == []
