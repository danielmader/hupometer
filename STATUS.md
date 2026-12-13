# Stand

Stand: 2026-12-13

## Erledigt

- Erster Entwurf aus einer claude.ai-Sitzung übernommen und in `hupometer`
  umbenannt (Paket, Befehl, Dienst, Pfade `/etc/hupometer`,
  `/var/lib/hupometer`, Dienstbenutzer `hupometer`).
- README aufgeteilt: Überblick im README, Anleitungen in `docs/`.
- Lizenz (MIT), CHANGELOG, CI (ruff, pytest mit aktuellen Versionen und mit
  den Bookworm-Versionen), `uv.lock`.
- 249 Tests laufen am PC grün, mit Python 3.13 und mit Python 3.11,
  numpy 1.24.0, OpenCV 4.6.0.
- Auf GitHub als öffentliches Repo `danielmader/hupometer` (Daniel hat es am
  2026-12-12 veröffentlicht). Bis 0.2.0 Arbeit direkt auf `main`; seit
  dem Erkennungsmodell auf dem Zweig `testing` (Daniel, 2026-12-12).
  Releases mit Tag und GitHub-Release: 0.2.0 (2026-12-12), 0.3.0
  (2026-12-13, nach PR #1). PR #1 wurde per Squash gemergt; `testing`
  wurde danach auf `main` zurückgesetzt (Daniel, 2026-12-13).
  Künftige PRs werden durch Vorspulen von `main` gemergt, nicht per Knopf
  (`CLAUDE.md`, „Pull Requests mergen“).
  Regelsätze für `main` (2026-12-12): kein Force-Push, kein Löschen, für
  alle; Pull Request mit grüner CI (`lint`, `test`, `test-oldest`) und
  lineare Historie, Admins dürfen direkt pushen.
- Kamera gewählt: DICOTA D31841 (USB, mit Mikrofon; Daniel, 2026-12-11).
- Nachtmodus (`src/hupometer/video/night.py`): zählt an Scheinwerfern und
  Rücklichtern. Geprüft an zwei Nachtaufnahmen außerhalb des Repos
  (`TrafficCounting/aufnahmen/nacht-2026-12-11-1928.mkv` und `-1948.mkv`,
  Daniel behält sie bis auf Weiteres für Tests): 6 von 6 bzw. 20 Zählungen
  bei etwa 19 Verkehrsteilnehmern; ohne Nachtmodus 16 bzw. 39.
- Kalibrierung `hupometer calibrate` (`src/hupometer/calibrate/`,
  `docs/kalibrierung.md`): Eingabe im Browser, Vergleich, Suche der
  Einstellungen, Tempo-Maßstab aus Autolängen, Klassengrenzen. Geprüft an
  synthetischen Szenen (Tests) und an den Nachtaufnahmen mit Eingaben aus
  einem Skript: 19:28 mit den 6 geprüften Fahrzeugen 100 %; 20:28 (15 min)
  ergab einen Maßstab von 17,9 px/m, passend zur Handschätzung von etwa
  16 px/m. Ein Review mit frischem Kontext fand 12 Punkte (u. a. Absturz
  bei schräger Straße, Datenverlust bei Fehlern in der Auswertung, Bilder
  nach Strg+C); alle behoben, je mit Test. Ein zweites Review der
  Korrekturen fand 5 weitere kleine Punkte; ebenfalls behoben.
- `hupometer calibrate --data a --data b` wertet mehrere gespeicherte
  Sitzungen gemeinsam aus (Tag und Nacht), mit Bericht je Sitzung und
  gesamt. Tag und Nacht zusammen nur an synthetischen Szenen geprüft; an
  echten Rohdaten nur Nachtsitzungen (19:28 und 20:28), weil es noch keine
  Tagaufnahme gibt.
- Zuschnitt `[video.crop]` (Daniel, 2026-12-12: Balken je Seite in der
  Konfiguration, Koordinaten bleiben aufs ganze Kamerabild bezogen). Am PC
  braucht ein Bild mit 40 % Zuschnitt 2,0 statt 3,2 ms für Verkleinern und
  Hintergrundmodell.
- Vorschau schreibt geklickte Punkte per Knopf in die Standortdatei
  (Daniel, 2026-12-12). Am PC über HTTP gegen `standort-test.toml` geprüft;
  die Vorschau lud die Datei danach neu.
- Abspieler der Kalibrierung (Daniel, 2026-12-12: ein Ablauf, Bilder höchstens
  12 h nach der Aufnahme, im Abspieler nur Bild und Linie). Am PC mit einer
  synthetischen Videodatei und einem Headless-Chromium durchgespielt:
  abspielen, 2×, vorspulen, Eingabe nachtragen, löschen, auswerten.
  Eingaben live und im Abspieler teilen sich eine Reaktionszeit; ob das bei
  echten Eingaben reicht, ist offen. Ein Review mit frischem Kontext fand 8
  Punkte (u. a. Abruf der Bilder durch fremde Webseiten per DNS-Rebinding,
  Seite blieb nach einem Netzfehler stehen); alle behoben. Offen bleibt:
  Jeder im selben Netz kann die Seite öffnen, solange `calibrate` läuft
  (in `docs/kalibrierung.md` beschrieben, mit SSH-Tunnel als Ausweg; Daniel,
  2026-12-12: der Hinweis reicht). Ein zweites Review fand u. a., dass ein
  Klick ohne Punkte den Auswertebereich der Standortdatei leerte; behoben.
- Erste Kalibrierung mit Eingaben an der DICOTA (2026-12-12 14:06, Tag,
  2,2 min, 27 Eingaben, `TrafficCounting/test-daten/kalibrierung-2026-12-12-1406.txt`):
  Übereinstimmung 71 %, mit den vorgeschlagenen Einstellungen 77 %. Nach
  rechts zählte hupometer nur 6 von 12 eingegebenen Fahrzeugen (darunter
  4 Fahrräder). Die Sitzung ist für Aussagen zu kurz.
- 15-Minuten-Kalibrierung an der DICOTA (2026-12-12 15:25, Tag, 100
  Eingaben, Daniel im Abspieler): Übereinstimmung 81 %, mit den
  Vorschlägen 84 %; „Typ richtig bei Tag“ nur 18 von 80 mit den
  Standard-Größenklassen. Der Bericht der Sitzung selbst
  (`TrafficCounting/test-daten/kalibrierung-2026-12-12-1525.txt`) ist
  unvollständig: Die laufende Sitzung las die schon geänderte
  `default.toml` mit `[video.model]` neu, und jede abgeänderte Einstellung
  scheiterte an „Unbekannter Schlüssel“. Behoben (Standardwerte werden nur
  einmal gelesen). Die Rohdaten sind mit `calibrate --data` neu
  ausgewertet (`kalibrierung-2026-12-12-1719.txt`); die erneute Auswertung
  der Bilder fehlt, die Bilder waren schon gelöscht.
- Neue Tastenbelegung (Daniel, 2026-12-12): Zeigefinger auf Auto, Ziffern-
  oder Grundreihe, siehe `docs/kalibrierung.md`.
- Erster Test mit der DICOTA am PC (2026-12-12, Tag, Standortdatei
  `TrafficCounting/standort-test.toml`): 15 min Kalibrierung lief, aber ohne
  Eingaben; hupometer zählte 63 nach rechts, 50 nach links.
- Doppelzählung in Gegenrichtung behoben (Nachtaufnahme 20:28, 83 s und
  183 s): Der Mittelpunkt einer Spur sprang zwischen einem Licht und der
  ganzen Lichtgruppe zurück über die Zähllinie. Jetzt zählt die erste
  Überquerung in Fahrtrichtung. 20:28 hat damit 51 statt 53 Zählungen, und
  bei 478 s stimmt die Richtung jetzt (vorher „nach rechts“, das Auto fuhr
  nach links); 19:28 und 19:48 unverändert.
- Erkennungsmodell YOLOX-nano (`src/hupometer/video/model.py`,
  `docs/modell.md`; Daniel, 2026-12-12: YOLOX-nano, Download mit
  Prüfsumme, nachts Lichter wie bisher, automatischer Vergleich in der
  Kalibrierung). Geprüft: Dekodierung am Beispielbild von YOLOX mit
  OpenCV 4.6 und 5.1 gleich (Auto und Fahrrad an den Stellen der
  YOLOX-Demo); `hupometer run` mit dem echten Modell an einem synthetischen
  Video, in dem das Auto aus diesem Bild zweimal durchs Bild fährt: 2
  Zählungen, je Richtung eine. Zeit je Bild am PC (Ryzen 7 4750U): 10,5 ms
  mit OpenCV 5.1, 37 ms mit 4.6.
- Standortdatei im Browser (Daniel, 2026-12-13: befüllen und zurücksetzen
  ohne Editor, Erkennung umschalten): Feld „Einstellungen“ in Vorschau und
  Kalibrierung (`tools/settings.py`), jeder Wert aus `default.toml` mit
  seinem Kommentar als Hilfe; ändern, Standard, Verlauf der letzten 30
  Fassungen, alles zurücksetzen außer Ort, Kamera, Mikrofon, Datenbank,
  Modelldatei (`tools/site_file.py`). Der Bericht der Kalibrierung übernimmt angehakte
  Änderungen und Klassengrenzen, die man an den Größen der eingegebenen
  Fahrzeuge zieht; `calibrate --data` öffnet dieselbe Seite. Klassengrenzen
  misst hupometer jetzt mit den bisherigen Einstellungen. An der Sitzung vom
  2026-12-12 15:25 (`--data`; Daniel, 2026-12-13: die Kamera steht seitdem
  vermutlich anders, die Daten passen nicht mehr zur jetzigen Ansicht): Vorschlag `zweirad` bis 1,9 m, `pkw` bis
  8,9 m, Typ richtig bei 78 von 80 Fahrzeugen (mit den bisherigen Grenzen 18);
  die Warnung nennt Fahrräder 1 statt 3. Seiten mit Firefox headless
  angesehen; Ziehen der Grenzen und Klicks nicht automatisch geprüft.
  Vier Reviews mit frischem Kontext, alle Punkte behoben (u. a. Verlauf
  übersteht Stromausfall und zurückgestellte Uhr, fsync vor dem Ersetzen).
  Die Änderungen am Skript des Felds danach (offene Eingaben, Enter,
  Scrollen) sind nicht im Browser angesehen.
- Notebook `notebooks/labor.ipynb` (Daniel, 2026-12-12: die beiden Notebooks
  außerhalb des Repos, `playground.ipynb` und `howto-tflite.ipynb`, mit dem
  Modell zusammenführen und ins Repo nehmen). Das TFLite-Howto ist durch
  YOLOX über hupometer ersetzt. Die beiden alten Notebooks liegen seit
  2026-12-13 in `../archiv/` (Daniel). Am PC ohne die Zellen mit Tag `hardware`
  mit nbclient ausgeführt, einmal mit dem Beispielbild von YOLOX und einmal
  mit Daniels Foto: In der Szene mit 3 Autos, einem gelben Fußgänger und
  einem Schatten zählte die Bewegungserkennung 4 (den Fußgänger mit), das
  Modell 3. Die Zellen für Webcam und Mikrofon sind aus dem alten Notebook
  übernommen und in der neuen Fassung nicht ausgeführt. Ausgaben hält der
  Git-Filter `ohne-ausgaben` aus den Commits (`notebooks/ohne_ausgaben.py`);
  in Daniels Klon ist er eingerichtet (2026-12-12).
- 15-Minuten-Auswertung als Video: `TrafficCounting/aufnahmen/auswertung-2026-12-11-2028.mp4`
  (Werkzeug außerhalb des Repos; 53 Zählungen, Stichprobe stimmig).

- Grobe Tempo-Kalibrierung (ohne vermessene Punkte): Das Raster lag auf
  Höhe der Karosserie (Mitte der Rahmen), gemessen wurde die Länge aber an
  der Unterkante; jetzt beides an der Unterkante (Daniel sah es am
  2026-12-13 im Preview). In einer Testszene mit zwei Spuren maß ein Auto
  auf der fernen Spur vorher 3,9 statt 4,5 m.
- Dritte Erkennung `hybrid` (Bewegung zählt, Modell nennt den Typ) und
  Umschalten der Erkennung in der Vorschau ohne Neustart, mit Zählungen je
  Erkennung und Stunde (Daniel, 2026-12-13: Umschalter statt dreier
  Erkennungen nebeneinander). Die Kalibrierung vergleicht alle drei. Nur
  mit synthetischen Bildern und einem Ersatz für das Modell getestet; die
  Seite der Vorschau nicht im Browser angesehen.
- Anleitung zur Tempo-Kalibrierung in `docs/justage.md` mit Skizze
  überarbeitet (Daniel, 2026-12-13: Raster aus der groben Kalibrierung sah
  falsch aus). Daniel hat Punkte an drei Parkbuchten geschätzt
  (L = 7,5 m, B = 6 m); ob das Tempo damit stimmt, zeigt erst eine
  Testfahrt oder eine Kalibrierung mit Eingaben.

## Offen

- Das Erkennungsmodell ist nie an einer echten Straße gelaufen und auf
  keinem Raspberry Pi gemessen. Ob es besser zählt als die
  Bewegungserkennung, zeigt erst eine Kalibrierung mit Eingaben bei Tag.
- Auf dem Pi 2 sind Speicherbedarf (15 min etwa 170 MB Bildpuffer, am PC
  gemessen; Obergrenze 400 MB) und Dauer der Auswertung nicht gemessen.
- Nie auf einem echten Raspberry Pi 2 mit Kamera und Mikrofon gelaufen. Die
  Bildrate von 10–15 fps ist hochgerechnet, nicht gemessen.
- Nachtmodus nicht geprüft bei Regen (Spiegelungen auf nasser Fahrbahn) und
  in der Dämmerung (Umschaltschwellen `enter_below`/`leave_above` sind
  geschätzt, nicht an einer Aufnahme über den Sonnenuntergang gemessen).
- Fahrräder am Fenster: Von 18 markierten Fahrrädern der Kalibrierung vom
  2026-12-12 15:25 (alte Kameraansicht) zählte hupometer mit `min_area_px = 150` nur 3 (194–242 px
  Fläche), mit dem Vorschlag 300 nur 1. Ursache nicht untersucht.
- Bild in `docs/kalibrierung.md` (`docs/bilder/kalibrierung-bericht.png`)
  zeigt den Bericht ohne Übernehmen und Klassengrenzen.

## Nächste Schritte

1. Daniel kalibriert bei Tag mit Eingaben (auch Fahrräder) und übernimmt
   Vorschlag und Klassengrenzen im Browser; der Bericht vergleicht dabei
   Bewegung und Modell.
2. Daniel probiert in der Vorschau die drei Erkennungen an seiner Straße
   aus, je mindestens 10–15 Minuten (bei wenigen Fahrzeugen in 2 Minuten
   ist der Zufall zu groß), und kalibriert mit Eingaben, damit der Bericht
   sie mit Zahlen vergleicht.
3. Daniel prüft das Raster mit seinen geschätzten Tempo-Punkten (ein Auto
   sollte etwa 4–5 Kästchen lang sein) und vergleicht das Tempo mit einer
   Testfahrt (`docs/justage.md`, „Geschwindigkeit kalibrieren“).
4. Auf dem Pi installieren, `hupometer check` und `hupometer preview`
   ausführen, echte Bildrate messen.
