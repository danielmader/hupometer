"""Einzelne Werte der Standortdatei ändern, ohne den Rest anzufassen.

Die Vorschau schreibt damit geklickte Punkte in die Datei: nur die eine
Zeile (bzw. den einen Wert über mehrere Zeilen), Kommentare und Reihenfolge
bleiben. Das Ergebnis wird vor dem Schreiben wie beim Start geprüft.
"""

from __future__ import annotations

import math
import os
import re
import shutil
from pathlib import Path
from typing import Any

from ..config import ConfigError, load_config

#: Art der Punkte -> (Abschnitt, Schlüssel, Name für Meldungen)
KINDS = {
    "roi": ("video.roi", "polygon", "Auswertebereich"),
    "line": ("video.counting", "line", "Zähllinie"),
    "speed": ("video.speed", "image_points", "Tempo-Punkte"),
}


def toml_value(value: Any) -> str:
    """Wert als TOML (Zahlen, Text, Listen, Tabellen in einer Zeile)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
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


def set_value(text: str, table: str, key: str, value: Any) -> str:
    """``text`` mit ``[table] key = value``; fehlt der Schlüssel, kommt er an
    den Anfang des Abschnitts, fehlt der Abschnitt, ans Ende der Datei."""
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    new = f"{key} = {toml_value(value)}"
    header = re.compile(r"^\s*\[\s*" + re.escape(table) + r"\s*\]\s*(#.*)?$")
    start = next((i for i, line in enumerate(lines) if header.match(line)), None)
    if start is None:
        body = text if not text or text.endswith(("\n", "\r\n")) else text + nl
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


def write_value(path: Path, table: str, key: str, value: Any) -> None:
    """Schreibt ``[table] key = value`` in die Standortdatei, nur wenn sie
    danach gültig ist; sonst ConfigError, und die Datei bleibt, wie sie war."""
    path = path.resolve()  # ein Link auf die Standortdatei bleibt ein Link
    text = path.read_bytes().decode("utf-8")
    tmp = path.with_name(f".{path.name}.neu")
    try:
        tmp.write_bytes(set_value(text, table, key, value).encode("utf-8"))
        shutil.copymode(path, tmp)
        st = path.stat()
        try:
            os.chown(tmp, st.st_uid, st.st_gid)  # z. B. mit sudo: Datei bleibt dem Benutzer
        except PermissionError:
            pass  # ohne root nur möglich, wenn sie ohnehin dem Aufrufer gehört
        load_config(tmp)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
