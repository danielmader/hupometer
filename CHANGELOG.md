# Changelog

Alle wichtigen Änderungen an diesem Projekt. Format nach
[Keep a Changelog](https://keepachangelog.com/de/1.1.0/), Versionen nach
[Semantic Versioning](https://semver.org/lang/de/).

## [Unreleased]

### Hinzugefügt

- Abhängigkeitsgruppe `notebook` (ipykernel, matplotlib), um das Paket in
  Jupyter-Notebooks zu erkunden.
- Nachtmodus (`[video.night]`): Im Dunkeln zählt hupometer Fahrzeuge an
  ihren Scheinwerfern und Rücklichtern statt an Bewegungsflecken. Lichtkegel
  und zerfallene Fahrzeuge zählen nicht mehr mehrfach. Umschalten nach der
  Helligkeit im Auswertebereich; nachts gilt die Klasse `unbekannt`.
- Befehl `hupometer calibrate`: Ein Mensch gibt im Browser 10–15 Minuten
  lang vorbeifahrende Fahrzeuge ein (Richtung und Typ). hupometer misst
  daran seine Genauigkeit und schlägt Einstellungen, einen groben
  Tempo-Maßstab und Klassengrenzen vor. Die Bilder bleiben dabei nur im
  Arbeitsspeicher und werden danach gelöscht. Mit `--data` mehrfach
  wertet hupometer gespeicherte Sitzungen gemeinsam aus, etwa Tag und Nacht.

- Zuschnitt `[video.crop]`: Oben, unten, links und rechts lässt sich ein
  Anteil des Kamerabilds abschneiden. Diese Bereiche werden nie verarbeitet,
  angezeigt oder gepuffert. Koordinaten beziehen sich weiter auf das ganze
  Kamerabild, auch die Klickwerte der Vorschau.

- Vorschau: Knöpfe „Als Auswertebereich“, „Als Zähllinie“ und „Als
  Tempo-Punkte“ schreiben geklickte Punkte direkt in die Standortdatei. Nur
  dieser Wert ändert sich; ungültige Werte werden nicht geschrieben.

### Geändert

- Die Vorschau zeigt das Bild höchstens 640 px breit statt bis zu 960 px.
  Beschriftungen im Bild stehen auf einem abgedunkelten Feld und bleiben
  innerhalb des Bildes.
- Kameras unter `/dev/v4l/by-id/…` und anderen Pfaden unter `/dev/` öffnet
  hupometer jetzt ausdrücklich mit V4L2, wie schon `/dev/videoN`.

### Korrigiert

- Nachts zählte hupometer ein Fahrzeug manchmal zusätzlich in der
  Gegenrichtung oder in der falschen Richtung: Der Mittelpunkt einer Spur
  sprang zwischen einem Licht und der ganzen Lichtgruppe zurück über die
  Zähllinie. Jetzt zählt die erste Überquerung in Fahrtrichtung der Spur.

## [0.1.0] - 2026-12-11

### Hinzugefügt

- Erster Entwurf: Fahrzeugzählung je Richtung mit Tempo und Größenklasse
  (OpenCV, Hintergrundmodell), Hupenerkennung per FFT, Statistik in SQLite.
- Befehle `run`, `preview`, `mic-test`, `check`, `report`, `show-config`.
- Standortdatei getrennt von den Standardwerten in `default.toml`.
- systemd-Dienst ohne Netzwerkzugriff.
