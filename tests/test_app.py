"""Ende-zu-Ende: Application mit Video- und WAV-Datei, danach Bericht über die CLI."""

import wave

import numpy as np
import pytest

from hupometer.app import Application
from hupometer.cli import main
from hupometer.config import load_config

from .synth import Car, horn_signal, make_video, traffic_noise
from .test_video import OVERRIDES


def write_wav(path, samples, sr=16000):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())


def test_offline_run_and_report(tmp_path, capsys):
    db = tmp_path / "stat.sqlite"
    video = make_video(tmp_path / "v.avi", [Car(40, 50, 4.5, +1, 0.5), Car(110, 30, 4.2, -1, 2.5)], 200)
    cfg = load_config(overrides=OVERRIDES)
    Application(cfg, video_file=str(video), database=str(db)).run()

    audio = traffic_noise(16000, 20.0)
    audio[160000 : 160000 + 8000] += horn_signal(16000, 0.5)
    write_wav(tmp_path / "a.wav", audio)
    Application(cfg, audio_file=str(tmp_path / "a.wav"), database=str(db)).run()

    csv_path = tmp_path / "bericht.csv"
    site = tmp_path / "standort.toml"
    site.write_text(f'[storage]\ndatabase = "{db}"\n', encoding="utf-8")
    assert main(["-c", str(site), "report", "--group", "total", "--csv", str(csv_path)]) == 0
    out = capsys.readouterr().out
    assert "gesamt" in out
    text = csv_path.read_text(encoding="utf-8")
    header, row = text.strip().splitlines()
    rec = dict(zip(header.split(";"), row.split(";")))
    assert rec["fahrzeuge_gesamt"] == "2"
    assert rec["hupen"] == "1"


def test_a_busy_port_gets_a_short_message(tmp_path, capsys):
    """2026-12-12: 'preview' brach mit einem langen Traceback ab, weil
    'calibrate' den Port noch hielt."""
    import socket

    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = str(busy.getsockname()[1])
        for command in (["preview", "--no-reload"], ["calibrate", "--out", str(tmp_path)]):
            assert main([*command, "--host", "127.0.0.1", "--port", port]) == 1
            err = capsys.readouterr().err
            assert f"Port {port} ist belegt" in err and "--port" in err


def test_without_command_shows_help_with_examples(capsys):
    assert main([]) == 0
    out = capsys.readouterr().out
    assert out.startswith("usage: hupometer")
    assert "Beispiele:" in out
    assert "hupometer preview" in out
    assert "hupometer report --day gestern" in out


def test_help_option_shows_the_same_examples(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["-h"])
    assert exc.value.code == 0
    assert "Beispiele:" in capsys.readouterr().out
