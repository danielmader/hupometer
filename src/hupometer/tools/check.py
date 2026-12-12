"""Systemprüfung: Konfiguration, Kamera, Mikrofon, Datenbank."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import numpy as np

from ..config import Config, VideoConfig

OK = "  [ OK ]"
WARN = "  [WARN]"
FAIL = "  [FEHL]"


class Checker:
    def __init__(self, cfg: Config, config_path: Path | None):
        self.cfg = cfg
        self.config_path = config_path
        self.failed = False

    def _fail(self, msg: str) -> None:
        self.failed = True
        print(f"{FAIL} {msg}")

    def run(self) -> int:
        print("Konfiguration")
        print(f"{OK} geladen: {self.config_path or 'nur Standardwerte (keine Standortdatei!)'}")
        print(f"{OK} Standort: {self.cfg.site.name}")
        self.check_python()
        self.check_database()
        if self.cfg.video.enabled:
            self.check_geometry()
            self.check_camera()
        else:
            print("Video\n  [ -- ] deaktiviert")
        if self.cfg.audio.enabled:
            self.check_audio()
        else:
            print("Audio\n  [ -- ] deaktiviert")
        print("\nErgebnis:", "FEHLER gefunden" if self.failed else "alles in Ordnung")
        return 1 if self.failed else 0

    def check_python(self) -> None:
        print("Umgebung")
        import platform

        print(f"{OK} Python {platform.python_version()} auf {platform.machine()}")
        print(f"{OK} numpy {np.__version__}")
        try:
            import cv2

            print(f"{OK} OpenCV {cv2.__version__}")
        except ImportError:
            self._fail("OpenCV fehlt – 'sudo apt install python3-opencv' (Pi) bzw. Extra 'opencv' (PC)")

    def check_database(self) -> None:
        print("Datenbank")
        path = Path(self.cfg.storage.database)
        directory = path.parent
        if not directory.exists():
            print(f"{WARN} Verzeichnis {directory} existiert nicht (wird beim Start angelegt, falls Rechte reichen)")
            probe = directory
            while not probe.exists():
                probe = probe.parent
            if not os.access(probe, os.W_OK):
                self._fail(f"keine Schreibrechte, um {directory} anzulegen")
        elif not os.access(directory, os.W_OK):
            self._fail(f"keine Schreibrechte in {directory}")
        else:
            print(f"{OK} {path} beschreibbar")

    def check_geometry(self) -> None:
        print("Geometrie")
        v = self.cfg.video
        print(f"{OK} Auswertebereich: {'ganzes Bild' if not v.roi.polygon else f'{len(v.roi.polygon)} Punkte'}")
        print(f"{OK} Zähllinie: {v.counting.line}")
        if not v.speed.enabled:
            print(f"{WARN} Geschwindigkeitsmessung deaktiviert (video.speed.enabled = false)")
            return
        try:
            from ..video.geometry import GroundPlane, in_view, to_pixels

            w, h = _process_size(v)
            view = in_view(v)
            gp = GroundPlane(
                to_pixels(view.speed.image_points, w, h), np.asarray(v.speed.world_points), v.speed.road_axis
            )
            # Plausibilität: Pixel pro Meter in Fahrtrichtung an der Zähllinie
            mid = to_pixels(view.counting.line, w, h).mean(axis=0)
            s0 = gp.to_world(mid[None])[0]
            p1 = gp.to_image((s0 + gp.axis)[None])[0]
            ppm = float(np.linalg.norm(p1 - mid))
            msg = f"Homographie gültig, an der Zähllinie ≈ {ppm:.1f} px pro Meter (bei {w} px Breite)"
            if ppm < 3:
                print(f"{WARN} {msg} – sehr grob, Tempo wird ungenau")
            else:
                print(f"{OK} {msg}")
        except Exception as exc:  # noqa: BLE001
            self._fail(f"Homographie: {exc}")

    def check_camera(self) -> None:
        print("Kamera")
        from ..video.source import VideoSourceError, create_source

        v = self.cfg.video
        if v.backend == "opencv" and v.source.startswith("/dev/") and not Path(v.source).exists():
            self._fail(f"{v.source} existiert nicht – 'v4l2-ctl --list-devices' zeigt verfügbare Geräte")
            return
        src = create_source(v)
        try:
            src.open()
            print(f"{OK} {src.describe()}")
            t0 = time.monotonic()
            n = 0
            shape = None
            while time.monotonic() - t0 < 3.0 and n < 60:
                f = src.read()
                if f is None:
                    break
                shape = f.image.shape
                n += 1
            dt = time.monotonic() - t0
            if n == 0:
                self._fail("keine Bilder empfangen")
            else:
                print(f"{OK} {n} Bilder in {dt:.1f} s ({n / dt:.1f} fps), Bildgröße {shape[1]}x{shape[0]}")
                if (shape[1], shape[0]) != (v.capture_width, v.capture_height):
                    print(
                        f"{WARN} Kamera liefert nicht die angeforderte Auflösung {v.capture_width}x{v.capture_height}"
                    )
        except VideoSourceError as exc:
            self._fail(str(exc))
        finally:
            src.close()

    def check_audio(self) -> None:
        print("Audio")
        if shutil.which("arecord") is None:
            self._fail("'arecord' fehlt – 'sudo apt install alsa-utils'")
            return
        try:
            out = subprocess.run(["arecord", "-l"], capture_output=True, text=True, timeout=5).stdout
            cards = [ln for ln in out.splitlines() if ln.startswith(("card", "Karte"))]
            for ln in cards:
                print(f"{OK} {ln.strip()}")
            if not cards:
                print(f"{WARN} 'arecord -l' findet keine Aufnahmegeräte")
        except Exception as exc:  # noqa: BLE001
            print(f"{WARN} 'arecord -l' fehlgeschlagen: {exc}")
        from ..audio.source import ArecordSource, AudioSourceError

        a = self.cfg.audio
        src = ArecordSource(a)
        try:
            src.open()
            blocks = []
            t_end = time.monotonic() + 1.5
            while time.monotonic() < t_end:
                blocks.append(src.read_block())
            x = np.concatenate(blocks)
            level = 20 * np.log10(np.sqrt(np.mean(x * x)) + 1e-12)
            peak = 20 * np.log10(np.abs(x).max() + 1e-12)
            msg = f"Gerät '{a.device}': Pegel {level:.1f} dBFS, Spitze {peak:.1f} dBFS"
            if peak > -1:
                print(f"{WARN} {msg} – Übersteuerung, Aufnahmepegel senken")
            elif level < -75:
                print(f"{WARN} {msg} – sehr leise, Mikrofon stumm?")
            else:
                print(f"{OK} {msg}")
        except AudioSourceError as exc:
            self._fail(str(exc))
        finally:
            src.close()


def _process_size(v: VideoConfig) -> tuple[int, int]:
    """Größe des Bildes, mit dem die Erkennung rechnet: ein Kamerabild durch
    dieselbe Vorverarbeitung (Drehen, Zuschnitt, Verkleinern)."""
    from ..video.detector import Preprocessor

    image = Preprocessor(v)(np.zeros((v.capture_height, v.capture_width, 3), np.uint8))
    return image.shape[1], image.shape[0]


def run_check(cfg: Config, config_path: Path | None) -> int:
    return Checker(cfg, config_path).run()
