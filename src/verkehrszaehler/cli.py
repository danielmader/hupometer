"""Kommandozeile: ``verkehrszaehler <befehl> [optionen]``."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

from . import __version__
from .config import Config, ConfigError, load_config, load_default_dict

ENV_CONFIG = "VERKEHRSZAEHLER_CONFIG"
DEFAULT_CONFIG = Path("/etc/verkehrszaehler/standort.toml")

log = logging.getLogger("verkehrszaehler")


def find_config(arg: Optional[str]) -> Optional[Path]:
    """Reihenfolge: --config, Umgebungsvariable, /etc/verkehrszaehler/standort.toml."""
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


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="verkehrszaehler",
        description="Verkehrs- und Hupzähler – speichert ausschließlich Statistiken.",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument("-c", "--config", help=f"Standortdatei (Standard: ${ENV_CONFIG} oder {DEFAULT_CONFIG})")
    p.add_argument("-v", "--verbose", action="store_true", help="ausführliche Ausgaben (DEBUG)")
    sub = p.add_subparsers(dest="command", required=True, metavar="BEFEHL")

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

    sub.add_parser("check", help="Konfiguration, Kamera, Mikrofon und Datenbank prüfen")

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
    args = build_parser().parse_args(argv)
    path = find_config(args.config)
    try:
        cfg = load_config(path)
    except ConfigError as exc:
        print(f"Konfigurationsfehler: {exc}", file=sys.stderr)
        return 2
    setup_logging("DEBUG" if args.verbose else cfg.logging.level)
    if path is None and args.command in ("run", "check", "preview"):
        log.warning("Keine Standortdatei gefunden – es gelten nur die Standardwerte.")

    try:
        if args.command == "run":
            return cmd_run(args, cfg)
        if args.command == "preview":
            return cmd_preview(args, path)
        if args.command == "mic-test":
            return cmd_mic_test(args, path)
        if args.command == "check":
            from .tools.check import run_check

            return run_check(cfg, path)
        if args.command == "report":
            return cmd_report(args, cfg)
        if args.command == "show-config":
            return cmd_show_config(args, path)
    except ConfigError as exc:
        print(f"Konfigurationsfehler: {exc}", file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 1
