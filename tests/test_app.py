"""Ende-zu-Ende: Application mit Video- und WAV-Datei, danach Bericht über die CLI."""

import wave

import numpy as np

from verkehrszaehler.app import Application
from verkehrszaehler.cli import main
from verkehrszaehler.config import load_config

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
