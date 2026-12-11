import numpy as np

from verkehrszaehler.audio.horn import HornDetector
from verkehrszaehler.config import load_config
from verkehrszaehler.events import HornEvent, RejectedToneEvent

from .synth import horn_signal, traffic_noise

SR = 16000


def run(signal: np.ndarray):
    cfg = load_config().audio
    det = HornDetector(cfg.horn, SR, cfg.block_size)
    events = []
    n = cfg.block_size
    t0 = 1_000_000.0
    for i in range(0, len(signal) - n + 1, n):
        events += det.process(signal[i : i + n], t0 + i / SR)
    events += det.flush()
    return events, det


def scene(*parts):
    """parts: (Startzeit, Signal) über 30 s Verkehrsrauschen."""
    base = traffic_noise(SR, 30.0, level=0.02)
    for start, sig in parts:
        i = int(start * SR)
        base[i : i + len(sig)] += sig
    return base


def test_noise_only_gives_no_events():
    events, det = run(traffic_noise(SR, 30.0, level=0.02))
    assert events == []
    assert -45 < det.noise_floor < -25


def test_loud_broadband_burst_is_not_a_horn():
    burst = traffic_noise(SR, 2.0, level=0.3, seed=5)  # LKW fährt vorbei
    events, _ = run(scene((15.0, burst)))
    assert not [e for e in events if isinstance(e, HornEvent)]


def test_single_horn_detected():
    events, _ = run(scene((15.0, horn_signal(SR, 0.6, f0=420))))
    horns = [e for e in events if isinstance(e, HornEvent)]
    assert len(horns) == 1
    assert abs(horns[0].f0_hz - 420) < 15
    assert 0.4 < horns[0].duration_s < 0.9


def test_two_horns_and_double_honk():
    events, _ = run(
        scene(
            (10.0, horn_signal(SR, 0.4, f0=350)),
            (20.0, horn_signal(SR, 0.25, f0=500)),
            (20.35, horn_signal(SR, 0.25, f0=500)),  # Doppelhupe, kurze Pause → 1 Ereignis
        )
    )
    horns = [e for e in events if isinstance(e, HornEvent)]
    assert len(horns) == 2


def test_long_tone_rejected():
    events, _ = run(scene((10.0, horn_signal(SR, 9.0, f0=440, amp=0.2))))
    assert [e for e in events if isinstance(e, RejectedToneEvent)]
    assert not [e for e in events if isinstance(e, HornEvent)]


def test_bird_like_high_tone_ignored():
    t = np.arange(int(SR * 1.0)) / SR
    bird = (0.2 * np.sin(2 * np.pi * 3200 * t)).astype(np.float32)
    events, _ = run(scene((12.0, bird)))
    assert not [e for e in events if isinstance(e, HornEvent)]
