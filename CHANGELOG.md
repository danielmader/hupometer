# Changelog

Alle wichtigen Änderungen an diesem Projekt. Format nach
[Keep a Changelog](https://keepachangelog.com/de/1.1.0/), Versionen nach
[Semantic Versioning](https://semver.org/lang/de/).

## [Unreleased]

### Behoben

- `docs/entwicklung.md`: Die Einrichtung des Notebook-Filters nennt jetzt
  auch `filter.ohne-ausgaben.smudge`. Ohne sie brach `git checkout` bei
  Notebooks ab.

## [0.3.0] - 2026-12-13

Erkennung mit Modell (YOLOX-nano) und Hybrid für Pi 4/5 und PC, Umschalten
in der Vorschau, Einstellungen im Browser.

### Hinzugefügt

- Einstellungen im Browser: Vorschau und Kalibrierung zeigen jeden Wert der
  Standortdatei mit Erklärung; ändern, auf den Standard setzen, frühere
  Fassungen zurückholen (hupometer hebt vor jeder Änderung die bisherige
  auf) oder alles außer Ort, Kamera, Mikrofon, Datenbank und Modelldatei
  zurücksetzen. Auch die Erkennung lässt sich hier dauerhaft umschalten.
- Dritte Erkennung `video.detector.method = "hybrid"`: Die Bewegung zählt,
  das Erkennungsmodell nennt den Typ der bewegten Fahrzeuge. Die
  Kalibrierung vergleicht alle drei Erkennungen mit den Eingaben.
- Vorschau: Knöpfe schalten die Erkennung (Bewegung, Modell, Bewegung +
  Modell) ohne Neustart um; eine Tabelle zeigt je Erkennung, was sie
  gezählt hat, auch je Stunde.
- Kalibrierung: Der Bericht im Browser übernimmt angehakte Änderungen in die
  Standortdatei, und die Klassengrenzen lassen sich an den Größen der
  eingegebenen Fahrzeuge ziehen. `calibrate --data` öffnet dieselbe Seite
  (`--no-web` ohne).
- `hupometer` ohne Befehl zeigt die Hilfe mit den wichtigsten Beispielen
  statt einer Fehlermeldung; `hupometer -h` zeigt sie ebenso.
- Notebook `notebooks/labor.ipynb` zum Ausprobieren am PC: Geometrie,
  Bewegungserkennung und Erkennungsmodell im Vergleich an einer Szene mit
  bekanntem Soll, Webcam, Hupenerkennung, Statistik. Eigene Werte in
  `notebooks/lokal.toml` (nicht im Repo). Ausgaben können Kamerabilder
  enthalten: Ein Git-Filter (`notebooks/ohne_ausgaben.py`, einmal je Klon
  einrichten) nimmt sie beim Commit heraus, und ein Test lehnt Notebooks mit
  gespeicherten Ausgaben ab.
- Erkennungsmodell YOLOX-nano für Pi 4/5 oder PC
  (`[video.detector] method = "model"`, `[video.model]`): Bei Tag findet ein
  neuronales Netz über OpenCV DNN die Fahrzeuge und nennt ihren Typ (Auto,
  Bus, Lkw, Fahrrad, Motorrad); nachts zählen weiter die Lichter. Keine neue
  Abhängigkeit. Siehe `docs/modell.md`.
- Befehl `hupometer model-download`: lädt das Modell (Apache-2.0) von der
  Release-Seite von YOLOX und legt es nur ab, wenn die SHA-256-Prüfsumme
  stimmt, und trägt einen abweichenden Pfad (`--to`) in die Standortdatei
  ein. Liegt die Datei mit richtiger Prüfsumme schon da, lädt er nicht neu.
  `hupometer check` zeigt Datei, Prüfsumme und Zeit je Bild.
- `hupometer calibrate` vergleicht Bewegungserkennung und Modell an deinen
  Eingaben, wenn die Modelldatei bereitliegt, und schlägt die andere
  Erkennung vor, wenn sie besser zählt. Ein Modell, das langsamer rechnet,
  als die Bilder der Aufnahme kamen, schlägt es nicht vor. Der Bericht
  zeigt bei Tag auch, wie oft der Typ stimmte.

### Geändert

- `docs/justage.md`: Tempo-Kalibrierung Schritt für Schritt mit Skizze
  (`docs/bilder/tempo-punkte.svg`): welche vier Punkte, Reihenfolge der
  Klicks und der `world_points`, Maße schätzen an Teilen, die sich
  wiederholen, und warum nur die Länge entlang der Straße das Tempo ändert.

### Behoben

- Kalibrierung: Die grobe Tempo-Kalibrierung legt das Raster dorthin, wo
  die Autos die Straße berühren, nicht auf Höhe der Karosserie. Vorher
  stimmte der Maßstab nur in der Mitte der markierten Autos, auf der nahen
  und der fernen Spur nicht.
- Kalibrierung: Klassengrenzen misst hupometer mit den bisherigen
  Einstellungen. Erhöhte der Vorschlag `min_area_px`, fielen kleine
  Fahrzeuge heraus, und es gab keinen Klassenvorschlag. Verliert der
  Vorschlag einen Typ zum großen Teil, warnt der Bericht.
- Ein laufendes Programm liest `default.toml` nicht mehr neu. Wurde sie
  während einer Kalibrierung aktualisiert, scheiterten Abstimmung,
  Tempo- und Klassenvorschlag an „Unbekannter Schlüssel“.
- Eingaben aus der Lernphase am Anfang einer Kalibrierung (im Abspieler
  möglich) zählen nicht mehr als verpasste Fahrzeuge.
- `preview` und `calibrate` melden einen belegten Port mit einem kurzen
  Hinweis statt eines Tracebacks.
- `preview` und `calibrate` drucken keinen Traceback mehr, wenn der Browser
  eine Anfrage abbricht, etwa beim Neuladen der Seite während der
  Auswertung (`BrokenPipeError`).
- Git übergeht die Ergebnisse von `calibrate` (`kalibrierung-…`), wenn sie
  im Repo-Ordner landen; ihre Rohdaten enthalten Wege von Personen.
- Der Knopf „Als Zähllinie“ der Vorschau behält die Fahrtrichtung der
  Richtungsnamen bei. Wurde die Linie andersherum geklickt, dreht er die
  Punkte um; vorher standen die Namen danach am falschen Pfeil.
- `hupometer check` rechnet bei um 90° oder 270° gedrehter Kamera mit dem
  hochkant liegenden Bild (Pixel pro Meter an der Zähllinie).
- `docs/installation.md`: Auch der Ordner `/etc/hupometer` gehört während
  der Einrichtung dem eigenen Benutzer. Sonst scheitern die Knöpfe der
  Vorschau, die die Standortdatei über eine Kopie im selben Ordner ersetzen.

## [0.2.0] - 2026-12-12

Erste veröffentlichte Version.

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

- Kalibrierung: Nach der Aufnahme zeigt die Seite einen Abspieler mit
  Auswertebereich und Zähllinie (anhalten, ½×/1×/2×, 5 s zurück/vor,
  Eingaben als Marken unter dem Bild). Eingaben lassen sich dort zur
  Videozeit nachtragen und löschen; „Auswerten“ startet die Auswertung.
  Ohne Auswertung löscht hupometer die Bilder nach 12 Stunden.

### Geändert

- Screenshots der Vorschau und der Kalibrierung (Eingabe, Abspieler,
  Bericht) in `docs/`, alle an einer synthetischen Testszene.
- Vorschau und Kalibrierung zeigen das Bild höchstens 640 px breit statt
  bis zu 960 bzw. 800 px.
- Beschriftungen im Bild stehen auf einem abgedunkelten Feld und bleiben
  innerhalb des Bildes.
- Kalibrierung: Der Knopf „Fertig“ heißt jetzt „Aufnahme beenden“ und führt
  zum Abspieler. `Strg+C` wertet weiter sofort aus.
- Kalibrierung: neue Tasten, Zeigefinger auf Auto. Links (Richtung 0)
  `4`/`F` Auto, `3`/`D` Lkw/Bus/Anhänger, `2`/`S` Fahrrad, `1`/`A`
  Motorrad; rechts (Richtung 1) `7`/`J`, `8`/`K`, `9`/`L`, `0`/`Ö`.
- Vorschau und Kalibrierung beantworten nur Anfragen an eine IP-Adresse,
  `localhost` oder den Namen des Rechners (Schutz gegen DNS-Rebinding).
- Kameras unter `/dev/v4l/by-id/…` und anderen Pfaden unter `/dev/` öffnet
  hupometer jetzt ausdrücklich mit V4L2, wie schon `/dev/videoN`.

### Korrigiert

- Nachts zählte hupometer ein Fahrzeug manchmal zusätzlich in der
  Gegenrichtung oder in der falschen Richtung: Der Mittelpunkt einer Spur
  sprang zwischen einem Licht und der ganzen Lichtgruppe zurück über die
  Zähllinie. Jetzt zählt die erste Überquerung in Fahrtrichtung der Spur.

## [0.1.0] - 2026-12-11

Erster Entwurf, nicht veröffentlicht.

### Hinzugefügt

- Erster Entwurf: Fahrzeugzählung je Richtung mit Tempo und Größenklasse
  (OpenCV, Hintergrundmodell), Hupenerkennung per FFT, Statistik in SQLite.
- Befehle `run`, `preview`, `mic-test`, `check`, `report`, `show-config`.
- Standortdatei getrennt von den Standardwerten in `default.toml`.
- systemd-Dienst ohne Netzwerkzugriff.

[Unreleased]: https://github.com/danielmader/hupometer/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/danielmader/hupometer/releases/tag/v0.3.0
[0.2.0]: https://github.com/danielmader/hupometer/releases/tag/v0.2.0
