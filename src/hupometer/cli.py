"""Kommandozeile: ``hupometer <befehl> [optionen]``."""

from __future__ import annotations

import argparse
import errno
import http.client
import json
import logging
import os
import sys
import threading
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

from . import __version__
from .config import Config, ConfigError, ModelError, load_config, load_default_dict

ENV_CONFIG = "HUPOMETER_CONFIG"
DEFAULT_CONFIG = Path("/etc/hupometer/standort.toml")

log = logging.getLogger("hupometer")


def find_config(arg: Optional[str]) -> Optional[Path]:
    """Reihenfolge: --config, Umgebungsvariable, /etc/hupometer/standort.toml."""
    if arg:
        return Path(arg)
    if os.environ.get(ENV_CONFIG):
        return Path(os.environ[ENV_CONFIG])
    if DEFAULT_CONFIG.is_file():
        return DEFAULT_CONFIG
    return None


def setup_logging(level: str) -> None:
    # Unter systemd (INVOCATION_ID gesetzt) ergänzt journald Zeitstempel selbst.
    fmt = (
        "%(levelname)-7s %(name)s: %(message)s"
        if os.environ.get("INVOCATION_ID")
        else ("%(asctime)s %(levelname)-7s %(message)s")
    )
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO), format=fmt, datefmt="%H:%M:%S")


EXAMPLES = """\
Beispiele:
  hupometer check                    Standortdatei und Geräte prüfen
  hupometer preview                  Kamera ausrichten, Zähllinie setzen
                                     (im Browser, Port 8080)
  hupometer mic-test                 Mikrofon und Hupenerkennung prüfen
  hupometer calibrate --minutes 15   Fahrzeuge eingeben, Einstellungen
                                     vorschlagen lassen
  hupometer run                      Dauerbetrieb (sonst als systemd-Dienst)
  hupometer report --day gestern     Zählung von gestern, je Stunde
  hupometer report -g day --csv tage.csv
                                     Tageswerte als CSV für Tabellen
  hupometer -c standort.toml check   eine andere Standortdatei verwenden

Hilfe zu einem Befehl: hupometer BEFEHL -h
"""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="hupometer",
        description="Verkehrs- und Hupzähler – speichert ausschließlich Statistiken.",
        epilog=EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument("-c", "--config", help=f"Standortdatei (Standard: ${ENV_CONFIG} oder {DEFAULT_CONFIG})")
    p.add_argument("-v", "--verbose", action="store_true", help="ausführliche Ausgaben (DEBUG)")
    sub = p.add_subparsers(dest="command", metavar="BEFEHL")

    r = sub.add_parser("run", help="Dauerbetrieb: zählen und Statistik speichern")
    r.add_argument("--video-file", help="Videodatei statt Kamera auswerten (Test/Abstimmung)")
    r.add_argument("--audio-file", help="16-Bit-WAV statt Mikrofon auswerten (Test/Abstimmung)")
    r.add_argument("--db", help="abweichende Datenbankdatei")

    pv = sub.add_parser("preview", help="Kamera-Justage im Browser (MJPEG-Vorschau)")
    pv.add_argument("--host", default="0.0.0.0", help="Adresse (Standard: alle Schnittstellen)")
    pv.add_argument("--port", type=int, default=8080)
    pv.add_argument("--video-file", help="Videodatei statt Kamera")
    pv.add_argument("--no-reload", action="store_true", help="Standortdatei nicht überwachen")

    m = sub.add_parser("mic-test", help="Mikrofon prüfen und Hupenerkennung abstimmen")
    m.add_argument("--seconds", type=float, help="nach N Sekunden beenden")
    m.add_argument("--wav", help="16-Bit-WAV statt Mikrofon")
    m.add_argument("--device", help="ALSA-Gerät überschreiben, z. B. plughw:1,0")

    ca = sub.add_parser("calibrate", help="Kalibrierung: Fahrzeuge eingeben, Einstellungen vorschlagen")
    ca.add_argument("--minutes", type=float, default=15.0, help="Dauer der Eingabe (Standard: 15, höchstens 30)")
    ca.add_argument("--host", default="0.0.0.0", help="Adresse (Standard: alle Schnittstellen)")
    ca.add_argument("--port", type=int, default=8080)
    ca.add_argument("--video-file", help="Videodatei statt Kamera (läuft in Echtzeit)")
    ca.add_argument("--out", default=".", help="Ordner für Bericht, Vorschlag und Rohdaten (Standard: hier)")
    ca.add_argument(
        "--data",
        action="append",
        help="gespeicherte Rohdaten (…-daten.json.gz) erneut auswerten, ohne Kamera; mehrfach angeben, "
        "um Sitzungen gemeinsam auszuwerten (z. B. Tag und Nacht)",
    )
    ca.add_argument(
        "--quick", action="store_true", help="Bilder nicht mit anderem Hintergrundmodell erneut auswerten (schneller)"
    )
    ca.add_argument(
        "--no-web", action="store_true", help="mit --data: nur Bericht im Terminal, ohne Seite zum Übernehmen"
    )

    sub.add_parser("check", help="Konfiguration, Kamera, Mikrofon und Datenbank prüfen")

    md = sub.add_parser(
        "model-download", help="Erkennungsmodell YOLOX-nano laden und an der Prüfsumme prüfen (Pi 4/5 oder PC)"
    )
    md.add_argument(
        "--to", help="Zieldatei (Standard: video.model.path); ein anderer Pfad wird in die Standortdatei eingetragen"
    )

    rp = sub.add_parser("report", help="Statistik auswerten (Terminal/CSV)")
    rp.add_argument(
        "--group",
        "-g",
        default="hour",
        choices=["interval", "hour", "day", "hourofday", "weekday", "total"],
        help="Zusammenfassung (Standard: hour)",
    )
    rp.add_argument("--day", help="einzelner Tag: YYYY-MM-DD, 'heute' oder 'gestern'")
    rp.add_argument("--from", dest="start", help="Beginn (inkl.), YYYY-MM-DD[THH:MM]")
    rp.add_argument("--to", dest="end", help="Ende (exkl.), YYYY-MM-DD[THH:MM]")
    rp.add_argument("--direction", help="nur diese Richtung")
    rp.add_argument("--csv", help="zusätzlich als CSV speichern (Semikolon, Dezimalkomma); '-' = stdout")
    rp.add_argument("--db", help="abweichende Datenbankdatei")

    sc = sub.add_parser("show-config", help="wirksame Konfiguration anzeigen (JSON)")
    sc.add_argument("--defaults", action="store_true", help="nur die Standardwerte")
    return p


def cmd_run(args: argparse.Namespace, cfg: Config) -> int:
    from .app import Application

    app = Application(cfg, video_file=args.video_file, audio_file=args.audio_file, database=args.db)
    app.run()
    return 0


def cmd_preview(args: argparse.Namespace, path: Optional[Path]) -> int:
    from .tools.preview_server import Preview

    def load() -> Config:
        return load_config(path)

    Preview(load, path, args.host, args.port, video_file=args.video_file, reload=not args.no_reload).run()
    return 0


def cmd_calibrate(args: argparse.Namespace, cfg: Config, path: Optional[Path]) -> int:
    from dataclasses import replace
    from datetime import datetime

    from .calibrate.session import CalibrationSession, analyse, check_joint, differences, load_data
    from .calibrate.tune import Recording

    out = Path(args.out)
    if args.data:
        paths = [Path(p) for p in args.data]
        if len({p.resolve() for p in paths}) < len(paths):
            print("Fehler: --data: eine Datei ist doppelt angegeben", file=sys.stderr)
            return 2
        loaded = []
        for p in paths:
            try:
                loaded.append((p, *load_data(p)))
            except (OSError, EOFError, ValueError, KeyError, TypeError) as exc:
                print(f"Fehler: --data {p}: nicht lesbar ({exc!r})", file=sys.stderr)
                return 2
        try:
            configs = [load_config(overrides=saved) for _, saved, _, _ in loaded]
            check_joint(configs, [data for *_, data in loaded])
        except (ValueError, ConfigError) as exc:
            print(f"Fehler: --data: {exc}", file=sys.stderr)
            return 2
        recordings = [Recording(data, labels, path.name) for path, _, labels, data in loaded]
        notes = []
        if len(loaded) > 1:
            # Ausgangspunkt ist die zuletzt angegebene, am besten die neueste Sitzung
            notes.append(f"Ausgangspunkt: Einstellungen von {paths[-1].name}.")
            diff = differences(configs, [p.name for p in paths], [r.data for r in recordings])
            if diff:
                notes += ["Die Sitzungen wurden mit verschiedenen Einstellungen aufgenommen:", *diff]
        result = analyse(configs[-1], [recordings], out, datetime.now(), notes, save=False)
    else:
        from .calibrate.web import CalibrationWeb
        from .video.source import OpenCVSource

        try:
            session = CalibrationSession(cfg, args.minutes, out, replay=not args.quick)
        except ValueError as exc:
            print(f"Fehler: --minutes: {exc}", file=sys.stderr)
            return 2
        source = OpenCVSource(replace(cfg.video, source=args.video_file, backend="opencv")) if args.video_file else None
        pipe = session.pipeline(source, pace_files=bool(args.video_file))
        web = CalibrationWeb(session, args.host, args.port, site=path)
        web.start()
        log.info(
            "Kalibrierung: http://%s:%d/ öffnen. Vorzeitig beenden mit 'Aufnahme beenden'; "
            "Strg+C wertet sofort aus, ohne Abspieler.",
            _shown_host(args.host),
            web.port,
        )
        try:
            session.capture(pipe)
            session.review()
        except KeyboardInterrupt:
            pass  # capture() hat die Pipeline schon angehalten; ausgewertet wird trotzdem
        log.info("Werte aus …")
        result = session.analyse()
    print(result.text)
    print("\nGespeichert:", *result.files, sep="\n  ")
    if args.data:
        if args.no_web:
            return 0
        from .calibrate.web import CalibrationWeb

        try:
            web = CalibrationWeb(None, args.host, args.port, site=path, config=configs[-1], result=result)
        except OSError as exc:
            log.error(
                "Seite nicht gestartet (%s:%d: %s). Das Ergebnis ist gespeichert; anderen Port mit --port "
                "wählen oder ohne Seite mit --no-web.",
                args.host,
                args.port,
                exc.strerror or exc,
            )
            return 1
        web.start()
        log.info(
            "Bericht, Übernehmen in die Standortdatei und Einstellungen: http://%s:%d/ öffnen. Beenden mit Strg+C.",
            _shown_host(args.host),
            web.port,
        )
    else:
        log.info("Bericht, Übernehmen in die Standortdatei und Einstellungen stehen im Browser. Beenden mit Strg+C.")
    wait_for_ctrl_c(web)
    return 0


def _shown_host(host: str) -> str:
    return host if host not in ("0.0.0.0", "") else "<IP-des-Pi>"


def wait_for_ctrl_c(web: object) -> None:
    """Hält die Seite offen, bis Strg+C kommt (Tests ersetzen das)."""
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass


def cmd_model_download(args: argparse.Namespace, cfg: Config, path: Optional[Path]) -> int:
    from .tools.site_file import toml_value, write_value
    from .video import model

    target = Path(args.to).resolve() if args.to else Path(cfg.video.model.path)
    try:
        if model.matches(target, model.MODEL_SHA256):
            print(f"{target} ist schon vorhanden, Prüfsumme stimmt.")
        else:
            print(f"Lade {model.MODEL_URL}\nnach {target} …")
            model.download(model.MODEL_URL, model.MODEL_SHA256, target)
            print("Fertig, Prüfsumme stimmt.")
    except (OSError, ValueError, http.client.HTTPException) as exc:
        print(f"Fehler: {exc!r}", file=sys.stderr)
        return 1
    if Path(cfg.video.model.path).resolve() == target.resolve():
        return 0
    line = f"[video.model] path = {toml_value(str(target))}"
    if path is None:
        print(f"Keine Standortdatei; dort eintragen: {line}")
        return 0
    try:
        write_value(path, "video.model", "path", str(target))
    except (OSError, ValueError) as exc:  # ValueError schließt ConfigError ein
        print(f"Konnte den Pfad nicht eintragen ({exc}); in {path} eintragen: {line}")
        return 0
    print(f"In {path} eingetragen: {line}")
    return 0


def cmd_mic_test(args: argparse.Namespace, path: Optional[Path]) -> int:
    from .tools.mic_test import MicTest

    overrides = {"audio": {"device": args.device}} if args.device else None
    cfg = load_config(path, overrides)
    return MicTest(cfg, seconds=args.seconds, wav=args.wav).run()


def cmd_report(args: argparse.Namespace, cfg: Config) -> int:
    from .stats.report import (
        build_report,
        parse_day,
        print_table,
        to_records,
        write_csv,
    )
    from .stats.store import StatsStore

    start, end = args.start, args.end
    if args.day:
        d = date.fromisoformat(parse_day(args.day)[:10])
        start, end = d.isoformat(), (d + timedelta(days=1)).isoformat()
    start = parse_day(start) if start else None
    end = parse_day(end) if end else None

    store = StatsStore(args.db or cfg.storage.database, readonly=True)
    meta = store.meta()
    interval = int(meta.get("interval_minutes", cfg.storage.interval_minutes))
    rows = build_report(store, args.group, start, end, args.direction)
    store.close()
    header, records = to_records(rows, args.group, interval, cfg.storage.speed_bin_kmh, cfg.site.speed_limit_kmh)

    if args.csv != "-":
        title = meta.get("site_name", cfg.site.name)
        span = f"{start or 'Anfang'} bis {end or 'heute'}"
        from .stats.report import GROUPS

        print(f"{title} – {GROUPS[args.group]} – {span}\n")
        if records:
            print_table(header, records)
        else:
            print("Keine Daten im gewählten Zeitraum.")
    if args.csv:
        if args.csv == "-":
            write_csv(header, records, sys.stdout)
        else:
            with open(args.csv, "w", newline="", encoding="utf-8") as fh:
                write_csv(header, records, fh)
            print(f"\nCSV gespeichert: {args.csv}")
    return 0


def cmd_show_config(args: argparse.Namespace, path: Optional[Path]) -> int:
    data = load_default_dict() if args.defaults else load_config(path).to_dict()
    print(json.dumps(data, indent=2, ensure_ascii=False))
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    path = find_config(args.config)
    try:
        cfg = load_config(path)
    except ConfigError as exc:
        print(f"Konfigurationsfehler: {exc}", file=sys.stderr)
        return 2
    setup_logging("DEBUG" if args.verbose else cfg.logging.level)
    if path is None and args.command in ("run", "check", "preview", "calibrate"):
        log.warning("Keine Standortdatei gefunden – es gelten nur die Standardwerte.")

    try:
        if args.command == "run":
            return cmd_run(args, cfg)
        if args.command == "preview":
            return cmd_preview(args, path)
        if args.command == "mic-test":
            return cmd_mic_test(args, path)
        if args.command == "calibrate":
            return cmd_calibrate(args, cfg, path)
        if args.command == "check":
            from .tools.check import run_check

            return run_check(cfg, path)
        if args.command == "model-download":
            return cmd_model_download(args, cfg, path)
        if args.command == "report":
            return cmd_report(args, cfg)
        if args.command == "show-config":
            return cmd_show_config(args, path)
    except ConfigError as exc:
        print(f"Konfigurationsfehler: {exc}", file=sys.stderr)
        return 2
    except (FileNotFoundError, ModelError) as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        if exc.errno != errno.EADDRINUSE or args.command not in ("preview", "calibrate"):
            raise
        print(
            f"Fehler: Port {args.port} ist belegt – läuft noch 'hupometer preview' oder 'calibrate'? "
            "Das Programm beenden oder einen anderen Port mit --port wählen.",
            file=sys.stderr,
        )
        return 1
    except KeyboardInterrupt:
        return 130
    return 1
