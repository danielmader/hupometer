# Kamera- und Mikrofon-Justage

Hier richtest du Kamera, Auswertebereich und Zähllinie ein. Danach kann
hupometer die übrigen Einstellungen mit deiner Hilfe selbst abstimmen:
[Kalibrierung mit Eingaben](kalibrierung.md).

## Kamera-Justage

### Kamera und Formate ermitteln (USB-Webcam)

```bash
v4l2-ctl --list-devices
v4l2-ctl -d /dev/video0 --list-formats-ext
```

Wähle eine Auflösung, die die Kamera im Format **YUYV** mit mindestens
10 fps liefert (typisch 640×480 @ 15–30 fps). Bei USB 2.0 schaffen viele
Kameras höhere Auflösungen nur als MJPG. Das kostet auf dem Pi 2 aber CPU
fürs Dekodieren und bringt nichts, weil ohnehin auf 320 px verkleinert wird.

```toml
[video]
source = "/dev/video0"
fourcc = "YUYV"
capture_width = 640
capture_height = 480
capture_fps = 15
```

Statt `/dev/video0` geht auch der Pfad unter `/dev/v4l/by-id/`
(`ls /dev/v4l/by-id/`, die Datei mit `index0`). Er enthält den Namen der
Kamera, die Nummer von `/dev/videoN` dagegen nicht.

Für das Pi-Kameramodul: `backend = "picamera2"` (source wird ignoriert).

Kameraeinstellungen gegen Flackern und Belichtungspumpen (Namen je
Kamera verschieden):

```bash
v4l2-ctl -d /dev/video0 --list-ctrls
v4l2-ctl -d /dev/video0 --set-ctrl=power_line_frequency=1   # 50 Hz, gegen Flimmern bei Kunstlicht
```

Dauerhaft setzen: `ExecStartPre` in `deploy/hupometer.service` einkommentieren.

### Vorschau starten

```bash
hupometer preview
```

Dann im Browser `http://<IP-des-Pi>:8080/` öffnen. Die Vorschau zeigt das
Live-Bild mit allen Einblendungen:

![Vorschau an einer synthetischen Testszene: vier geklickte Punkte, rechts die Knöpfe für die Standortdatei](bilder/vorschau.png)

| Farbe | Bedeutung |
|---|---|
| gelb | Auswertebereich, Referenzpunkte P1–P4 |
| rot | Zähllinie mit Richtungspfeilen und -namen |
| grün (Raster) | 1-m-Bodenraster der Geschwindigkeitskalibrierung, dick alle 5 m |
| grüne Box | erkanntes Objekt, vollständig sichtbar (zählt für Tempo und Größe) |
| violette Box | erkanntes Objekt, am Rand abgeschnitten |
| türkis | Spur mit ID, laufender Geschwindigkeit und Klasse |

Wichtige Bedienelemente:

- **Klick ins Bild** sammelt Punkte. Das Textfeld zeigt sie als
  TOML-Liste zum Kopieren.
- **Als Auswertebereich**, **Als Zähllinie**, **Als Tempo-Punkte** schreiben
  die gesammelten Punkte direkt in die Standortdatei (`polygon`, `line` bzw.
  `image_points`). Nur dieser eine Wert ändert sich, Kommentare bleiben.
  hupometer prüft das Ergebnis vorher wie beim Start; ist es ungültig (etwa
  zu wenige Punkte), bleibt die Datei unverändert und die Seite zeigt den
  Grund. Dafür braucht die Vorschau Schreibrecht auf die Standortdatei und
  ihren Ordner; `/etc/hupometer/` gehört meist root.
- **Standbild** friert das Bild ein, damit du präzise klicken kannst.
- **Bewegungsmaske** zeigt, was der Detektor als bewegt ansieht.
- **Erkennung** schaltet zwischen Bewegung, Modell und Bewegung + Modell um,
  ohne Neustart und nur in der Vorschau; die Tabelle darunter vergleicht die
  Zählungen je Stunde ([Vergleich in der Vorschau](modell.md#vergleich-in-der-vorschau)).
  Modell und Bewegung + Modell brauchen die Modelldatei.
- **Einstellungen der Standortdatei** (unten rechts): jeder Wert aus
  `default.toml` mit seiner Erklärung, nach Abschnitten. Gelb sind die Werte,
  die in der Standortdatei stehen; für alle anderen gilt der Standard. Einen
  Wert ändern und mit Enter oder „Speichern“ schreiben, Auswahlfelder und
  Häkchen schreiben sofort. „Standard“ nimmt einen Wert aus der Datei. Listen
  schreibst du wie in TOML, etwa `["stadteinwaerts", "stadtauswaerts"]`.
  hupometer prüft die Datei vorher wie beim Start und hebt vor jeder Änderung
  die bisherige Fassung auf (die letzten 30, im Ordner
  `.standort.toml.verlauf` neben der Datei). Unter „Verlauf und
  Zurücksetzen“ holst du eine frühere Fassung zurück oder setzt alles außer
  Ort (Name, Zeitzone, Tempolimit), Kamera (Gerät, Auflösung, Drehung,
  Zuschnitt), Mikrofon (Gerät, Abtastrate, Pegelabgleich), Datenbank mit
  Intervall und Modelldatei auf den Standard. Mit
  `#einstellungen` am Ende der Adresse ist das Feld gleich offen.
- **Automatisches Neuladen:** Sobald sich die Standortdatei ändert, über das
  Feld oder im Editor, startet die Vorschau mit den neuen Werten.
- In den ersten Sekunden (`warmup_frames`) lernt das System den Hintergrund
  und zählt noch nichts.
- Zählungen in der Vorschau erscheinen nur im Terminal und werden **nicht**
  gespeichert.

Solange die Vorschau läuft, kann jeder im selben Netz die Seite öffnen und
über die Knöpfe und das Feld „Einstellungen“ die Standortdatei ändern.
Starte sie deshalb nur im eigenen Netz und beende sie danach; soll nur der
Pi selbst die Seite anbieten, starte mit `--host 127.0.0.1` und öffne sie
über einen SSH-Tunnel (wie bei der
[Kalibrierung](kalibrierung.md#datenschutz)).

Die Vorschau beendest du nach der Einrichtung mit Strg+C. Der Dauerbetrieb
([Dauerbetrieb](betrieb.md#dauerbetrieb)) hat keine Vorschau.

### Ausrichten

Kamera grob ausrichten, bis die Fahrbahn das Bild füllt (siehe
[Kameraposition](installation.md#kameraposition)). Steht das Bild auf dem Kopf oder
seitenverkehrt, korrigierst du das mit `rotate`, `flip_horizontal` und
`flip_vertical`. Das musst du **vor** allen Klick-Koordinaten erledigen.

### Zuschnitt

Bereiche, die hupometer nie sehen soll (Gehwege, Hauseingänge, Fenster,
Schaufenster), schneidest du ab, als Anteil des Kamerabilds je Seite:

```toml
[video.crop]
top = 0.25     # oberes Viertel weg
bottom = 0.15
left = 0.0
right = 0.0
```

Was abgeschnitten ist, wird nie verarbeitet, nie in der Vorschau gezeigt
und nie im Bildpuffer der Kalibrierung gehalten. Oben und unten abschneiden
spart außerdem Rechenzeit, weil weniger Bildzeilen bleiben. Auswertebereich,
Zähllinie und Tempo-Punkte beziehen sich weiter auf das ganze Kamerabild;
auch die Klickwerte der Vorschau rechnet hupometer dorthin um. Nach einer
Änderung des Zuschnitts die Vorschauseite neu laden. Links und rechts
abschneiden vergrößert das Bild in der Verarbeitung; dann passen die
`*_px`-Werte (etwa `min_area_px`) nicht mehr und gehören neu kalibriert.

### Auswertebereich

Klicke ein Polygon um die Fahrbahn (≥ 3 Punkte). Gehwege, Hauseinfahrten,
Bäume und Himmel lässt du weg. Der Bereich sollte etwas über die Fahrbahn hinaus
gehen, damit Fahrzeugdächer drin bleiben. Tempo und Größe misst hupometer nur,
solange die Unterkante eines Fahrzeugs ganz im Bereich liegt; der untere Rand
braucht deshalb etwas Abstand zur nahen Fahrspur.

```toml
[video.roi]
polygon = [[0.02, 0.45], [0.98, 0.40], [0.98, 0.90], [0.02, 0.95]]
```

### Zähllinie und Richtungen

Zwei Punkte quer über die Fahrbahn, etwa in der Bildmitte. Dort sind
Fahrzeuge vollständig und gut getrennt sichtbar. Die Vorschau zeigt an der
Linie zwei Pfeile mit den Richtungsnamen. Passt die Zuordnung nicht, tauschst
du einfach die beiden Namen.

Die Reihenfolge der beiden Punkte legt fest, welche Fahrtrichtung die erste
ist. Der Knopf „Als Zähllinie“ übernimmt deshalb die Richtung der bisherigen
Linie: Klickst du die neue andersherum, dreht er die Punkte um, und die Namen
bleiben bei ihrer Fahrtrichtung. Liegt die neue Linie quer zur alten, kann
er das nicht entscheiden und bittet dich, die Pfeile zu prüfen. Von Hand
eingetragene Linien prüfst du ebenfalls an den Pfeilen.

```toml
[video.counting]
line = [[0.50, 0.35], [0.50, 1.00]]
direction_names = ["stadteinwaerts", "stadtauswaerts"]
```

### Detektor abstimmen

Ansicht **Bewegungsmaske** wählen und Verkehr beobachten:

| Beobachtung | Maßnahme |
|---|---|
| Rauschen/Flimmern überall | `var_threshold` erhöhen (25 → 40), `blur_kernel` 5 → 7 |
| Fahrzeuge zerfallen in mehrere Teile | `dilate_iterations` erhöhen, `morph_kernel` 5 → 7 |
| Zwei Fahrzeuge verschmelzen | `dilate_iterations` senken, Kamera höher/seitlicher |
| Fußgänger/Radfahrer werden mitgezählt, sollen aber nicht | `min_area_px` erhöhen (gilt für 320 px Breite) |
| Kleine Fahrzeuge fehlen | `min_area_px` senken |
| Schatten werden als Objekt erkannt | `detect_shadows = true` (Standard) |
| Haltende Fahrzeuge „verschwinden“ nach einiger Zeit | normal: Sie werden Teil des Hintergrunds. `history` erhöhen, wenn es zu schnell geht |
| Eine Spur springt bei Begegnungen auf das andere Fahrzeug | `max_prediction_error_px` senken |
| Schnelle Fahrzeuge werden nicht verfolgt (mehrere IDs) | `max_distance_px` erhöhen oder höhere Bildrate |

### Geschwindigkeit kalibrieren

Die Geschwindigkeit wird über eine **Homographie** bestimmt. Sie bildet
Bildpunkte auf die Fahrbahnebene in Metern ab. Dazu brauchst du vier Punkte
am Boden, deren Abstände du kennst: die Ecken eines Rechtecks.

![Vier Punkte am Boden im Kamerabild und dieselben Punkte von oben mit ihren Koordinaten in Metern](bilder/tempo-punkte.svg)

1. **Rechteck am Boden wählen.**
   - P1 und P2 liegen am nahen Rand der Fahrbahn, P3 und P4 genau
     gegenüber am fernen Rand. P1→P2 läuft also entlang der Straße.
   - Die Punkte liegen am Boden: Bordsteinkante, Fuge, Gullydeckel,
     Ende einer Markierung, Ecke einer Parkbucht. Nicht auf Autos, Pfosten
     oder Dächern.
   - Die Punkte dürfen neben der Fahrbahn liegen, etwa an Parkbuchten, wenn
     sie auf derselben ebenen Fläche liegen wie die Fahrbahn.
   - Je länger P1→P2, desto genauer; das Rechteck sollte die Zähllinie
     einschließen.
2. **Maße bestimmen:** *L* von P1 nach P2 entlang der Straße, *B* von P1
   nach P4 quer.
   - Genau: mit Maßband oder Messrad.
   - Ungefähr: Miss ein Teil nach, das sich wiederholt, etwa eine
     Parkbucht oder einen Fahrstreifen. Zähle dann, wie oft es zwischen die
     Punkte passt. Im Bild: 3 Buchten zu 2,5 m ergeben L = 7,5 m, 2
     Fahrstreifen zu 3 m ergeben B = 6 m.
   - Für das Tempo zählt nur *L*: Ist *L* 10 % zu groß, zeigt hupometer
     ein um 10 % zu hohes Tempo an (und mit `video.classify.mode = "length_m"`
     um 10 % zu lange Fahrzeuge). *B* ändert das Tempo nicht. Wichtig ist,
     dass P4 genau gegenüber P1 und P3 genau gegenüber P2 liegt.
3. **Punkte klicken.** In der [Vorschau](#vorschau-starten) **Standbild**
   drücken und **Alle löschen**. Dann P1, P2, P3, P4 in dieser Reihenfolge
   ins Bild klicken und **Als Tempo-Punkte** drücken. Das schreibt
   `image_points`. Danach **Standbild** wieder ausschalten.
4. **Maße eintragen.** Im Feld „Einstellungen der Standortdatei“, Abschnitt
   „Tempo“: erst `world_points` in derselben Reihenfolge wie die Klicks
   speichern, X entlang der Straße, Y quer. Erst danach `enabled`
   einschalten; ohne vier Punkte lehnt hupometer das ab. In der
   Standortdatei sieht das für die Skizze so aus:

   ```toml
   [video.speed]
   enabled = true
   image_points = [[0.278, 0.611], [0.778, 0.603], [0.756, 0.263], [0.307, 0.284]]
   world_points = [[0, 0], [7.5, 0], [7.5, 6], [0, 6]]   # P1, P2, P3, P4
   road_axis = [1.0, 0.0]          # Fahrbahn verläuft entlang X
   ```

5. **Prüfen.** Das grüne 1-m-Raster (dick alle 5 m) muss auf der Fahrbahn
   „liegen“:
   - Die Längslinien laufen auch außerhalb des Rechtecks parallel zum
     Bordstein.
   - Die Abstände stimmen mit bekannten Maßen überein, etwa mit einer
     Parkbucht, die du nachgemessen hast, oder mit Leitlinien (auf
     Landstraßen 6 m Strich, 12 m Lücke; innerorts abweichend).
   - `hupometer check` gibt die Auflösung in Pixel pro Meter an der
     Zähllinie aus. Unter 3 px/m wird es ungenau.
6. **Testfahrten.** Fahre mehrmals in beiden Richtungen mit konstantem Tempo
   (Tempomat, GPS-Tacho-App) durch und vergleiche mit der Vorschau bzw. dem
   Terminal. Weicht die Messung systematisch ab, sind meist die Referenzpunkte
   ungenau (Maß oder Klick).

Ohne vermessene Punkte schlägt die [Kalibrierung](kalibrierung.md) eine
grobe Tempo-Kalibrierung aus der Länge der eingegebenen Autos vor. Ihre
Ecken sind geschätzt: hupometer legt das Viereck zwischen die Bildzeilen,
in denen die Autos fahren, waagerecht mittig zur Zähllinie, und nimmt 3 m
Breite an. Die Querlinien des Rasters zeigen deshalb nicht unbedingt genau quer
zur Straße; der Maßstab entlang der Straße stimmt ungefähr.

Verwendet wird der **Aufstandspunkt** (Unterkante Mitte) jedes Objekts, und
nur Beobachtungen, in denen das Objekt vollständig sichtbar ist (grüne Box).
Die Geschwindigkeit ist die Steigung einer Ausgleichsgeraden über die ganze
Spur. Einzelne Ausreißer-Bilder fallen dadurch kaum ins Gewicht.

### Klassifikation

Mit Geschwindigkeitskalibrierung (empfohlen) über die Länge in Metern:

```toml
[video.classify]
mode = "length_m"
classes = [
  { name = "zweirad", max = 2.6 },
  { name = "pkw", max = 6.0 },
  { name = "transporter", max = 8.0 },
  { name = "lkw_bus" },              # Auffangklasse ohne max
]
```

Die Vorschau zeigt an jeder Spur die gemessene Größe, so findest du passende
Grenzen. Ohne Kalibrierung nutzt du `mode = "area_px"` und legst die Grenzen
in Pixeln fest. Das ist grob und hängt von der Entfernung zur Kamera ab.
Einfacher geht es nach einer [Kalibrierung](kalibrierung.md): Dort ziehst du
die Grenzen an den Größen deiner eingegebenen Fahrzeuge.

### Nachtmodus

Im Dunkeln zerfällt ein Fahrzeug in der Bewegungsmaske in viele Flecken, und
sein Lichtkegel läuft ihm auf der Straße voraus. Beides würde mehrfach
gezählt. Im Nachtmodus zählen deshalb nur Lichtpunkte, die hell **und**
bewegt sind: Scheinwerfer und Rücklichter. Lichtkegel sind zu dunkel,
Laternen und beleuchtete Schaufenster bewegen sich nicht. Die Lichter eines
Fahrzeugs werden zu einem Objekt zusammengefasst. Die Größe ist nachts nicht
messbar, deshalb bekommen alle Fahrzeuge die Klasse `unbekannt`.

Der Modus schaltet nach der mittleren Helligkeit im Auswertebereich um. Das
Log meldet `Nachtmodus an` bzw. `Nachtmodus aus` mit dem Helligkeitswert, die
Vorschau zeigt `Nacht` in der Kopfzeile. Nachts umrahmen die Boxen der
Vorschau die Lichtgruppen.

| Beobachtung | Maßnahme |
|---|---|
| Schaltet in der Dämmerung zu früh oder zu spät | `enter_below` und `leave_above` anpassen; Werte aus dem Log ablesen |
| Fahrzeuge ohne Box, obwohl die Lichter an sind | `light_threshold` senken (200 → 180) |
| Reflexionen auf der Straße bekommen Boxen | `light_threshold` erhöhen, `min_light_area_px` erhöhen |
| Scheinwerfer und Rücklicht eines Autos haben getrennte Boxen | normal bei langen Fahrzeugen; gezählt wird trotzdem einmal (`vehicle_length_px`) |
| Zwei dicht folgende Autos zählen einmal | `group_gap_x_px` bzw. `vehicle_length_px` senken |
| Lichter zweier Fahrspuren verschmelzen | `group_gap_y_px` senken |

Alle Pixelwerte gelten für die Verarbeitungsauflösung (320 px Breite). Die
Standardwerte stammen aus Aufnahmen einer Webcam, die von einem Fenster
schräg auf eine Stadtstraße blickt. An anderen Standorten ändern sie sich
mit der Größe der Fahrzeuge im Bild. Mit `mode = "on"` bzw. `"off"`
erzwingst du den Modus, etwa zum Testen.

## Mikrofon-Justage

### Gerät finden

```bash
arecord -l       # Karten/Geräte, z. B. "card 1: Device [USB Audio Device], device 0"
arecord -L       # ALSA-Namen
```

In der Standortdatei verwendest du `plughw:<karte>,<gerät>`. Das `plug`
übernimmt Abtastratenwandlung und Mono-Mischung:

```toml
[audio]
device = "plughw:1,0"
```

Da sich die Kartennummer nach einem Neustart ändern kann, ist der Name
stabiler: `device = "plughw:CARD=Device,DEV=0"` (Name aus `arecord -L`).

### Aufnahmepegel einstellen

```bash
alsamixer -c 1        # F4 = Aufnahme, "Mic"/"Capture" auswählen, mit ↑/↓ einstellen
sudo alsactl store    # Einstellung dauerhaft speichern
```

Ziel: Normaler Verkehr liegt etwa bei −50 bis −30 dBFS, eine nahe Hupe
erreicht nicht 0 dBFS (sonst übersteuert das Signal). Automatische
Verstärkung (AGC) schaltest du ab, falls die Karte sie hat.

### Hupenerkennung abstimmen

```bash
hupometer mic-test
```

Eine Live-Zeile zeigt Pegel, Grundgeräusch, erkannten Grundton (f0),
Harmonischen-Anteil („Harm“) und Prominenz. Ein `*` bedeutet, dass die
Schwelle erfüllt ist, „HUPE?“ heißt, alle Bedingungen sind erfüllt.
Erkannte Hupen werden als Zeile ausgegeben.

Vorgehen:

1. 1–2 Minuten nur Hintergrund laufen lassen, damit sich das Grundgeräusch
   einpendelt.
2. Hupen lassen (eigenes Auto in verschiedenen Abständen, kurz/lang,
   Doppelhupe).
3. Mit Strg+C beenden. Die Auswertung zeigt die Werte von Hintergrund und
   Hupen und schlägt Mindestschwellen vor.

| Beobachtung | Maßnahme in `[audio.horn]` |
|---|---|
| Hupen werden nicht erkannt, Harm zu niedrig | `min_harmonic_ratio` senken (nicht unter Hintergrund-99-%-Wert + 0,05) |
| Hupen nicht erkannt, Pegel zu knapp über Grund | `min_level_above_floor_db` senken, Mikro näher |
| Fehlalarme durch Motorräder/Laubbläser | `min_harmonic_ratio` und `min_peak_prominence_db` erhöhen, `f_min_hz` anheben |
| Lkw-Druckluftfanfaren fehlen | `f_min_hz` auf 150 senken |
| Doppelhupe zählt doppelt | `release_s` erhöhen (0,3 → 0,5) |
| Sirenen werden als Hupe gezählt | `max_duration_s` senken (6 → 4) |

Vogelgesang liegt meist über 2 kHz und damit außerhalb des Suchbands.

### Optional: Pegel in dB(SPL)

Mit einem Schallpegelmesser neben dem Mikrofon die Differenz zwischen
angezeigtem dB(SPL) und den dBFS im `mic-test` bestimmen und als
`calibration_offset_db` eintragen. Dann sind die gespeicherten Spitzenpegel
grob in dB(SPL). Das ist nur ein Richtwert, keine geeichte Messung.
