# Changelog

Alle wichtigen Änderungen an diesem Projekt. Format nach
[Keep a Changelog](https://keepachangelog.com/de/1.1.0/), Versionen nach
[Semantic Versioning](https://semver.org/lang/de/).

## [Unreleased]

### Hinzugefügt

- Abhängigkeitsgruppe `notebook` (ipykernel, matplotlib), um das Paket in
  Jupyter-Notebooks zu erkunden.

## [0.1.0] - 2026-12-11

### Hinzugefügt

- Erster Entwurf: Fahrzeugzählung je Richtung mit Tempo und Größenklasse
  (OpenCV, Hintergrundmodell), Hupenerkennung per FFT, Statistik in SQLite.
- Befehle `run`, `preview`, `mic-test`, `check`, `report`, `show-config`.
- Standortdatei getrennt von den Standardwerten in `default.toml`.
- systemd-Dienst ohne Netzwerkzugriff.
