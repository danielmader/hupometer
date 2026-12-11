"""Audioquellen.

``ArecordSource`` nutzt das ALSA-Werkzeug ``arecord`` als Unterprozess:
robust, ohne zusätzliche Python-Abhängigkeiten und auf jedem Raspberry Pi OS
vorhanden (Paket alsa-utils). Die Samples werden nur blockweise im
Arbeitsspeicher analysiert und sofort verworfen.

``WavFileSource`` dient der Offline-Abstimmung mit Testaufnahmen.
"""

from __future__ import annotations

import abc
import logging
import shutil
import subprocess
import time
import wave
from typing import Optional

import numpy as np

from ..config import AudioConfig

log = logging.getLogger(__name__)


class AudioSourceError(RuntimeError):
    pass


class AudioSource(abc.ABC):
    is_file: bool = False

    def __init__(self, sample_rate: int, block_size: int):
        self.sample_rate = sample_rate
        self.block_size = block_size

    @abc.abstractmethod
    def open(self) -> None: ...

    @abc.abstractmethod
    def read_block(self) -> Optional[np.ndarray]:
        """Nächster Block als float32 im Bereich −1…1, None bei Dateiende."""

    @abc.abstractmethod
    def close(self) -> None: ...

    def __enter__(self) -> AudioSource:
        self.open()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class ArecordSource(AudioSource):
    def __init__(self, cfg: AudioConfig):
        super().__init__(cfg.sample_rate, cfg.block_size)
        self.device = cfg.device
        self.proc: Optional[subprocess.Popen[bytes]] = None
        self._buf = bytearray(self.block_size * 2)

    def command(self) -> list[str]:
        return [
            "arecord",
            "-q",
            "-D",
            self.device,
            "-f",
            "S16_LE",
            "-c",
            "1",
            "-r",
            str(self.sample_rate),
            "-t",
            "raw",
        ]

    def open(self) -> None:
        if shutil.which("arecord") is None:
            raise AudioSourceError("'arecord' nicht gefunden – 'sudo apt install alsa-utils'")
        self.proc = subprocess.Popen(self.command(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        time.sleep(0.2)
        if self.proc.poll() is not None:
            err = self.proc.stderr.read().decode(errors="replace").strip() if self.proc.stderr else ""
            self.proc = None
            raise AudioSourceError(f"arecord konnte Gerät '{self.device}' nicht öffnen: {err}")
        log.info("Audioquelle geöffnet: ALSA '%s', %d Hz", self.device, self.sample_rate)

    def read_block(self) -> Optional[np.ndarray]:
        if self.proc is None or self.proc.stdout is None:
            raise AudioSourceError("Audioquelle nicht geöffnet")
        view = memoryview(self._buf)
        got = 0
        while got < len(self._buf):
            n = self.proc.stdout.readinto(view[got:])
            if not n:
                err = self.proc.stderr.read().decode(errors="replace").strip() if self.proc.stderr else ""
                raise AudioSourceError(f"arecord beendet: {err or 'keine Daten'}")
            got += n
        return np.frombuffer(self._buf, dtype="<i2").astype(np.float32) / 32768.0

    def close(self) -> None:
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            self.proc = None


class WavFileSource(AudioSource):
    """16-Bit-PCM-WAV (mono oder stereo); Abtastrate muss zur Konfiguration passen."""

    is_file = True

    def __init__(self, path: str, cfg: AudioConfig):
        super().__init__(cfg.sample_rate, cfg.block_size)
        self.path = path
        self.wav: Optional[wave.Wave_read] = None

    def open(self) -> None:
        wav = wave.open(self.path, "rb")
        if wav.getsampwidth() != 2:
            raise AudioSourceError("Nur 16-Bit-WAV-Dateien werden unterstützt")
        if wav.getframerate() != self.sample_rate:
            raise AudioSourceError(f"WAV hat {wav.getframerate()} Hz, Konfiguration erwartet {self.sample_rate} Hz")
        self.wav = wav

    def read_block(self) -> Optional[np.ndarray]:
        assert self.wav is not None
        raw = self.wav.readframes(self.block_size)
        ch = self.wav.getnchannels()
        data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        if ch > 1:
            data = data.reshape(-1, ch).mean(axis=1)
        if len(data) < self.block_size:
            return None
        return data

    def close(self) -> None:
        if self.wav is not None:
            self.wav.close()
            self.wav = None


class ArraySource(AudioSource):
    """Liefert Blöcke aus einem numpy-Array (Tests)."""

    is_file = True

    def __init__(self, samples: np.ndarray, sample_rate: int, block_size: int):
        super().__init__(sample_rate, block_size)
        self.samples = samples.astype(np.float32)
        self.pos = 0

    def open(self) -> None:
        self.pos = 0

    def read_block(self) -> Optional[np.ndarray]:
        end = self.pos + self.block_size
        if end > len(self.samples):
            return None
        block = self.samples[self.pos : end]
        self.pos = end
        return block

    def close(self) -> None:
        pass


def create_source(cfg: AudioConfig, wav_path: Optional[str] = None) -> AudioSource:
    if wav_path:
        return WavFileSource(wav_path, cfg)
    return ArecordSource(cfg)
