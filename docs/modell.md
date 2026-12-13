# Erkennungsmodell (Pi 4/5 oder PC)

Standard ist die Bewegungserkennung: Sie findet bei Tag alles, was sich vor
dem gelernten Hintergrund bewegt, und läuft auf dem Pi 2. Auf einem
schnelleren Rechner kann bei Tag stattdessen ein Erkennungsmodell die
Fahrzeuge finden: **YOLOX-nano** über OpenCV DNN.

Was sich damit ändert:

- Das Modell erkennt Fahrzeuge an ihrem Aussehen, nicht an der Bewegung.
- Es nennt den Typ: Auto, Bus, Lkw, Fahrrad, Motorrad. hupometer übernimmt
  für jede Spur die Klasse, die das Modell am häufigsten genannt hat. Bei
  Tag kommt die Klasse damit immer vom Modell, nicht aus den Größengrenzen
  in `[video.classify]`.
- Nachts zählt hupometer weiter an den Lichtern
  ([Nachtmodus](justage.md#nachtmodus)). Die Bewegungserkennung läuft dafür
  immer mit.
- Personen und andere Objekte zählt das Modell nicht.

Eine dritte Erkennung verbindet beide: Mit `method = "hybrid"` zählt die
Bewegungserkennung, und das Modell nennt nur den Typ. Ein bewegter Rahmen
bekommt den Typ des Modellrahmens, der sich mit ihm deckt: Die
Schnittfläche ist mindestens 30 % der Fläche, die beide zusammen bedecken,
oder der Modellrahmen liegt zu mindestens 70 % im bewegten Rahmen und hat
mindestens 15 % von dessen Fläche (zum Beispiel wenn ein Schatten den
bewegten Rahmen vergrößert, bis auf knapp das Siebenfache). Passen mehrere, zählt der
mit dem größten Anteil der Schnittfläche an der Fläche, die beide zusammen
bedecken. Ein
Radfahrer vor einem parkenden Auto bekommt so nicht dessen Typ, ein
vorbeifahrender Lkw nicht den eines kleinen parkenden Autos in seinem
Rahmen. Findet das
Modell dort nichts, bestimmen die Größengrenzen in `[video.classify]` die
Klasse. Ein parkendes Auto, das das Modell sieht, zählt nicht, denn es
bewegt sich nicht.

Welche Erkennung an deiner Straße am besten zählt, zeigen die
[Vorschau](#vergleich-in-der-vorschau) und die
[Kalibrierung](#vergleich-in-der-kalibrierung).

## Rechenzeit

`hupometer check` misst die Zeit je Bild auf deinem Rechner. Gemessen am
PC (AMD Ryzen 7 4750U, ein Bild 416 × 416):

| OpenCV | Zeit je Bild |
|---|---|
| 5.1 | 10,5 ms |
| 4.6 (Debian Bookworm) | 37 ms |

Auf einem Raspberry Pi ist das Modell noch nicht gemessen. Zum Vergleich:
Die Bewegungserkennung braucht auf einem aktuellen PC etwa 2 ms je Bild
([Leistung](grenzen.md#leistung-auf-dem-pi-2)). Ist das Modell langsamer
als `video.max_fps` erlaubt, warnt `hupometer check`, und die Bildrate sinkt.

## Einrichten

1. Modell laden. Der Befehl lädt die Datei von der Release-Seite von YOLOX
   und legt sie nur ab, wenn die SHA-256-Prüfsumme stimmt. Ziel ist
   `video.model.path` (Standard: `/var/lib/hupometer/yolox_nano.onnx`):

   ```bash
   sudo -u hupometer hupometer model-download
   ```

   Mit `--to DATEI` lädt er an einen anderen Ort und trägt den Pfad unter
   `[video.model]` in die Standortdatei ein (`-c` oder die übliche). Liegt
   die Datei dort schon mit richtiger Prüfsumme, lädt er nicht noch einmal;
   für eine zweite Standortdatei also einfach mit deren `-c` aufrufen. Zum
   Eintragen braucht er Schreibrechte im Ordner der Standortdatei; fehlen
   sie, zeigt er die Zeile zum Eintragen.

2. In der Standortdatei einschalten, im Feld „Einstellungen der
   Standortdatei“ von Vorschau oder Kalibrierung (Erkennung → `method`) oder
   von Hand:

   ```toml
   [video.detector]
   method = "model"     # oder "hybrid"
   ```

3. Prüfen: `hupometer check` zeigt unter „Erkennungsmodell“ Datei,
   Prüfsumme und Zeit je Bild.

Fehlt die Datei, startet hupometer nicht und nennt den Befehl
`hupometer model-download`. Nur `hupometer preview` läuft weiter, meldet
den Fehler und versucht es alle 5 Sekunden erneut: Du kannst das Modell
dann in einem zweiten Terminal laden.

## Einstellungen

Abschnitt `[video.model]`, alle Werte mit Kommentar in
`src/hupometer/default.toml`:

| Einstellung | Standard | Bedeutung |
|---|---|---|
| `path` | `/var/lib/hupometer/yolox_nano.onnx` | Modelldatei |
| `input_size` | 416 | Kantenlänge des Modellbilds in Pixeln, Vielfaches von 32 |
| `score_threshold` | 0,3 | Mindestsicherheit eines Rahmens (0–1) |
| `nms_threshold` | 0,45 | Überlappung, ab der zwei Rahmen als ein Fahrzeug gelten (0–1) |
| `car`, `bus`, `truck`, `bicycle`, `motorcycle` | `pkw`, `lkw_bus`, `lkw_bus`, `zweirad`, `zweirad` | Klasse aus `[video.classify]` für jeden Typ des Modells; leer = mit `model` nicht zählen, mit `hybrid` Klasse nach Größe |

Das Modell sieht das verkleinerte Bild (`video.process_width`, Standard
320 Pixel breit). hupometer passt es in das quadratische Modellbild ein, bei
320 Pixeln also vergrößert. Mit `process_width = 416` bekommt das Modell
mehr Bildpunkte; die Rechenzeit des Modells bleibt gleich, die der
Bewegungserkennung steigt.

Nur Rahmen, deren Mitte im Auswertebereich (`[video.roi]`) liegt, zählen.

## Vergleich in der Vorschau

In [`hupometer preview`](justage.md#vorschau-starten) schalten die Knöpfe
„Bewegung“, „Modell“ und „Bewegung + Modell“ die Erkennung um, ohne
Neustart; der gelernte Hintergrund bleibt. Das gilt nur in der Vorschau,
dauerhaft stellst du es im Feld „Einstellungen“ ein. Jede Erkennung zählt
für sich, solange sie eingeschaltet ist. Die Tabelle darunter zeigt je
Erkennung die Minuten, die Zählungen je Richtung und, ab einer Minute, die
Zählungen je Stunde. Vergleiche die Zahlen je Stunde: Jede Erkennung lief
zu einer anderen Zeit, also bei anderem Verkehr. Ändert sich die
Standortdatei, lädt die Vorschau neu, der Vergleich beginnt von vorn, und
es gilt wieder die Erkennung der Datei. Beginnt eine Videodatei (`--video`)
von vorn, beginnt auch der Vergleich neu; die gewählte Erkennung bleibt.
Wie gut eine Erkennung zählt, sagt erst der Vergleich mit deinen Eingaben
in der Kalibrierung.

## Vergleich in der Kalibrierung

Lässt sich die Modelldatei unter `video.model.path` laden und passen die
Klassen unter `[video.model]` zu `[video.classify]`, wertet
[`hupometer calibrate`](kalibrierung.md) die Bilder der Sitzung zusätzlich
mit den beiden anderen Erkennungen aus. Sonst nennt der Bericht den Grund. Der Bericht zeigt im Abschnitt
„Erkennung im Vergleich“ für jede Variante die Übereinstimmung mit deinen
Eingaben und bei Tag, wie oft der Typ stimmte. Eine andere Erkennung schlägt
hupometer nur vor, wenn sie besser zählt als die erneute Auswertung mit
unveränderten Einstellungen.

Eine erneute Auswertung mit dem Modell dauert so lange wie die Rechenzeit je
Bild mal die Zahl der Bilder: 15 Minuten bei 12 Bildern pro Sekunde sind
10 800 Bilder, bei 37 ms je Bild also fast 7 Minuten. Mit
`method = "motion"` läuft das Modell zweimal (Varianten „model“ und
„hybrid“). Mit `method = "model"` läuft es bei der Kontrolle, bei „hybrid“
und, wenn die Sitzung Nachtbilder hat, auch bei den beiden Varianten des
Hintergrundmodells, also zwei- oder viermal. Mit `method = "hybrid"` läuft
es bei der Kontrolle, bei den beiden Varianten des Hintergrundmodells und
bei „model“, also viermal. Solange die Auswertung läuft, bleiben die Bilder im
Arbeitsspeicher. `--quick` lässt alle erneuten Auswertungen weg.

Ist das Modell beim erneuten Auswerten langsamer, als die Bilder der
Aufnahme aufeinander folgten, sähe es im Betrieb weniger Bilder. Läuft die
Kalibrierung mit Bewegungserkennung und rechnet das Modell als Variante
(„model“ oder „hybrid“), prüft hupometer das ab 30 Bildern bei Tag laufend; liegt der Mittelwert
darüber, bricht es diese Auswertung ab, der Bericht nennt die Zeiten, und
hupometer schlägt das Modell nicht vor. Ein konfiguriertes Modell lief
schon bei der Aufnahme in seinem Takt; es wird nicht geprüft.

Das Modell zählt erst, wenn die Bewegungserkennung ihren Hintergrund
gelernt hat (`warmup_frames`: 100 Bilder, bei 12 Bildern pro Sekunde etwa
8 Sekunden nach dem Start). So beginnen
beide Erkennungen mit demselben Bild, und die Kalibrierung vergleicht sie
über dieselbe Zeit.

## Datenschutz

Das Modell sieht jedes Bild nur im Arbeitsspeicher, wie die
Bewegungserkennung, und gibt nur Rahmen und Typ zurück. Im Dauerbetrieb
speichert hupometer davon nur die Zählungen. Ausnahme wie bei der
Bewegungserkennung: Die Rohdaten der Kalibrierung enthalten je Bild die
Rahmen und Typen der erkannten Fahrzeuge
([Kalibrierung](kalibrierung.md#datenschutz)). Das Netz braucht hupometer nur für
`model-download`; der Dienst selbst läuft weiter ohne Netzwerk.

## Herkunft und Lizenz

YOLOX stammt von Megvii und steht unter der Apache-2.0-Lizenz
(<https://github.com/Megvii-BaseDetection/YOLOX>). Die Modelldatei liegt
nicht im Repository; `model-download` lädt `yolox_nano.onnx` aus dem Release
`0.1.1rc0` und prüft sie an ihrer SHA-256-Prüfsumme
(`src/hupometer/video/model.py`). Trainiert ist das Modell auf dem
COCO-Datensatz; hupometer nutzt davon nur die fünf Fahrzeugtypen.
