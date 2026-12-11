# Kalibrierung mit Eingaben

Jeder Standort ist anders: Abstand, Winkel, Beleuchtung, Verkehr. Bei der
Kalibrierung sagst du hupometer 10 bis 15 Minuten lang, welche Fahrzeuge
wirklich vorbeifahren. hupometer vergleicht das mit seinen eigenen
Zählungen und schlägt bessere Einstellungen vor.

Vorher brauchst du die Grundeinrichtung aus der [Justage](justage.md):
Auswertebereich und Zähllinie.

## Ablauf

1. Den Dienst stoppen, denn Dienst und Kalibrierung brauchen beide die Kamera:

   ```bash
   sudo systemctl stop hupometer
   hupometer calibrate --minutes 15 --out ~/kalibrierung
   ```

2. Im Browser `http://<IP-des-Pi>:8080/` öffnen, am PC oder am Handy.
3. Warten, bis oben „Läuft“ steht. Vorher lernt hupometer den Hintergrund.
4. Jedes Fahrzeug eingeben, **wenn es die rote Zähllinie überquert**:

   | Richtung 0 (Pfeil im Kopf der linken Spalte) | Richtung 1 (rechte Spalte) |
   |---|---|
   | `1` Auto | `0` Auto |
   | `2` Rad | `9` Rad |
   | `3` Lkw/Bus | `8` Lkw/Bus |
   | `4` Motorrad | `7` Motorrad |

   Am PC mit den Zifferntasten, am Handy mit den Knöpfen.
   `Rücktaste` bzw. „Letzte Eingabe zurück“ löscht die letzte Eingabe.
   Fußgänger gibst du nicht ein. Zählt hupometer einen Fußgänger mit,
   erscheint er im Bericht als zusätzliche Zählung.
5. Nach der eingestellten Zeit oder mit „Fertig“ wertet hupometer aus. Der
   Bericht erscheint im Browser und im Terminal.
6. Den Vorschlag (`kalibrierung-….toml`) prüfen und die Werte in die
   Standortdatei übernehmen. Dann den Dienst wieder starten.

Eine kleine Verzögerung beim Drücken ist kein Problem: hupometer misst
deine typische Reaktionszeit und rechnet sie heraus. Wichtig ist nur, dass
jedes Fahrzeug genau eine Eingabe bekommt. Verglichen wird nur die Zeit
von der ersten bis zur letzten Eingabe; was hupometer davor oder danach
zählt, gilt nicht als Fehler.

## Was hupometer daraus macht

- **Vergleich:** Je Richtung zeigt der Bericht Eingaben, Zählungen,
  Treffer, verpasste Fahrzeuge und zusätzliche Zählungen. Die
  Übereinstimmung (F1) ist 100 %, wenn jedes Fahrzeug genau einmal gezählt
  wurde und nichts dazu kam.
- **Einstellungen suchen:** hupometer spielt die Zählung mit anderen Werten
  nach und behält einen Wert nur, wenn er mehr Fahrzeuge richtig trifft.
  Durchprobiert werden Mindestfläche, Tracker, Mindestlänge einer Spur und
  nachts Lichtschwelle, Lichtgröße, Gruppierung und `vehicle_length_px`.
  Außerdem wertet es die Bilder mit einem empfindlicheren und einem
  unempfindlicheren Hintergrundmodell (`var_threshold`) erneut aus, dazu
  einmal mit unveränderten Einstellungen als Kontrolle. Ein anderes
  Hintergrundmodell schlägt hupometer nur vor, wenn es besser zählt als
  diese Kontrolle. Mit `--quick` entfällt das, und die Auswertung ist
  schneller fertig.
- **Tempo-Maßstab:** Aus der Länge der Fahrzeuge, die du als Auto
  eingegeben hast, ergibt sich der Maßstab im Bild. Angenommen wird, dass
  ein Auto im Mittel 4,5 m lang ist (nachts 4,2 m von Scheinwerfer bis
  Rücklicht). Ohne vermessene Punkte schlägt hupometer so eine grobe
  Tempo-Kalibrierung vor; mit vermessenen Punkten prüft es sie und schlägt
  eine Korrektur vor, wenn die Autos mehr als 10 % zu lang oder zu kurz
  wirken. Nötig sind mindestens 5 Autos. Genauer bleiben vermessene Punkte
  ([Geschwindigkeit kalibrieren](justage.md#geschwindigkeit-kalibrieren)).
- **Klassengrenzen:** Bei Tag legt hupometer die Grenzen zwischen `zweirad`
  (Rad, Motorrad), `pkw` (Auto) und `lkw_bus` dorthin, wo sich deine
  Eingaben am besten trennen. Nötig sind je mindestens 3 Fahrzeuge, und die
  Typen müssen sich nach Größe trennen lassen. Nachts gibt es keine Klassen.

Bei wenigen Fahrzeugen ist der Vorschlag nur so gut wie die Stichprobe. Am
besten kalibrierst du zu einer Zeit mit regem Verkehr, und einmal bei Tag
und einmal bei Nacht.

## Dateien

`--out` bestimmt den Ordner (Standard: der aktuelle Ordner):

| Datei | Inhalt |
|---|---|
| `kalibrierung-JJJJ-MM-TT-HHMM.txt` | Bericht |
| `kalibrierung-JJJJ-MM-TT-HHMM.toml` | Vorschlag für die Standortdatei, mit den bisherigen Werten als Kommentar |
| `kalibrierung-JJJJ-MM-TT-HHMM-daten.json.gz` | Eingaben und erkannte Rahmen je Bild, nur Zahlen |

Die Abschnitte im Vorschlag (etwa `[video.tracker]`) gibt es in der
Standortdatei oft schon. Dann die Werte in den vorhandenen Abschnitt
übernehmen; ein Abschnitt darf in einer TOML-Datei nur einmal vorkommen.

Mit den Rohdaten lässt sich die Auswertung später wiederholen, auch am PC
und ohne Kamera:

```bash
hupometer calibrate --data kalibrierung-2026-12-11-2135-daten.json.gz --out .
```

Dabei schreibt hupometer nur Bericht und Vorschlag; die Rohdaten gibt es
ja schon.

### Tag und Nacht gemeinsam

Manche Einstellungen gelten nur bei Tag (`min_area_px`, Klassengrenzen),
manche nur bei Nacht (`[video.night]`). Tracker und Tempo-Maßstab gelten
für beide. Kalibrierst du einmal bei Tag und einmal bei Nacht, kann die
zweite Sitzung diese gemeinsamen Werte nur für ihr eigenes Licht
abstimmen. Deshalb danach beide Rohdaten zusammen auswerten:

```bash
# Tag um 14 Uhr, Nacht um 21:30 Uhr
hupometer calibrate --data kalibrierung-2026-12-12-1400-daten.json.gz \
                    --data kalibrierung-2026-12-12-2130-daten.json.gz --out .
```

hupometer sucht dann Einstellungen, die alle Eingaben zusammen am besten
treffen, jede Sitzung mit ihrer eigenen Reaktionszeit. Der Bericht zeigt
den Vergleich je Sitzung und für alle zusammen.

- Ausgangspunkt und Vergleich „vorher“ sind die Einstellungen der zuletzt
  angegebenen Datei. Gib die neueste Sitzung zuletzt an: Sie enthält, was
  du aus früheren Vorschlägen schon übernommen hast. Wurden die Sitzungen
  mit verschiedenen Werten aufgenommen, zählt der Bericht sie auf.
- Das Hintergrundmodell (`var_threshold`) stimmt nur die Live-Sitzung ab,
  weil dafür die Bilder nötig sind.
- Die Sitzungen müssen dieselbe Bildgröße, denselben Auswertebereich,
  dieselbe Zähllinie und dieselbe Drehung und Spiegelung haben; sonst
  bricht hupometer mit einer Meldung ab.
- Eine Sitzung ohne Eingaben wird nicht abgestimmt.

## Datenschutz

Während der Kalibrierung hält hupometer die Bilder der Sitzung (320 px
breit, JPEG) im Arbeitsspeicher, damit es sie mit anderen Einstellungen
erneut auswerten kann. Sie werden nie auf einen Datenträger geschrieben und
nach der Auswertung gelöscht, spätestens beim Beenden des Programms. Bei
15 Minuten sind das etwa 170 MB (gemessen an einer Nachtaufnahme). Die
Aufnahme dauert deshalb höchstens 30 Minuten, und der Puffer fasst
höchstens 400 MB; ist er voll, endet die Aufnahme früher, und der Bericht
sagt das. Die Bilder bleiben also höchstens 30 Minuten plus die Dauer der
Auswertung im Arbeitsspeicher.

Gespeichert werden nur Zahlen. Die Rohdaten enthalten aber je Bild die
Rahmen der erkannten Objekte (Lage und Größe im Bild). Daraus lassen sich
die Wege der Verkehrsteilnehmer durch das Bild nachzeichnen, auch die von
Fußgängern. Gib die Datei deshalb nicht weiter und lösche sie, wenn du sie
nicht mehr brauchst.

Das Kamerabild im Browser entsteht nur, solange eine Seite es anzeigt.
Eingaben von fremden Webseiten nimmt hupometer nicht an.
