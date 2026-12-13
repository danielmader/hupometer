# hupometer – Regeln für Agenten

Verkehrs- und Hupzähler für den Raspberry Pi 2. Überblick: `README.md`,
Aufbau des Codes und Erweiterungspunkte: `docs/entwicklung.md`.

## Datenschutz ist die Kernzusage

Nur Zahlen verlassen den Arbeitsspeicher. Bilder und Tonsamples werden im RAM
ausgewertet und verworfen; Datenbank, Log und Ereignisse (`events.py`)
enthalten nur Zählungen, Messwerte und Summen. Einzige Stelle, an der Bilder
das Programm verlassen: der Live-Stream von `preview` und `calibrate` und der
Abspieler von `calibrate` an den Browser, ohne Speichern. Einzige Stelle, an
der Bilder länger im RAM bleiben: der Bildpuffer von `calibrate`
(`calibrate/session.py`: höchstens 30 Minuten Aufnahme, danach für den
Abspieler höchstens 12 Stunden bis zur Auswertung, die ihn löscht; Daniel,
2026-12-11 und 2026-12-12).
Die Rohdaten von `calibrate` sind Zahlen, enthalten aber je Bild die Rahmen
der Objekte, also Wege von Personen; `README.md` sagt das. Prüfe jede Änderung an
Video, Audio, Log und Speicher gegen diese Zusage; `README.md`, Abschnitt
"Datenschutz durch Technik", beschreibt sie öffentlich.

## Laufzeitumgebung Pi 2 (armv7l, 32 Bit)

Auf dem Pi kommen numpy und OpenCV aus apt, das Paket selbst wird mit
`--no-deps` installiert. Am PC fällt nicht auf, wenn das bricht. Deshalb:

- Eine neue Laufzeitabhängigkeit braucht ein Debian-Paket `python3-…` in
  Bookworm und Trixie und gehört in die apt-Zeile von `docs/installation.md`.
- Die unteren Versionsgrenzen in `pyproject.toml` bleiben auf dem Stand von
  Bookworm (Python 3.11, numpy 1.24, OpenCV 4.6). Der CI-Job `test-oldest`
  testet genau diese Grenzen.
- Rechenzeit zählt: Der Pi 2 schafft geschätzt 10–15 Bilder pro Sekunde.
- Das Erkennungsmodell (`video/model.py`, `video.detector.method = "model"`
  oder `"hybrid"`) ist für Pi 4/5 und PC. Standard bleibt `"motion"`, das auf
  dem Pi 2 läuft (Daniel, 2026-12-12; `"hybrid"` ergänzt 2026-12-13).

## Sprache

Doku, Kommentare, Docstrings und Programmausgaben auf Deutsch.
Commit-Nachrichten auf Englisch.

## Vor jedem Commit

Dieselben Prüfungen wie `.github/workflows/ci.yml`. Neue Funktionen und
Korrekturen bekommen einen Eintrag in `CHANGELOG.md` unter `[Unreleased]`.
Den Stand der Arbeit hält `STATUS.md`.

## Pull Requests mergen

`main` verlangt eine lineare Historie (Regelsatz auf GitHub). Squash- und
Rebase-Merge auf GitHub schreiben neue Commits; danach passt `testing` nicht
mehr zu `main` und muss per Force-Push nachgezogen werden. Deshalb: Gibt
Daniel einen PR `testing` → `main` frei (grüne CI, kein Entwurf), schiebt
die Sitzung `main` nur vor: `git push origin testing:main` (Admins dürfen
direkt pushen). Dann ist `testing` ohne Nacharbeit gleich `main`, und die
Signaturen bleiben (Daniel, 2026-12-13). Ob GitHub den PR dabei selbst als
gemergt markiert, ist noch nicht beobachtet: danach mit `gh pr view` prüfen
und das Ergebnis hier eintragen.

Hat Daniel doch per Knopf gemergt, setzt die Sitzung `testing` ohne
Rückfrage auf `main` zurück und pusht mit `--force-with-lease` (Daniel,
2026-12-13). Vorher zeigt `git diff origin/main origin/testing` nichts;
sonst fehlt `main` etwas von `testing`, und die Sitzung fragt Daniel.
