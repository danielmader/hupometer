# hupometer

Verkehrs- und Hupzähler für den Raspberry Pi (ab Pi 2). Eine Webcam zählt
Fahrzeuge je Richtung, schätzt deren Geschwindigkeit und Größenklasse; ein
Mikrofon erkennt Hupsignale. **Gespeichert werden ausschließlich
Statistiken** – keine Bilder, keine Videos, keine Tonaufnahmen.

```
Kamera ─► Vorverarbeitung ─► Hintergrundmodell ─► Tracker ─► Zähllinie/Tempo/Klasse ─┐
                                                                                     ├─► Statistik (RAM) ─► SQLite (alle 5 min)
Mikrofon ─► FFT je 128 ms ─► Grundton + Harmonische ─► Ereignislogik ────────────────┘
```

> **Stand: 0.3.0.** Die Tests laufen mit synthetischen Videos und
> Hupsignalen. Zählung und Kalibrierung liefen am PC mit einer USB-Kamera an
> einer echten Straße, die Erkennung mit Modell dort erst wenige Minuten. Auf
> einem Raspberry Pi und mit echtem Mikrofon ist das Programm noch nicht
> erprobt.

![Kamera-Vorschau zur Justage an einer synthetischen Testszene](docs/bilder/vorschau-beispiel.jpg)

## Was das System kann – und was nicht

| Funktion | Verfahren | Bemerkung |
|---|---|---|
| Fahrzeuge zählen, je Richtung | Hintergrundsubtraktion (OpenCV MOG2), Tracking, Zähllinie | kein neuronales Netz, läuft auf dem Pi 2 |
| Wahlweise bei Tag: Erkennungsmodell | YOLOX-nano über OpenCV DNN, erkennt Auto, Bus, Lkw, Fahrrad, Motorrad | für Pi 4/5 oder PC, Modell wird mit `hupometer model-download` geladen ([Erkennungsmodell](docs/modell.md)) |
| Geschwindigkeit | Homographie Bild → Fahrbahn aus 4 vermessenen Punkten, Ausgleichsgerade über die ganze Spur | statistisch brauchbar, kein Messgerät |
| Größenklasse | Länge entlang der Fahrbahn (m) oder Fläche (px) | Zweirad / Pkw / Transporter / Lkw – grob |
| Nachtmodus | Scheinwerfer und Rücklichter statt Bewegungsflecken, Umschalten nach Helligkeit | nachts ohne Größenklasse |
| Kalibrierung | Ein Mensch gibt 10–15 Minuten lang Fahrzeuge ein; hupometer vergleicht und schlägt Einstellungen, Tempo-Maßstab und Klassengrenzen vor | `hupometer calibrate` im Browser |
| Hupen zählen | Spektralanalyse: harmonischer Grundton 200–800 Hz, Pegel über Grundgeräusch, Dauer | Sirenen/Alarmanlagen (lange Töne) werden getrennt erfasst |
| Abdeckung | Sekunden tatsächlich ausgewerteter Video-/Audiozeit je Intervall | zeigt Ausfälle und Lücken |

**Nicht** möglich bzw. bewusst nicht vorgesehen: Kennzeichen lesen,
Personen erkennen, gerichtsfeste
Geschwindigkeitsmessung, Zuordnung einer Hupe zu einem Fahrzeug.

## Datenschutz durch Technik

Das System ist so gebaut, dass personenbezogene Daten gar nicht erst
entstehen oder dauerhaft gespeichert werden:

- Bilder werden direkt auf 320 px Breite verkleinert, im Arbeitsspeicher
  analysiert und sofort verworfen, auch vom wahlweisen Erkennungsmodell.
  Kennzeichen und Gesichter sind bei dieser Auflösung nicht lesbar.
- Gehwege, Eingänge und Fenster lassen sich ganz abschneiden
  (`[video.crop]`): Diese Bereiche werden nie verarbeitet, nie angezeigt und
  nie gepuffert ([Zuschnitt](docs/justage.md#zuschnitt)).
- Ton wird nur blockweise (128 ms) als Spektrum ausgewertet; die Samples
  werden nie gespeichert. Gespeichert werden nur Anzahl, Dauer, Spitzenpegel
  und Grundton.
- Die Datenbank enthält nur Zählungen und Summen je 15-Minuten-Intervall
  (Einzelereignisse nur optional und auch dann nur als Zahlen).
- Der systemd-Dienst läuft mit `PrivateNetwork=yes`: Er kann technisch keine
  Daten über das Netzwerk senden.
- Bilder sieht man nur bei der Einrichtung in der Kamera-Vorschau
  (`hupometer preview`). Auch dort wird nichts gespeichert.
- Ausnahme Kalibrierung (`hupometer calibrate`): Während der Aufnahme
  (höchstens 30 Minuten) und danach hält hupometer die verkleinerten Bilder
  im Arbeitsspeicher, damit du Eingaben im Abspieler nachtragen kannst und
  um sie mit anderen Einstellungen erneut auszuwerten. Sie werden nie auf
  einen Datenträger geschrieben und mit der Auswertung gelöscht. Startet
  niemand die Auswertung, löscht hupometer sie 12 Stunden nach der
  Aufnahme. Die gespeicherten Rohdaten der Kalibrierung enthalten je
  Bild die Rahmen der erkannten Objekte, also auch die Wege von Personen
  durch das Bild ([Kalibrierung](docs/kalibrierung.md#datenschutz)).

**Hinweis (keine Rechtsberatung):** Auch flüchtige Auswertung von Kamerabild
und Ton im öffentlichen Raum kann unter die DSGVO fallen. Beim Ton ist
zusätzlich § 201 StGB zu beachten. Am besten richtest du die Kamera nur auf die
Fahrbahn, nicht auf Gehwege, Eingänge oder Fenster, und schneidest im
Auswertebereich alles andere weg. Nachbarn zu informieren, schafft
Vertrauen. Testaufnahmen für die [Offline-Abstimmung](docs/entwicklung.md#offline-abstimmung-mit-aufnahmen) machst du nur
kurz, nur wenn nötig, und löschst sie danach.

## Schnellstart

Auf dem Raspberry Pi (Raspberry Pi OS Lite, 32 Bit):

```bash
sudo apt install -y python3-numpy python3-opencv alsa-utils v4l-utils git
git clone https://github.com/danielmader/hupometer.git /opt/hupometer
cd /opt/hupometer
python3 -m venv --system-site-packages .venv
.venv/bin/pip install --no-deps -e .
.venv/bin/hupometer -c config/standort.example.toml check
```

Die vollständige Einrichtung mit Benutzer, Standortdatei und Dienst steht in
[docs/installation.md](docs/installation.md).

## Dokumentation

| Dokument | Inhalt |
|---|---|
| [Installation und Einrichtung](docs/installation.md) | Hardware, Montage, Installation auf dem Pi, Konfiguration |
| [Kamera- und Mikrofon-Justage](docs/justage.md) | Vorschau, Auswertebereich, Zähllinie, Tempo-Kalibrierung, Hupenerkennung |
| [Kalibrierung mit Eingaben](docs/kalibrierung.md) | Fahrzeuge eingeben, Genauigkeit messen, Einstellungen vorschlagen lassen |
| [Erkennungsmodell](docs/modell.md) | YOLOX-nano bei Tag statt Bewegungserkennung (Pi 4/5 oder PC) |
| [Betrieb und Auswertung](docs/betrieb.md) | systemd-Dienst, SD-Karte, Uhrzeit, Berichte, Fehlersuche |
| [Genauigkeit, Grenzen und Leistung](docs/grenzen.md) | Wie genau die Zahlen sind, Bildrate auf dem Pi 2 |
| [Entwicklung](docs/entwicklung.md) | Arbeiten am PC, Tests, Offline-Abstimmung, Projektstruktur |

Änderungen: [CHANGELOG.md](CHANGELOG.md).

## Lizenz

[MIT](LICENSE)
