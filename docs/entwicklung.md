# Entwicklung

## Arbeiten am PC (x86_64 / aarch64)

Hier funktioniert der normale uv-Arbeitsablauf. OpenCV kommt dabei als Extra
von PyPI:

```bash
uv sync --extra opencv        # legt .venv an, inkl. pytest (dependency group "dev")
uv run pytest                 # Testsuite (synthetische Videos und Hupsignale)
uv run hupometer -c config/standort.example.toml show-config
```

Für Jupyter-Notebooks zusätzlich Kernel und matplotlib installieren:

```bash
uv sync --extra opencv --group notebook
```

`notebooks/labor.ipynb` führt durch die Teile des Pakets: Geometrie an einem
Foto, Bewegungserkennung und Erkennungsmodell an synthetischen Szenen, Webcam,
Hupenerkennung, Statistik. Eigene Werte (Kamera, Mikrofon, Foto, Pfad des
Modells) stehen in `notebooks/lokal.toml`, die nicht ins Repo kommt; das
Notebook beschreibt sie.

Ausgaben eines Notebooks können Kamerabilder enthalten und gehören nicht ins
Repo. Ein Git-Filter nimmt sie beim Commit heraus; die Datei behält sie.
Einmal je Klon einrichten:

```bash
git config filter.ohne-ausgaben.clean "python3 notebooks/ohne_ausgaben.py"
git config filter.ohne-ausgaben.smudge cat
git config filter.ohne-ausgaben.required true
```

Die Zeile mit `smudge` ist nötig: Mit `required` bricht `git checkout` sonst
bei jedem Notebook mit „smudge-Filter fehlgeschlagen“ ab. `cat` schreibt das
Notebook unverändert in den Ordner.

Ohne Filter vor jedem Commit in VS Code *Clear All Outputs*.
`tests/test_notebooks.py` lehnt ein Notebook mit Ausgaben ab.

## Offline-Abstimmung mit Aufnahmen

Für die Parameterabstimmung am PC kannst du einmalig eine kurze
Testaufnahme machen und danach löschen (siehe [Datenschutz durch Technik](../README.md#datenschutz-durch-technik)):

```bash
# auf dem Pi, 60 s Video bzw. Ton (ffmpeg ggf. mit 'sudo apt install ffmpeg'):
ffmpeg -f v4l2 -input_format yuyv422 -video_size 640x480 -framerate 15 -t 60 -i /dev/video0 test.mkv
arecord -D plughw:1,0 -f S16_LE -c 1 -r 16000 -d 60 test.wav

# am PC:
uv run hupometer -c standort.toml preview --video-file test.mkv   # Vorschau, Endlosschleife
uv run hupometer -c standort.toml run --video-file test.mkv --db /tmp/test.sqlite
uv run hupometer -c standort.toml mic-test --wav test.wav
uv run hupometer -c standort.toml report --db /tmp/test.sqlite -g interval
```

Bei Videodateien gelten die Zeitstempel der Datei. Geschwindigkeiten
stimmen also auch, wenn die Auswertung schneller als Echtzeit läuft.
`max_fps` wird ebenfalls nach Dateizeit angewendet, so lässt sich die
Bildrate des Pi 2 nachstellen.

## Projektstruktur

```
hupometer/
├── pyproject.toml              Paket, Abhängigkeiten, ruff/pytest
├── uv.lock                     Feste Versionen für die Entwicklung am PC
├── CLAUDE.md                   Regeln für KI-Agenten
├── STATUS.md                   Stand der Arbeit, nächste Schritte
├── .github/workflows/ci.yml    ruff und pytest (aktuell und Bookworm-Versionen)
├── docs/                       Anleitungen, siehe README
├── config/
│   └── standort.example.toml   Vorlage für Standortdateien
├── deploy/
│   ├── hupometer.service       systemd-Unit (gehärtet, ohne Netzwerk)
│   └── journald-volatile.conf  Logs nur im RAM
├── src/hupometer/
│   ├── default.toml            ALLE Parameter mit Standardwerten
│   ├── config.py               Laden, Mischen, Typprüfung, Plausibilität
│   ├── cli.py                  Befehle run/preview/mic-test/calibrate/check/model-download/report/show-config
│   ├── app.py                  Dauerbetrieb: Threads, Speichern, Signale
│   ├── events.py               Ereignistypen (nur Zahlen)
│   ├── timeutil.py             Intervallgrenzen in lokaler Zeit
│   ├── video/
│   │   ├── source.py           OpenCV/V4L2, Datei, picamera2
│   │   ├── detector.py         Vorverarbeitung, MOG2, Konturen, Randprüfung
│   │   ├── model.py            Erkennungsmodell YOLOX-nano (OpenCV DNN), Download
│   │   ├── tracker.py          Zuordnung mit Bewegungsvorhersage
│   │   ├── geometry.py         Linienkreuzung, Homographie
│   │   ├── night.py            Nachtmodus: Lichter, Umschalten, Doppelzählungen
│   │   ├── counter.py          Zählen, Tempo, Größe, Klasse
│   │   ├── pipeline.py         Ablauf, Bildratenbegrenzung, Wiederverbindung
│   │   └── overlay.py          Einblendungen der Vorschau
│   ├── calibrate/
│   │   ├── labels.py           Eingaben, Zuordnung zu Zählungen, Übereinstimmung
│   │   ├── replay.py           Rohdaten je Bild mitschreiben, Zählung nachspielen
│   │   ├── tune.py             Einstellungen suchen
│   │   ├── scale.py            Tempo-Maßstab aus Autolängen, Klassengrenzen
│   │   ├── report.py           Bericht, Vorschlag als TOML
│   │   ├── session.py          Ablauf, Bildpuffer im RAM, Rohdaten-Datei
│   │   └── web.py              Weboberfläche: Eingabe, Abspieler, Übernehmen, Klassengrenzen
│   ├── audio/
│   │   ├── source.py           arecord, WAV, Array
│   │   ├── horn.py             Spektralmerkmale, Grundgeräusch, Ereignislogik
│   │   └── pipeline.py         Ablauf, Wiederverbindung
│   ├── stats/
│   │   ├── aggregator.py       Intervall-Summen im RAM (thread-sicher)
│   │   ├── store.py            SQLite-Schema und Upserts
│   │   └── report.py           Gruppierung, V85, CSV, Terminaltabelle
│   └── tools/
│       ├── preview_server.py   Browser-Vorschau (MJPEG, Klick-Koordinaten)
│       ├── settings.py         Feld „Einstellungen“ für Vorschau und Kalibrierung
│       ├── site_file.py        Standortdatei ändern: geprüft, mit Verlauf
│       ├── mic_test.py         Pegel-/Merkmalsanzeige und Schwellenhinweise
│       └── check.py            Systemprüfung
└── tests/                      pytest, synthetische Szenen
```

## Erweitern

- **Neuer Parameter:** In `default.toml` mit Kommentar eintragen, Feld in der
  passenden Dataclass in `config.py` ergänzen, ggf. Prüfung in `validate()`.
  Fehlt einer der Schritte, schlägt das Laden mit klarer Meldung fehl.
  Der Kommentar direkt über dem Schlüssel ist im Feld „Einstellungen“ der
  Hilfetext. Eine feste Auswahl gehört zusätzlich in `CHOICES`, ein neuer
  Abschnitt mit deutscher Überschrift in `GROUPS` (beide in
  `tools/settings.py`).
- **Neue Bildquelle** (z. B. RTSP-Kamera mit eigenem Backend): Klasse von
  `VideoSource` ableiten, in `create_source()` eintragen.
- **Neue Audioquelle** (z. B. sounddevice): Klasse von `AudioSource` ableiten.
- **Andere Erkennung** (z. B. ein neuronales Netz auf einem Pi 5 mit
  AI-HAT): Vorbild ist `ModelDetector` in `video/model.py`, eingebunden in
  `VideoPipeline.process_frame()` über `video.detector.method`; den Namen
  für Meldungen und die Vorschau trägt `DETECTOR_METHODS` in `config.py`
  ein, `uses_model()` sagt, ob sie das Modell braucht. Tracker,
  Zählung, Tempo und Statistik bleiben unverändert, solange
  `Detection`-Objekte geliefert werden; `Detection.label` trägt eine Klasse
  aus `[video.classify]`.
- **Neue Ereignisart:** Dataclass in `events.py`, Behandlung in
  `Aggregator.add()`, Tabelle/Upsert in `store.py`.

Code-Stil: `uvx ruff check src tests` und `uvx ruff format src tests`.
