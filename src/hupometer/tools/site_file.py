"""Einzelne Werte der Standortdatei ändern, ohne den Rest anzufassen.

Vorschau, Kalibrierung und ``model-download`` schreiben damit in die Datei:
nur die geänderten Zeilen, Kommentare und Reihenfolge bleiben. Das Ergebnis
wird vor dem Schreiben wie beim Start geprüft. Vor jeder Änderung kommt die
bisherige Fassung in den Verlauf (``history_dir``); ``restore`` holt sie
zurück.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import math
import os
import re
import shutil
import tempfile
import threading
import tomllib
from collections.abc import Generator, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..config import ConfigError, load_config

#: Art der Punkte -> (Abschnitt, Schlüssel, Name für Meldungen)
KINDS = {
    "roi": ("video.roi", "polygon", "Auswertebereich"),
    "line": ("video.counting", "line", "Zähllinie"),
    "speed": ("video.speed", "image_points", "Tempo-Punkte"),
}


#: Zeichen, die in einer Zeichenkette als ``\\uXXXX`` stehen: Steuerzeichen,
#: die TOML verbietet, und Zeilentrenner, die ein Editor als Zeilenende zeigt
_ESCAPE = re.compile("[\\x00-\\x1f\\x7f\\x85\\u2028\\u2029]")


def toml_value(value: Any) -> str:
    """Wert als TOML (Zahlen, Text, Listen, Tabellen in einer Zeile)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        text = value.replace("\\", "\\\\").replace('"', '\\"')
        return '"' + _ESCAPE.sub(lambda m: f"\\u{ord(m.group()):04X}", text) + '"'
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{k} = {toml_value(v)}" for k, v in value.items() if v is not None) + " }"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(toml_value(v) for v in value) + "]"
    raise TypeError(f"Wert nicht als TOML darstellbar: {value!r}")


def _value_end(lines: list[str], start: int) -> tuple[int, str]:
    """Letzte Zeile des Werts, der in ``lines[start]`` nach ``=`` beginnt, und
    was in dieser Zeile hinter dem Wert steht (z. B. ein Kommentar)."""
    depth = 0
    quote = ""
    began = False
    i = start
    col = lines[start].index("=") + 1
    while i < len(lines):
        line = lines[i]
        while col < len(line):
            ch = line[col]
            if quote:
                if ch == "\\" and quote == '"':
                    col += 1
                elif ch == quote:
                    quote = ""
                    if depth == 0:
                        return i, line[col + 1 :]
            elif ch in "\"'":
                quote, began = ch, True
            elif ch == "#":
                break
            elif ch in "[{":
                depth, began = depth + 1, True
            elif ch in "]}":
                depth -= 1
                if depth == 0:
                    return i, line[col + 1 :]
            elif not ch.isspace():
                began = True
                if depth == 0:
                    m = re.match(r"[^\s#]+", line[col:])
                    assert m is not None
                    return i, line[col + m.end() :]
            col += 1
        if began and depth == 0:
            return i, ""
        i, col = i + 1, 0
    raise ValueError("Wert in der Standortdatei endet nicht")


def _section_end(lines: list[str], start: int) -> int:
    """Erste Zeile nach dem Abschnitt, der in ``lines[start]`` beginnt. Zeilen
    eines Werts über mehrere Zeilen (z. B. ``[0.0, 6.0],``) zählen nicht als
    neuer Abschnitt. Mehrzeilige Zeichenketten und Schlüssel mit Leerzeichen
    erkennt das nicht; dann entsteht ein doppelter Schlüssel, ``load_config``
    lehnt das Ergebnis ab, und die Datei bleibt unverändert."""
    i = start + 1
    while i < len(lines):
        if re.match(r"^\s*\[", lines[i]):
            return i
        if re.match(r"^\s*[A-Za-z0-9_.\-\"']+\s*=", lines[i]):
            i = _value_end(lines, i)[0]
        i += 1
    return len(lines)


def _lines(text: str) -> list[str]:
    """Zeilen wie ``load_config`` sie liest: getrennt an LF, CRLF und CR, nicht
    wie ``str.splitlines`` auch an U+2028 und anderen, die TOML in Text erlaubt.
    Eine Datei mit einzelnem CR bekommt beim Schreiben LF."""
    lines = re.split(r"\r\n|\r|\n", text)
    if lines[-1] == "":
        lines.pop()
    return lines


def set_value(text: str, table: str, key: str, value: Any) -> str:
    """``text`` mit ``[table] key = value``; fehlt der Schlüssel, kommt er an
    den Anfang des Abschnitts, fehlt der Abschnitt, ans Ende der Datei."""
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = _lines(text)
    new = f"{key} = {toml_value(value)}"
    header = re.compile(r"^\s*\[\s*" + re.escape(table) + r"\s*\]\s*(#.*)?$")
    start = next((i for i, line in enumerate(lines) if header.match(line)), None)
    if start is None:
        body = nl.join(lines) + nl if lines else ""
        return body + nl.join(["", f"[{table}]", new]) + nl
    end = _section_end(lines, start)
    keyline = re.compile(r"^\s*" + re.escape(key) + r"\s*=")
    found = next((i for i in range(start + 1, end) if keyline.match(lines[i])), None)
    if found is None:
        lines.insert(start + 1, new)
    else:
        last, rest = _value_end(lines, found)
        lines[found : last + 1] = [new + rest.rstrip() if rest.strip() else new]
    return nl.join(lines) + nl


def remove_value(text: str, table: str, key: str) -> str:
    """``text`` ohne ``[table] key``, damit der Standardwert gilt; fehlt der
    Schlüssel, bleibt ``text`` unverändert."""
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = _lines(text)
    header = re.compile(r"^\s*\[\s*" + re.escape(table) + r"\s*\]\s*(#.*)?$")
    start = next((i for i, line in enumerate(lines) if header.match(line)), None)
    if start is None:
        return text
    keyline = re.compile(r"^\s*" + re.escape(key) + r"\s*=")
    found = next((i for i in range(start + 1, _section_end(lines, start)) if keyline.match(lines[i])), None)
    if found is None:
        return text
    del lines[found : _value_end(lines, found)[0] + 1]
    return nl.join(lines) + nl


def apply_points(path: Path, kind: str, points: list[list[float]]) -> str:
    """Schreibt Punkte der Vorschau in die Standortdatei, wenn das Ergebnis
    gültig ist; sonst ConfigError und die Datei bleibt, wie sie war."""
    if kind not in KINDS:
        raise ValueError(f"Unbekannte Art von Punkten: {kind!r}")
    table, key, name = KINDS[kind]
    if not points:
        raise ValueError(f"{name}: keine Punkte geklickt")
    if kind == "speed" and len(points) != 4:
        # die Konfiguration prüft das nur bei eingeschaltetem Tempo
        raise ValueError(f"{name}: genau 4 Punkte nötig, nicht {len(points)}")
    if kind == "line" and len(points) != 2:
        raise ValueError(f"{name}: genau 2 Punkte nötig, nicht {len(points)}")
    rounded = [[round(float(x), 3), round(float(y), 3)] for x, y in points]
    if not all(math.isfinite(v) for point in rounded for v in point):
        raise ValueError(f"{name}: Punkte müssen endliche Zahlen sein")
    note = ""
    if kind == "line":
        rounded, note = _keep_direction(path, rounded)
    write_value(path, table, key, rounded)
    return f"{name} in {path} gespeichert: {toml_value(rounded)}{note}"


#: Unter diesem Betrag des Kosinus gilt eine neue Linie als quer zur alten
ACROSS_COS = 0.3


def _keep_direction(path: Path, line: list[list[float]]) -> tuple[list[list[float]], str]:
    """Die Reihenfolge der Punkte legt fest, welche Fahrtrichtung die erste
    ist (``CountingLine.crossing_direction``). Zeigt die neue Linie entgegen
    der bisherigen, wird sie umgedreht, damit die Namen bei ihrer Richtung
    bleiben. Verglichen wird in Bildpunkten wie die Pfeile der Vorschau."""
    try:
        v = load_config(path).video
    except ConfigError:
        return line, ""  # Datei ungültig: write_value meldet den Fehler
    w, h = (v.capture_height, v.capture_width) if v.rotate in (90, 270) else (v.capture_width, v.capture_height)
    (ax, ay), (bx, by) = line
    (cx, cy), (dx, dy) = v.counting.line
    new = ((bx - ax) * w, (by - ay) * h)
    old = ((dx - cx) * w, (dy - cy) * h)
    lengths = math.hypot(*new) * math.hypot(*old)
    if lengths == 0:
        return line, ""  # ein Punkt statt einer Linie: die Prüfung in write_value lehnt ihn ab
    cos = (new[0] * old[0] + new[1] * old[1]) / lengths
    if abs(cos) < ACROSS_COS:
        return line, " – sie liegt quer zur bisherigen: Richtungsnamen an den Pfeilen prüfen"
    if cos < 0:
        return line[::-1], " (Punkte umgedreht, damit die Richtungsnamen zur Fahrtrichtung passen wie bisher)"
    return line, ""


def _split(dotted: str) -> tuple[str, str]:
    table, sep, key = dotted.rpartition(".")
    if not sep or not table or not key:
        raise ValueError(f"Unbekannte Einstellung: {dotted!r}")
    return table, key


#: Verhindert, dass zwei Browserfenster desselben Programms gleichzeitig
#: schreiben; zwischen Programmen (Vorschau und ``model-download``) sperrt
#: ``_locked`` zusätzlich mit ``flock`` auf den Ordner des Verlaufs.
_LOCK = threading.Lock()


@contextlib.contextmanager
def _locked(path: Path) -> Generator[None, None, None]:
    with _LOCK:
        folder = history_dir(path)
        if not folder.is_dir():
            mode = path.stat().st_mode & 0o777
            try:
                folder.mkdir()
            except FileExistsError:
                pass  # ein anderes Programm war schneller
            else:
                # lesbar für dieselben wie die Datei; schreiben darf der Besitzer, auch bei schreibgeschützter Datei
                folder.chmod(mode | 0o700 | (mode & 0o044) >> 2)
                _own_like(folder, path)
        fd = os.open(folder, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)


def _own_like(target: Path, path: Path) -> None:
    """Gibt ``target`` dem Besitzer der Standortdatei, z. B. nach ``sudo``."""
    if not target.is_dir():
        shutil.copymode(path, target)
    st = path.stat()
    try:
        os.chown(target, st.st_uid, st.st_gid)
    except PermissionError:
        pass  # ohne root nur möglich, wenn sie ohnehin dem Aufrufer gehört


def write_value(path: Path, table: str, key: str, value: Any, note: str = "") -> None:
    """Schreibt ``[table] key = value`` in die Standortdatei, nur wenn sie
    danach gültig ist; sonst ConfigError, und die Datei bleibt, wie sie war."""
    write_values(path, {f"{table}.{key}": value}, note or f"{table}.{key}")


def write_values(path: Path, changes: Mapping[str, Any], note: str) -> None:
    """Ändert mehrere Werte (``"video.speed.enabled": True``) auf einmal;
    ``None`` entfernt einen Wert, dann gilt der Standard. Geprüft wird nur das
    Ergebnis aller Änderungen zusammen."""
    path = Path(path).resolve()  # ein Link auf die Standortdatei bleibt ein Link
    with _locked(path):
        old = path.read_bytes().decode("utf-8")
        new = old
        for dotted, value in changes.items():
            table, key = _split(dotted)
            new = remove_value(new, table, key) if value is None else set_value(new, table, key, value)
        _check_changes(old, new, changes)
        _replace(path, old, new, note)


def _plain(value: Any) -> Any:
    """Wert, wie TOML ihn zurückliest: ohne None in Tabellen, Listen statt Tupel."""
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items() if v is not None}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def _lookup(data: dict[str, Any], dotted: str) -> Any:
    node: Any = data
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def _parse(text: str) -> dict[str, Any]:
    """Wie ``load_config``: ``tomllib`` kennt kein einzelnes CR als Zeilenende."""
    return tomllib.loads("\n".join(_lines(text)))


def _check_changes(old: str, new: str, changes: Mapping[str, Any]) -> None:
    """Liest das Ergebnis zurück: ``set_value`` und ``remove_value`` kennen nur
    ``[abschnitt] schlüssel = …``. Steht ein Wert anders in der Datei (als
    Punkt-Schlüssel, in einer Inline-Tabelle) oder steht ein Abschnittskopf
    in einer mehrzeiligen Zeichenkette, käme die Änderung nicht an oder
    machte die Datei kaputt."""
    try:
        data = _parse(new)
    except tomllib.TOMLDecodeError:
        try:
            _parse(old)
        except tomllib.TOMLDecodeError:
            return  # war schon kaputt: meldet load_config mit Zeile und Grund
        data = None
    for dotted, value in changes.items():
        if data is None or _lookup(data, dotted) != _plain(value):
            names = dotted if data is not None else ", ".join(changes)
            raise ValueError(
                f"{names} steht in einer Form in der Standortdatei, die hupometer nicht ändern kann "
                "(z. B. als Punkt-Schlüssel oder in einer Inline-Tabelle); bitte im Editor ändern"
            )


def _write_synced(target: Path, data: bytes) -> None:
    """Schreibt ``data`` bis auf die Karte: ohne fsync kann nach einem
    Stromausfall eine leere Datei an die Stelle der alten treten."""
    with target.open("wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def _sync_dir(folder: Path) -> None:
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _replace(path: Path, old: str, new: str, note: str) -> None:
    """Schreibt ``new`` über eine Kopie im selben Ordner, wenn es gültig ist,
    und legt ``old`` vorher in den Verlauf. Nur unter ``_locked`` aufrufen."""
    if new == old:
        return
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".neu")
    os.close(fd)
    tmp = Path(name)
    try:
        _write_synced(tmp, new.encode("utf-8"))
        _own_like(tmp, path)
        try:
            load_config(tmp)
        except ConfigError as exc:
            raise ConfigError(str(exc).replace(str(tmp), str(path))) from exc
        _keep_version(path, old, note)
        os.replace(tmp, path)
        _sync_dir(path.parent)
    finally:
        tmp.unlink(missing_ok=True)


# ------------------------------------------------------------------ Verlauf

#: So viele frühere Fassungen bleiben erhalten
MAX_VERSIONS = 30
_INDEX = "verlauf.json"
_ID = re.compile(r"^\d{8}-\d{6}-\d{6}$")


@dataclass(frozen=True)
class Version:
    """Eine frühere Fassung: ``note`` sagt, welche Änderung danach kam."""

    id: str
    time: datetime
    note: str


def history_dir(path: Path) -> Path:
    """Ordner mit den früheren Fassungen, neben der Standortdatei."""
    p = Path(path).resolve()
    return p.with_name(f".{p.name}.verlauf")


def _read_index(folder: Path) -> list[Version]:
    """Einträge des Verzeichnisses, älteste zuerst; ein kaputtes Verzeichnis
    gilt als leer."""
    try:
        entries = json.loads((folder / _INDEX).read_text("utf-8"))
    except (OSError, ValueError):
        return []
    found = []
    for e in entries if isinstance(entries, list) else []:
        try:
            if _ID.match(e["id"]):
                found.append(Version(e["id"], datetime.fromisoformat(e["time"]), str(e.get("note", ""))))
        except (TypeError, KeyError, ValueError):
            continue
    return found


def history(path: Path) -> list[Version]:
    """Frühere Fassungen, die neueste zuerst."""
    folder = history_dir(path)
    return [v for v in reversed(_read_index(folder)) if (folder / f"{v.id}.toml").is_file()]


_ID_FORMAT = "%Y%m%d-%H%M%S-%f"


def _keep_version(path: Path, text: str, note: str) -> None:
    folder = history_dir(path)
    now = datetime.now()
    while (folder / f"{now.strftime(_ID_FORMAT)}.toml").exists():  # Uhr zurückgestellt
        now += timedelta(microseconds=1)
    entry = Version(now.strftime(_ID_FORMAT), now.replace(microsecond=0), note)
    stored = folder / f"{entry.id}.toml"
    _write_synced(stored, text.encode("utf-8"))
    _own_like(stored, path)
    # Reihenfolge des Verzeichnisses, nicht der Uhrzeit: ohne Uhr mit Batterie
    # (Pi 2) kann die Zeit nach einem Stromausfall zurückspringen
    indexed = _read_index(folder)
    known = {v.id for v in indexed}
    lost = []  # Fassungen, die ein kaputtes Verzeichnis verloren hat, ältere zuerst
    for file in sorted(folder.glob("*.toml")):
        if _ID.match(file.stem) and file.stem not in known and file.stem != entry.id:
            try:
                when = datetime.strptime(file.stem, _ID_FORMAT).replace(microsecond=0)
            except ValueError:
                continue  # Name wie eine Fassung, aber kein Datum: wird unten gelöscht
            lost.append(Version(file.stem, when, "(Notiz verloren)"))
    kept = [*lost, *(v for v in indexed if v.id != entry.id), entry][-MAX_VERSIONS:]
    ids = {v.id for v in kept}
    for file in folder.glob("*.toml"):
        if _ID.match(file.stem) and file.stem not in ids:
            file.unlink(missing_ok=True)
    tmp = folder / f".{_INDEX}.neu"
    tmp.unlink(missing_ok=True)  # Rest nach einem Stromausfall, vielleicht schreibgeschützt
    index = [{"id": v.id, "time": v.time.isoformat(timespec="seconds"), "note": v.note} for v in kept]
    _write_synced(tmp, json.dumps(index, ensure_ascii=False, indent=1).encode("utf-8"))
    _own_like(tmp, path)
    os.replace(tmp, folder / _INDEX)
    _sync_dir(folder)


def _when(t: datetime) -> str:
    return t.strftime("%d.%m. %H:%M:%S")


def restore(path: Path, version_id: str) -> str:
    """Holt eine frühere Fassung zurück; die jetzige kommt in den Verlauf."""
    path = Path(path).resolve()
    with _locked(path):
        version = next((v for v in history(path) if v.id == version_id), None)
        if version is None:
            raise ValueError("Diese Fassung gibt es nicht (mehr)")
        old = path.read_bytes().decode("utf-8")
        new = (history_dir(path) / f"{version.id}.toml").read_bytes().decode("utf-8")
        _replace(path, old, new, f"vor Wiederherstellung der Fassung vom {_when(version.time)}")
    return f"Fassung vom {_when(version.time)} wiederhergestellt (vor: {version.note})"


#: Was ``reset`` behält: Angaben zum Ort, Kamera mit Montage und Zuschnitt,
#: Mikrofon mit Pegelabgleich, Datenbank mit Intervall, Modelldatei
KEEP_ON_RESET = (
    "site.name",
    "site.timezone",
    "site.speed_limit_kmh",
    "storage.database",
    "storage.interval_minutes",
    "video.enabled",
    "video.backend",
    "video.source",
    "video.capture_width",
    "video.capture_height",
    "video.capture_fps",
    "video.fourcc",
    "video.rotate",
    "video.flip_horizontal",
    "video.flip_vertical",
    "video.crop.top",
    "video.crop.bottom",
    "video.crop.left",
    "video.crop.right",
    "video.model.path",
    "audio.enabled",
    "audio.backend",
    "audio.device",
    "audio.sample_rate",
    "audio.calibration_offset_db",
)
#: Für Meldungen und die Seite: was ``reset`` behält
KEEP_TEXT = (
    "Ort (Name, Zeitzone, Tempolimit), Kamera (Gerät, Auflösung, Drehung, Zuschnitt), "
    "Mikrofon (Gerät, Abtastrate, Pegelabgleich), Datenbank mit Intervall und Modelldatei"
)


def reset(path: Path) -> str:
    """Setzt alles außer ``KEEP_ON_RESET`` auf die Standardwerte."""
    path = Path(path).resolve()
    with _locked(path):
        old = path.read_bytes().decode("utf-8")
        try:
            data = _parse(old)
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"{path}: TOML-Syntaxfehler: {exc}") from exc
        new = f"# Standortdatei, zurückgesetzt am {_when(datetime.now())}. Die frühere Fassung steht im Verlauf.\n"
        for dotted in KEEP_ON_RESET:
            value = _lookup(data, dotted)
            if value is not None:
                new = set_value(new, *_split(dotted), value)
        _replace(path, old, new, "Alles zurückgesetzt")
    return f"Standortdatei zurückgesetzt; geblieben sind {KEEP_TEXT}"
