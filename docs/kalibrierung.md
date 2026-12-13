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
   Eingaben aus dieser Zeit, auch im Abspieler, zählen nicht.
4. Jedes Fahrzeug eingeben, **wenn es die rote Zähllinie überquert**:

   | Richtung 0 (linke Hand, linke Spalte) | Richtung 1 (rechte Hand, rechte Spalte) |
   |---|---|
   | `4` oder `F` Auto | `7` oder `J` Auto |
   | `3` oder `D` Lkw, Bus, Fahrzeug mit Anhänger | `8` oder `K` Lkw, Bus, Fahrzeug mit Anhänger |
   | `2` oder `S` Fahrrad | `9` oder `L` Fahrrad |
   | `1` oder `A` Motorrad | `0` oder `Ö` Motorrad |

   Die Zeigefinger liegen auf Auto, die anderen Typen folgen nach außen.
   Am PC mit der Ziffernreihe oder der Grundreihe, am Handy mit den Knöpfen.
   Den Pfeil der Richtung zeigt der Kopf jeder Spalte.
   `Rücktaste` bzw. „Letzte Eingabe zurück“ löscht die letzte Eingabe.
   Fußgänger gibst du nicht ein. Zählt hupometer einen Fußgänger mit,
   erscheint er im Bericht als zusätzliche Zählung.
   Du musst nicht live eingeben: Verpasstes trägst du danach im Abspieler
   nach (Schritt 5).

   ![Eingabe während der Aufnahme an einer synthetischen Testszene](bilder/kalibrierung-eingabe.png)
5. Nach der eingestellten Zeit oder mit „Aufnahme beenden“ zeigt die Seite
   den **Abspieler**: die Aufnahme mit Auswertebereich und Zähllinie, ohne
   Erkennung. Unter dem Bild markiert die Leiste deine Eingaben.

   | Taste | Wirkung |
   |---|---|
   | Leertaste | abspielen / anhalten |
   | `←` `→` | 5 s zurück / vor |
   | Tasten wie oben | Eingabe zum gezeigten Bild |
   | `Rücktaste` | die Eingabe löschen, die dem gezeigten Bild am nächsten liegt (höchstens 2 s entfernt) |

   Tempo ½×, 1× oder 2× wählst du mit den Knöpfen; ✕ in der Liste löscht
   eine Eingabe. Drücke wie live, wenn ein Fahrzeug die Linie überquert:
   hupometer rechnet für alle Eingaben einer Sitzung mit einer gemeinsamen
   Reaktionszeit.

   ![Abspieler nach der Aufnahme: Bild mit Auswertebereich und Zähllinie, darunter die Eingaben als Marken](bilder/kalibrierung-abspieler.png)
6. „Auswerten“ startet die Auswertung; danach sind die Bilder gelöscht. Der
   Bericht erscheint im Browser und im Terminal. Startet niemand die
   Auswertung, löscht hupometer die Bilder nach 12 Stunden und wertet nur
   die Eingaben und Live-Daten aus; die Seite nennt die Uhrzeit. `Strg+C`
   im Terminal wertet sofort aus, ohne Abspieler.

   ![Bericht im Browser nach der Auswertung](bilder/kalibrierung-bericht.png)
7. Unter dem Bericht in die Standortdatei übernehmen:
   - Jede vorgeschlagene Änderung steht mit „bisher“, „neu“ und einem
     Häkchen da. Was du nicht willst, wählst du ab; dann „Angehakte
     übernehmen“.
   - Darunter die **Klassengrenzen**: ein Punkt je eingegebenem Fahrzeug,
     das hupometer bei Tag gezählt hat, nach Typ in Zeilen und nach Größe
     von links nach rechts. Die beiden Linien trennen Zweirad, Pkw und
     Lkw/Bus. Ziehe sie oder tippe die Zahlen ein; die Tabelle darunter
     zeigt sofort, wie viele Fahrzeuge je Typ richtig lägen. Dann
     „Klassengrenzen übernehmen“.
   - Ganz unten das Feld **Einstellungen der Standortdatei** wie in der
     [Vorschau](justage.md#vorschau-starten).

   hupometer prüft die Datei vor dem Schreiben wie beim Start und hebt die
   bisherige Fassung auf („Verlauf und Zurücksetzen“). Dafür braucht
   `calibrate` die Standortdatei (`-c` oder `/etc/hupometer/standort.toml`)
   und Schreibrecht auf sie und ihren Ordner. Dann den Dienst wieder
   starten.

Eine kleine Verzögerung beim Drücken ist kein Problem: hupometer misst
deine typische Reaktionszeit und rechnet sie heraus. Wichtig ist nur, dass
jedes Fahrzeug genau eine Eingabe bekommt. Verglichen wird nur die Zeit
von der ersten bis zur letzten Eingabe; was hupometer davor oder danach
zählt, gilt nicht als Fehler.

## Was hupometer daraus macht

- **Vergleich:** Je Richtung zeigt der Bericht Eingaben, Zählungen,
  Treffer, verpasste Fahrzeuge und zusätzliche Zählungen. Die
  Übereinstimmung (F1) ist 100 %, wenn jedes Fahrzeug genau einmal gezählt
  wurde und nichts dazu kam. „Typ richtig bei Tag“ zählt die Treffer, bei
  denen die Klasse von hupometer zu deinem Typ passt (Auto `pkw`,
  Lkw/Bus/Anhänger `lkw_bus`, Fahrrad und Motorrad `zweirad`).
- **Einstellungen suchen:** hupometer spielt die Zählung mit anderen Werten
  nach und behält einen Wert nur, wenn er mehr Fahrzeuge richtig trifft.
  Durchprobiert werden Mindestfläche (nur bei Bewegungserkennung), Tracker,
  Mindestlänge einer Spur und nachts Lichtschwelle, Lichtgröße, Gruppierung
  und `vehicle_length_px`.
  Außerdem wertet es die Bilder mit einem empfindlicheren und einem
  unempfindlicheren Hintergrundmodell (`var_threshold`) erneut aus (mit
  `method = "model"` nur, wenn die Sitzung Nachtbilder hat), dazu einmal mit
  unveränderten Einstellungen als Kontrolle. Ein anderes
  Hintergrundmodell schlägt hupometer nur vor, wenn es besser zählt als
  diese Kontrolle. Liegt das [Erkennungsmodell](modell.md) bereit, wertet
  hupometer die Bilder auch mit den beiden anderen Erkennungen aus
  (Bewegung, Modell, Bewegung + Modell) und zeigt den Vergleich im Abschnitt „Erkennung im
  Vergleich“. Mit `--quick` entfällt das, und die Auswertung ist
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
  (Fahrrad, Motorrad), `pkw` (Auto) und `lkw_bus` dorthin, wo sich deine
  Eingaben am besten trennen. Nötig sind je mindestens 3 Fahrzeuge, und die
  Typen müssen sich nach Größe trennen lassen. Nachts gibt es keine Klassen.
  Die Größen misst hupometer mit deinen bisherigen Einstellungen (und dem
  vorgeschlagenen Tempo-Maßstab): Erhöht der Vorschlag `min_area_px`, fielen
  sonst kleine Fahrzeuge wie Fahrräder heraus. Erkennt hupometer einen Typ
  mit den vorgeschlagenen Einstellungen höchstens halb so oft wie vorher,
  warnt der Bericht; dann die betreffende Änderung abwählen.
  Mit `method = "model"` ([Erkennungsmodell](modell.md)) kommt der Typ bei
  Tag vom Modell; dann schlägt hupometer keine Grenzen vor. Mit `"hybrid"`
  gelten die Grenzen für Fahrzeuge, denen das Modell keinen Typ gibt.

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

Überträgst du den Vorschlag von Hand: Die Abschnitte (etwa
`[video.tracker]`) gibt es in der Standortdatei oft schon. Dann die Werte in
den vorhandenen Abschnitt übernehmen; ein Abschnitt darf in einer TOML-Datei
nur einmal vorkommen.

Mit den Rohdaten lässt sich die Auswertung später wiederholen, auch am PC
und ohne Kamera:

```bash
hupometer calibrate --data kalibrierung-2026-12-11-2135-daten.json.gz --out .
```

Dabei schreibt hupometer nur Bericht und Vorschlag; die Rohdaten gibt es
ja schon. Danach öffnet es dieselbe Seite wie nach einer Live-Sitzung, mit
Bericht, Übernehmen, Klassengrenzen und Einstellungen (`--host`, `--port`
wie sonst; beenden mit Strg+C). `--no-web` lässt die Seite weg.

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
  dieselbe Zähllinie, dieselbe Drehung und Spiegelung und dieselbe
  Erkennung (`video.detector.method`) haben; sonst
  bricht hupometer mit einer Meldung ab.
- Eine Sitzung ohne Eingaben wird nicht abgestimmt.

## Datenschutz

Während der Kalibrierung hält hupometer die Bilder der Sitzung (320 px
breit, JPEG) im Arbeitsspeicher, für den Abspieler und um sie mit anderen
Einstellungen erneut auszuwerten. Sie werden nie auf einen Datenträger
geschrieben. Der Abspieler schickt sie nur an einen Browser, der die Seite
öffnet. Gelöscht werden sie mit der Auswertung, spätestens 12 Stunden nach dem Ende
der Aufnahme oder beim Beenden des Programms. Bei
15 Minuten sind das etwa 170 MB (gemessen an einer Nachtaufnahme). Die
Aufnahme dauert deshalb höchstens 30 Minuten, und der Puffer fasst
höchstens 400 MB; ist er voll, endet die Aufnahme früher, und der Bericht
sagt das. Die Bilder bleiben also höchstens 30 Minuten Aufnahme plus
12 Stunden plus die Dauer der Auswertung im Arbeitsspeicher.

Solange `hupometer calibrate` läuft, kann jeder im selben Netz die Seite
öffnen, auch den Abspieler, und über „Übernehmen“ und das Feld
„Einstellungen“ die Standortdatei ändern. Seiten anderer Webseiten im Browser bekommen
keine Bilder: hupometer beantwortet nur Anfragen an eine IP-Adresse,
`localhost` oder den Namen des Pi. Soll nur der Pi selbst die Seite
anbieten, starte mit `--host 127.0.0.1` und öffne sie über einen
SSH-Tunnel (`ssh -L 8080:localhost:8080 <pi>`, dann
`http://localhost:8080/`).

Gespeichert werden nur Zahlen. Die Rohdaten enthalten aber je Bild die
Rahmen der erkannten Objekte (Lage und Größe im Bild). Daraus lassen sich
die Wege der Verkehrsteilnehmer durch das Bild nachzeichnen, auch die von
Fußgängern. Gib die Datei deshalb nicht weiter und lösche sie, wenn du sie
nicht mehr brauchst.

Das Kamerabild im Browser entsteht nur, solange eine Seite es anzeigt.
Eingaben von fremden Webseiten nimmt hupometer nicht an.
