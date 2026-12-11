# Verkehrszähler

Verkehrs- und Hupzähler für den Raspberry Pi (ab Pi 2). Eine Webcam zählt
Fahrzeuge je Richtung, schätzt deren Geschwindigkeit und Größenklasse; ein
Mikrofon erkennt Hupsignale. **Gespeichert werden ausschließlich
Statistiken** – keine Bilder, keine Videos, keine Tonaufnahmen.

```
Kamera ─► Vorverarbeitung ─► Hintergrundmodell ─► Tracker ─► Zähllinie/Tempo/Klasse ─┐
                                                                                      ├─► Statistik (RAM) ─► SQLite (alle 5 min)
Mikrofon ─► FFT je 128 ms ─► Grundton + Harmonische ─► Ereignislogik ─────────────────┘
```

---

## Inhalt

1. [Was das System kann – und was nicht](#1-was-das-system-kann--und-was-nicht)
2. [Datenschutz durch Technik](#2-datenschutz-durch-technik)
3. [Hardware und Montage](#3-hardware-und-montage)
4. [Installation auf dem Raspberry Pi](#4-installation-auf-dem-raspberry-pi)
5. [Konfiguration](#5-konfiguration)
6. [Kamera-Justage](#6-kamera-justage)
7. [Mikrofon-Justage](#7-mikrofon-justage)
8. [Dauerbetrieb](#8-dauerbetrieb)
9. [Auswertung](#9-auswertung)
10. [Genauigkeit und Grenzen](#10-genauigkeit-und-grenzen)
11. [Leistung auf dem Pi 2](#11-leistung-auf-dem-pi-2)
12. [Fehlersuche](#12-fehlersuche)
13. [Entwicklung](#13-entwicklung)

---

## 1. Was das System kann – und was nicht

| Funktion | Verfahren | Bemerkung |
|---|---|---|
| Fahrzeuge zählen, je Richtung | Hintergrundsubtraktion (OpenCV MOG2), Tracking, Zähllinie | kein neuronales Netz, läuft auf dem Pi 2 |
| Geschwindigkeit | Homographie Bild → Fahrbahn aus 4 vermessenen Punkten, Ausgleichsgerade über die ganze Spur | statistisch brauchbar, kein Messgerät |
| Größenklasse | Länge entlang der Fahrbahn (m) oder Fläche (px) | Zweirad / Pkw / Transporter / Lkw – grob |
| Hupen zählen | Spektralanalyse: harmonischer Grundton 200–800 Hz, Pegel über Grundgeräusch, Dauer | Sirenen/Alarmanlagen (lange Töne) werden getrennt erfasst |
| Abdeckung | Sekunden tatsächlich ausgewerteter Video-/Audiozeit je Intervall | zeigt Ausfälle und Lücken |

**Nicht** möglich bzw. bewusst nicht vorgesehen: Kennzeichen lesen,
Personen erkennen, Fahrzeugtypen per KI, gerichtsfeste
Geschwindigkeitsmessung, Zuordnung einer Hupe zu einem Fahrzeug.

## 2. Datenschutz durch Technik

Das System ist so gebaut, dass personenbezogene Daten gar nicht erst
entstehen oder dauerhaft gespeichert werden:

- Bilder werden direkt auf 320 px Breite verkleinert, im Arbeitsspeicher
  analysiert und sofort verworfen. Kennzeichen und Gesichter sind bei dieser
  Auflösung nicht lesbar.
- Ton wird nur blockweise (128 ms) als Spektrum ausgewertet; die Samples
  werden nie gespeichert. Gespeichert werden nur Anzahl, Dauer, Spitzenpegel
  und Grundton.
- Die Datenbank enthält nur Zählungen und Summen je 15-Minuten-Intervall
  (Einzelereignisse nur optional und auch dann nur als Zahlen).
- Der systemd-Dienst läuft mit `PrivateNetwork=yes`: Er kann technisch keine
  Daten über das Netzwerk senden.
- Bilder sieht man nur bei der Einrichtung in der Kamera-Vorschau
  (`verkehrszaehler preview`). Auch dort wird nichts gespeichert.

**Hinweis (keine Rechtsberatung):** Auch flüchtige Auswertung von Kamerabild
und Ton im öffentlichen Raum kann unter die DSGVO fallen. Beim Ton ist
zusätzlich § 201 StGB zu beachten. Am besten richtest du die Kamera nur auf die
Fahrbahn, nicht auf Gehwege, Eingänge oder Fenster, und schneidest im
Auswertebereich alles andere weg. Nachbarn zu informieren, schafft
Vertrauen. Testaufnahmen für die Offline-Abstimmung (Abschnitt 13) machst du nur
kurz, nur wenn nötig, und löschst sie danach.

## 3. Hardware und Montage

### Komponenten

| Teil | Empfehlung |
|---|---|
| Rechner | Raspberry Pi 2 (oder neuer), Kühlkörper, gutes 5-V/2,5-A-Netzteil |
| Speicher | SD-Karte ≥ 16 GB, möglichst „Endurance“ |
| Kamera | USB-Webcam (UVC) mit YUYV-Modus **oder** Pi-Kameramodul (CSI) |
| Mikrofon | USB-Mikrofon oder USB-Soundkarte + Elektret-/Lavaliermikrofon, **Windschutz** (Fell) |
| Uhrzeit | Netzwerk (NTP) **oder** RTC-Modul (z. B. DS3231): Der Pi hat keine Batterie-Uhr, ohne Zeitsync stimmen die Intervalle nach einem Stromausfall nicht |
| Gehäuse | wettergeschützt, Kamera hinter Glas ohne Spiegelungen |

Ein Pi-Kameramodul spart auf dem Pi 2 CPU (kein USB-Transfer, kein
Dekodieren) und lässt den USB-Bus frei für Mikrofon und Netzwerk.

### Kameraposition

Die Qualität der Montage bestimmt die Genauigkeit stärker als jeder
Parameter:

- **Seitlicher Blick** (Fahrbahn läuft im Bild von links nach rechts) ist
  ideal: Fahrzeuge legen viele Pixel zurück, die Länge ist messbar,
  Begegnungsverkehr überdeckt sich wenig.
- **Erhöht** (1. OG, 3–6 m Höhe) und leicht schräg von oben, damit sich
  Fahrzeuge auf nahen und fernen Spuren nicht verdecken.
- 15–40 m Fahrbahnlänge im Bild. Zu nah: Fahrzeuge sind nur wenige Bilder
  sichtbar. Zu fern: zu wenige Pixel pro Meter.
- Kein Gegenlicht (Sonne), keine Straßenlaterne direkt im Bild, keine
  wehenden Äste im Auswertebereich.
- Kamera fest montieren. Schon wenig Bewegung durch Wind stört das
  Hintergrundmodell und verschiebt die Kalibrierung.

### Mikrofonposition

- Mit Windschutz, regengeschützt nach unten zeigend, möglichst nahe an der
  Straße und weg von Lüftern, Wärmepumpen und Dachrinnen.
- Für die Erkennung kommt es auf den Abstand der Hupe zum Grundgeräusch an,
  nicht auf die absolute Lautstärke.

## 4. Installation auf dem Raspberry Pi

### 4.1 Betriebssystem

Raspberry Pi OS **Lite (32 Bit)**, Bookworm oder Trixie, mit dem
Raspberry Pi Imager installieren. Im Imager gleich SSH, Benutzer, WLAN/LAN
und Zeitzone einstellen. Danach:

```bash
sudo apt update && sudo apt full-upgrade -y
sudo apt install -y python3-numpy python3-opencv alsa-utils v4l-utils git
# nur für das Pi-Kameramodul (CSI):
sudo apt install -y python3-picamera2
```

**Warum numpy/OpenCV aus apt?** Der Pi 2 ist eine 32-Bit-ARM-Plattform
(armv7l). PyPI bietet dafür kaum fertige Pakete an. `pip`/`uv` würden numpy
und OpenCV aus dem Quellcode übersetzen, was auf dem Pi 2 Stunden dauert und
meist scheitert. Die Debian-Pakete sind fertig übersetzt und optimiert.

### 4.2 Projekt auf den Pi bringen

```bash
sudo mkdir -p /opt/verkehrszaehler
sudo chown "$USER": /opt/verkehrszaehler
# entweder per git …
git clone <repository-url> /opt/verkehrszaehler
# … oder das ZIP vom PC kopieren und entpacken:
#   scp verkehrszaehler.zip pi@<ip>:/tmp/   (auf dem PC)
#   unzip /tmp/verkehrszaehler.zip -d /opt/   (auf dem Pi)
cd /opt/verkehrszaehler
```

### 4.3a Python-Umgebung mit uv (empfohlen)

uv läuft auch auf dem Pi 2: Der Installer erkennt armv7l und lädt das
passende Programm. Wichtig ist nur, dass uv **das System-Python** verwendet und
numpy/OpenCV aus den Systempaketen übernimmt:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
exec $SHELL -l                      # neue Shell, damit ~/.local/bin im PATH ist
uv --version

cd /opt/verkehrszaehler
uv venv --system-site-packages --python /usr/bin/python3 .venv
uv pip install --python .venv/bin/python --no-deps -e .
```

- `--system-site-packages` macht numpy, OpenCV und picamera2 aus apt in der
  Umgebung sichtbar.
- `--python /usr/bin/python3` verhindert, dass uv ein eigenes Python
  herunterlädt. Die apt-Pakete passen nur zum System-Python, und die
  automatische Python-Installation von uv hat auf 32-Bit-Pi-OS teils Probleme.
- `--no-deps` hindert uv daran, numpy von PyPI zu holen.
- **Nicht** `uv sync` oder `uv run` auf dem Pi verwenden. Beide würden die
  Abhängigkeiten aus PyPI auflösen und numpy übersetzen wollen. Auf dem
  Entwicklungsrechner sind sie dagegen der richtige Weg (Abschnitt 13).

### 4.3b Python-Umgebung klassisch (ohne uv)

```bash
cd /opt/verkehrszaehler
python3 -m venv --system-site-packages .venv
.venv/bin/pip install --no-deps -e .
```

Beide Wege ergeben dasselbe: das Programm `.venv/bin/verkehrszaehler`.

### 4.4 Benutzer, Verzeichnisse, Konfiguration

```bash
# Dienstbenutzer ohne Login, mit Zugriff auf Kamera und Audio
sudo useradd --system --home-dir /var/lib/verkehrszaehler --shell /usr/sbin/nologin \
             --groups video,audio verkehr
# dein eigener Benutzer braucht für die Justage ebenfalls Kamera/Audio:
sudo usermod -aG video,audio "$USER"     # danach neu anmelden

sudo mkdir -p /etc/verkehrszaehler /var/lib/verkehrszaehler
sudo chown verkehr: /var/lib/verkehrszaehler
sudo cp config/standort.example.toml /etc/verkehrszaehler/standort.toml
sudo chown "$USER": /etc/verkehrszaehler/standort.toml   # während der Einrichtung editierbar

# bequem: Programm in den PATH
sudo ln -s /opt/verkehrszaehler/.venv/bin/verkehrszaehler /usr/local/bin/verkehrszaehler
```

Die Standortdatei wird automatisch aus
`/etc/verkehrszaehler/standort.toml` gelesen (alternativ `-c datei` oder
Umgebungsvariable `VERKEHRSZAEHLER_CONFIG`).

### 4.5 Prüfen

```bash
verkehrszaehler check
```

Das Programm prüft Python, numpy, OpenCV, Schreibrechte, Geometrie, Kamera
(Bildrate, Auflösung) und Mikrofon (Pegel) und meldet Probleme mit einem
Lösungshinweis.

## 5. Konfiguration

**Grundsatz:** Code und Standortparameter sind strikt getrennt.

| Datei | Inhalt |
|---|---|
| `src/verkehrszaehler/default.toml` | **alle** Parameter mit Standardwert und Erklärung – nicht ändern |
| `/etc/verkehrszaehler/standort.toml` | nur die Abweichungen für diesen Standort |

Beim Start werden beide zusammengeführt. Abschnitte werden dabei rekursiv
gemischt, Listen und Einzelwerte komplett ersetzt. Tippfehler fallen sofort
auf („Unbekannter Schlüssel 'video.detector.min_aera_px' – meinten Sie
'min_area_px'?“), ebenso falsche Typen und unplausible Werte.

```bash
verkehrszaehler show-config              # wirksame Konfiguration (JSON)
verkehrszaehler show-config --defaults   # nur Standardwerte
```

Ein neuer Standort braucht nur eine neue Standortdatei.

**Bildkoordinaten sind normiert** (x, y jeweils 0…1, Ursprung oben links,
nach Drehung/Spiegelung). Sie bleiben gültig, wenn du Kamera- oder
Verarbeitungsauflösung änderst. Die Kamera-Vorschau liefert sie per Klick.

Die wichtigsten Abschnitte:

| Abschnitt | Wofür |
|---|---|
| `[site]` | Name, Zeitzone, Tempolimit (für „Anteil über Limit“) |
| `[storage]` | Datenbankpfad, Intervall (15 min), Schreibintervall, Histogrammbreite |
| `[video]` | Kamera, Auflösung, Format, Drehung, Verarbeitungsbreite, max. Bildrate |
| `[video.roi]` | Auswertebereich |
| `[video.detector]` | Empfindlichkeit, Mindestgröße |
| `[video.tracker]` | Zuordnung zwischen Bildern |
| `[video.counting]` | Zähllinie, Richtungsnamen |
| `[video.speed]` | Referenzpunkte für die Geschwindigkeit |
| `[video.classify]` | Fahrzeugklassen |
| `[audio]`, `[audio.horn]` | ALSA-Gerät, Hupen-Schwellen |

## 6. Kamera-Justage

### 6.1 Kamera und Formate ermitteln (USB-Webcam)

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

Für das Pi-Kameramodul: `backend = "picamera2"` (source wird ignoriert).

Kameraeinstellungen gegen Flackern und Belichtungspumpen (Namen je
Kamera verschieden):

```bash
v4l2-ctl -d /dev/video0 --list-ctrls
v4l2-ctl -d /dev/video0 --set-ctrl=power_line_frequency=1   # 50 Hz, gegen Flimmern bei Kunstlicht
```

Dauerhaft setzen: `ExecStartPre` in `deploy/verkehrszaehler.service` einkommentieren.

### 6.2 Vorschau starten

```bash
verkehrszaehler preview
```

Dann im Browser `http://<IP-des-Pi>:8080/` öffnen. Die Vorschau zeigt das
Live-Bild mit allen Einblendungen:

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
- **Standbild** friert das Bild ein, damit du präzise klicken kannst.
- **Bewegungsmaske** zeigt, was der Detektor als bewegt ansieht.
- **Automatisches Neuladen:** Sobald du die Standortdatei speicherst, startet
  die Vorschau mit den neuen Werten. Am besten Editor (z. B. per SSH) und
  Browser nebeneinander öffnen.
- In den ersten Sekunden (`warmup_frames`) lernt das System den Hintergrund
  und zählt noch nichts.
- Zählungen in der Vorschau erscheinen nur im Terminal und werden **nicht**
  gespeichert.

Die Vorschau beendest du nach der Einrichtung mit Strg+C. Der Dauerbetrieb
(Abschnitt 8) hat keine Vorschau.

### 6.3 Ausrichten

Kamera grob ausrichten, bis die Fahrbahn das Bild füllt (siehe
[Kameraposition](#kameraposition)). Steht das Bild auf dem Kopf oder
seitenverkehrt, korrigierst du das mit `rotate`, `flip_horizontal` und
`flip_vertical`. Das musst du **vor** allen Klick-Koordinaten erledigen.

### 6.4 Auswertebereich

Klicke ein Polygon um die Fahrbahn (≥ 3 Punkte). Gehwege, Hauseinfahrten,
Bäume und Himmel lässt du weg. Der Bereich sollte etwas über die Fahrbahn hinaus
gehen, damit Fahrzeugdächer drin bleiben.

```toml
[video.roi]
polygon = [[0.02, 0.45], [0.98, 0.40], [0.98, 0.90], [0.02, 0.95]]
```

### 6.5 Zähllinie und Richtungen

Zwei Punkte quer über die Fahrbahn, etwa in der Bildmitte. Dort sind
Fahrzeuge vollständig und gut getrennt sichtbar. Die Vorschau zeigt an der
Linie zwei Pfeile mit den Richtungsnamen. Passt die Zuordnung nicht, tauschst
du einfach die beiden Namen.

```toml
[video.counting]
line = [[0.50, 0.35], [0.50, 1.00]]
direction_names = ["stadteinwaerts", "stadtauswaerts"]
```

### 6.6 Detektor abstimmen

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

### 6.7 Geschwindigkeit kalibrieren

Die Geschwindigkeit wird über eine **Homographie** bestimmt. Sie bildet
Bildpunkte auf die Fahrbahnebene in Metern ab. Dazu brauchst du vier Punkte,
deren Lage auf der Straße du kennst.

1. **Referenzpunkte festlegen.** Am einfachsten ist ein Rechteck auf der
   Fahrbahn: zwei Punkte am nahen Fahrbahnrand im Abstand *L*
   (z. B. 10–20 m) und die zwei gegenüberliegenden Punkte am fernen Rand.
   Gut geeignet sind Kreidemarken, Fugen, Leitpfosten-Füße oder
   Fahrbahnmarkierungen. Messen mit Maßband oder Messrad. Die Fahrbahnbreite
   misst du ebenfalls. Je größer das Rechteck, desto genauer.
2. **Weltkoordinaten** in Metern eintragen: X entlang der Fahrbahn, Y quer.
3. **Bildpunkte** in der Vorschau per Standbild anklicken, **in derselben
   Reihenfolge** wie die Weltpunkte.
4. Eintragen und `enabled = true` setzen:

   ```toml
   [video.speed]
   enabled = true
   image_points = [[0.10, 0.55], [0.90, 0.52], [0.93, 0.88], [0.07, 0.92]]
   world_points = [[0.0, 6.0], [20.0, 6.0], [20.0, 0.0], [0.0, 0.0]]
   road_axis = [1.0, 0.0]          # Fahrbahn verläuft entlang X
   ```

5. **Prüfen.** Das grüne 1-m-Raster muss auf der Fahrbahn „liegen“: Die
   Querlinien folgen Markierungen, die Abstände stimmen mit bekannten Maßen
   überein (z. B. Leitlinien auf Landstraßen: 6 m Strich, 12 m Lücke; innerorts
   abweichend). `verkehrszaehler check` gibt außerdem die Auflösung in
   Pixel pro Meter an der Zähllinie aus. Unter 3 px/m wird es ungenau.
6. **Testfahrten.** Fahre mehrmals in beiden Richtungen mit konstantem Tempo
   (Tempomat, GPS-Tacho-App) durch und vergleiche mit der Vorschau bzw. dem
   Terminal. Weicht die Messung systematisch ab, sind meist die Referenzpunkte
   ungenau (Maß oder Klick).

Verwendet wird der **Aufstandspunkt** (Unterkante Mitte) jedes Objekts, und
nur Beobachtungen, in denen das Objekt vollständig sichtbar ist (grüne Box).
Die Geschwindigkeit ist die Steigung einer Ausgleichsgeraden über die ganze
Spur. Einzelne Ausreißer-Bilder fallen dadurch kaum ins Gewicht.

### 6.8 Klassifikation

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

## 7. Mikrofon-Justage

### 7.1 Gerät finden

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

### 7.2 Aufnahmepegel einstellen

```bash
alsamixer -c 1        # F4 = Aufnahme, "Mic"/"Capture" auswählen, mit ↑/↓ einstellen
sudo alsactl store    # Einstellung dauerhaft speichern
```

Ziel: Normaler Verkehr liegt etwa bei −50 bis −30 dBFS, eine nahe Hupe
erreicht nicht 0 dBFS (sonst übersteuert das Signal). Automatische
Verstärkung (AGC) schaltest du ab, falls die Karte sie hat.

### 7.3 Hupenerkennung abstimmen

```bash
verkehrszaehler mic-test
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

### 7.4 Optional: Pegel in dB(SPL)

Mit einem Schallpegelmesser neben dem Mikrofon die Differenz zwischen
angezeigtem dB(SPL) und den dBFS im `mic-test` bestimmen und als
`calibration_offset_db` eintragen. Dann sind die gespeicherten Spitzenpegel
grob in dB(SPL). Das ist nur ein Richtwert, keine geeichte Messung.

## 8. Dauerbetrieb

### 8.1 systemd-Dienst

```bash
sudo cp deploy/verkehrszaehler.service /etc/systemd/system/
sudo chown root: /etc/verkehrszaehler/standort.toml    # Einrichtung abgeschlossen
sudo systemctl daemon-reload
sudo systemctl enable --now verkehrszaehler
systemctl status verkehrszaehler
journalctl -u verkehrszaehler -f       # Live-Log, Statusmeldung jede Minute
```

Der Dienst startet nach Absturz oder Kameraausfall automatisch neu.
Kamera und Mikrofon werden auch im laufenden Betrieb erneut geöffnet, wenn
sie kurz weg waren (z. B. USB-Wackler).

Nach Änderungen an der Standortdatei: `sudo systemctl restart verkehrszaehler`.

**Vorschau und Dienst gleichzeitig geht nicht**, weil beide die Kamera
brauchen. Zur Nachjustage den Dienst stoppen, `preview` starten und den
Dienst danach wieder starten.

### 8.2 SD-Karte schonen

- Die Statistik wird nur alle `flush_seconds` (Standard 5 min) geschrieben.
  Bei Stromausfall gehen höchstens die letzten 5 Minuten verloren.
- Logs nur im RAM halten:
  ```bash
  sudo mkdir -p /etc/systemd/journald.conf.d
  sudo cp deploy/journald-volatile.conf /etc/systemd/journald.conf.d/volatile.conf
  sudo systemctl restart systemd-journald
  ```
- Für dauerhaften Außeneinsatz lohnt sich das Overlay-Dateisystem
  (`raspi-config` → Performance → Overlay FS) mit der Datenbank auf einem
  USB-Stick. Das ist nicht nötig, aber robust.

### 8.3 Uhrzeit

Die Intervalle hängen an der Systemzeit. Mit Netzwerk erledigt das
`systemd-timesyncd` automatisch (`timedatectl` zeigt „System clock
synchronized: yes“). Ohne Netzwerk brauchst du ein RTC-Modul.

## 9. Auswertung

```bash
verkehrszaehler report                       # je Stunde, alle Daten
verkehrszaehler report --day heute -g interval
verkehrszaehler report --day gestern
verkehrszaehler report --from 2026-12-01 --to 2027-01-01 -g day
verkehrszaehler report -g hourofday          # Tagesgang: Mittel je Uhrzeit
verkehrszaehler report -g weekday            # Wochengang
verkehrszaehler report -g total --direction stadteinwaerts
verkehrszaehler report -g day --csv dezember.csv     # CSV für Excel/LibreOffice
```

Beispielausgabe:

```
Beispielstraße 12 – je Stunde – 2026-12-11 bis 2026-12-12

Zeitraum          Video%  Audio%  Kfz  stadtauswaerts  stadteinwaerts  Ø km/h   V85  >30   max  Hupen
----------------  ------  ------  ---  --------------  --------------  ------  ----  ---  ----  -----
2026-12-11T07:00    99.8   100.0  312             141             171    31.2  38.5 52.1  61.0      4
```

| Spalte | Bedeutung |
|---|---|
| Video% / Audio% | Anteil der Zeit, die tatsächlich ausgewertet wurde. Unter ~95 % fehlen Daten (Ausfall, Neustart) |
| Kfz, je Richtung | gezählte Fahrzeuge (bei `hourofday`/`weekday`: Mittel pro Tag) |
| Ø km/h, V85, max | Mittel, 85-%-Perzentil (übliche Verkehrskennzahl), Maximum |
| >Limit | Anteil der Fahrzeuge über `speed_limit_kmh` in % |
| Hupen | erkannte Hupsignale |

Die CSV-Datei (Semikolon, Dezimalkomma) enthält zusätzlich die Zählungen je
Klasse, die Anzahl der Tempomessungen, die Hupdauer und verworfene lange Töne.

Die Datenbank ist eine normale SQLite-Datei. Für eigene Auswertungen
kopierst du sie einfach (`scp pi@<ip>:/var/lib/verkehrszaehler/statistik.sqlite .`).
Tabellen: `vehicle_counts`, `speed_histogram`, `horn_counts`, `operation`,
`events` (optional), `meta`. Das Schema ist in
`src/verkehrszaehler/stats/store.py` dokumentiert.

## 10. Genauigkeit und Grenzen

Ehrliche Erwartung bei guter Montage:

- **Zählung:** typischerweise ±5–10 % bei Tageslicht. Fehlerquellen sind
  Fahrzeuge, die sich verdecken oder dicht hintereinander fahren (werden zu
  einem verschmolzen), Stau (stehende Fahrzeuge werden zum Hintergrund),
  starker Regen und Schneefall.
- **Nacht:** Scheinwerferkegel und Spiegelungen auf nasser Fahrbahn stören
  die Erkennung deutlich. Ohne Straßenbeleuchtung bzw. IR-Kamera sind die
  Nachtwerte nur eingeschränkt brauchbar.
- **Geschwindigkeit:** Bei 10–12 fps und sauberer Kalibrierung ist ein
  Mittelwertfehler von wenigen km/h realistisch, Einzelwerte streuen stärker.
  Für Kennzahlen wie Ø, V85 und Anteil über Limit reicht das gut, als Beweis
  für Einzelfälle taugt es nicht.
- **Klasse:** grob. Am besten trennt die Seitenansicht. Bei Frontalansicht
  misst die „Länge“ eher die Breite.
- **Hupen:** Laute, tonale Geräusche wie Alarmanlagen, manche
  Motorradmotoren oder Martinshörner (kurze Ausschnitte) können
  Fehlalarme auslösen. Hupen weit entfernter Fahrzeuge werden nicht erfasst.
  Die Zahl ist ein Indikator, keine exakte Zählung.

Bei der Synthetik-Prüfung (Testsuite) liegt die Tempoabweichung unter 3 %.
Das ist der ideale Grenzfall. Reale Werte prüfst du mit Testfahrten
(Abschnitt 6.7).

## 11. Leistung auf dem Pi 2

Auf einem aktuellen PC braucht die Videoanalyse ca. 2 ms pro Bild und die
Audioanalyse ca. 0,2 ms pro 128-ms-Block. Der Pi 2 ist grob 20- bis 40-mal
langsamer. Daraus ergeben sich etwa 10–15 fps Video und unter 10 % eines
Kerns für Audio. Das sind Schätzungen, keine Messungen auf dem Pi 2. Die
tatsächliche Bildrate siehst du in der Vorschau und im Statuslog.

Stellschrauben, falls es eng wird:

| Maßnahme | Wirkung |
|---|---|
| `fourcc = "YUYV"` statt MJPG, oder Pi-Kameramodul | spart JPEG-Dekodierung |
| `capture_width/height` 640×480 oder 320×240 | weniger Daten über USB |
| `process_width` 320 → 256 | ca. 35 % weniger Rechenaufwand, Koordinaten bleiben gültig, `*_px`-Werte anpassen |
| `max_fps` 12 → 8 | gleichmäßige, planbare Last; reicht bis ca. 60 km/h bei 20 m Sichtfeld |
| `detect_shadows = false` | spart etwas, mehr Schattenfehler |
| Kühlkörper | verhindert Drosseln bei Sommerhitze im Gehäuse |

Faustregel für die Mindestbildrate: Ein Fahrzeug sollte auf der sichtbaren
Strecke in mindestens 6–8 Bildern vollständig zu sehen sein. Bei 20 m
Sichtfeld und 50 km/h (1,4 s) reichen 6 fps knapp, 10 fps sicher.

## 12. Fehlersuche

| Problem | Ursache / Lösung |
|---|---|
| `Videoquelle '/dev/video0' lässt sich nicht öffnen` | Kamera belegt (Dienst läuft noch?), Benutzer nicht in Gruppe `video`, falsches Gerät (`v4l2-ctl --list-devices`) |
| Kamera liefert andere Auflösung | Modus wird im gewählten Format nicht unterstützt → `--list-formats-ext` |
| Bild ruckelt, niedrige fps | siehe Abschnitt 11. USB-Hub mit eigener Versorgung bei Spannungseinbrüchen (`vcgencmd get_throttled` ≠ 0x0) |
| `arecord konnte Gerät … nicht öffnen` | falsche Kartennummer, Gerät belegt, Benutzer nicht in Gruppe `audio`. Mit `plughw:` statt `hw:` probieren |
| Pegel immer um −90 dBFS | Mikrofon stumm geschaltet → `alsamixer`, F4, `M` zum Entstummen |
| Keine Zählungen in der ersten Minute | Hintergrund wird gelernt (`warmup_frames`) |
| Zählung doppelt | Fahrzeug zerfällt in zwei Objekte → Abschnitt 6.6 |
| Geschwindigkeit fehlt („–“) | Objekt war nicht in ≥ 3 Bildern vollständig sichtbar bzw. legte < `min_track_length_m` zurück. Zähllinie/Bereich mittiger legen |
| Konfigurationsfehler beim Start | Meldung nennt Schlüssel und erwarteten Wert. `show-config` zeigt das Ergebnis |
| `report` zeigt keine Daten | Dienst schreibt nur alle 5 min. Pfad der Datenbank prüfen (`--db`) |

Ausführliche Ausgaben: `verkehrszaehler -v <befehl>` (zeigt jedes
Fahrzeug und jede Hupe im Log).

## 13. Entwicklung

### Arbeiten am PC (x86_64 / aarch64)

Hier funktioniert der normale uv-Arbeitsablauf. OpenCV kommt dabei als Extra
von PyPI:

```bash
uv sync --extra opencv        # legt .venv an, inkl. pytest (dependency group "dev")
uv run pytest                 # Testsuite (synthetische Videos und Hupsignale)
uv run verkehrszaehler -c config/standort.example.toml show-config
```

### Offline-Abstimmung mit Aufnahmen

Für die Parameterabstimmung am PC kannst du einmalig eine kurze
Testaufnahme machen und danach löschen (siehe Datenschutz):

```bash
# auf dem Pi, 60 s Video bzw. Ton (ffmpeg ggf. mit 'sudo apt install ffmpeg'):
ffmpeg -f v4l2 -input_format yuyv422 -video_size 640x480 -framerate 15 -t 60 -i /dev/video0 test.mkv
arecord -D plughw:1,0 -f S16_LE -c 1 -r 16000 -d 60 test.wav

# am PC:
uv run verkehrszaehler -c standort.toml preview --video-file test.mkv   # Vorschau, Endlosschleife
uv run verkehrszaehler -c standort.toml run --video-file test.mkv --db /tmp/test.sqlite
uv run verkehrszaehler -c standort.toml mic-test --wav test.wav
uv run verkehrszaehler -c standort.toml report --db /tmp/test.sqlite -g interval
```

Bei Videodateien gelten die Zeitstempel der Datei. Geschwindigkeiten
stimmen also auch, wenn die Auswertung schneller als Echtzeit läuft.
`max_fps` wird ebenfalls nach Dateizeit angewendet, so lässt sich die
Bildrate des Pi 2 nachstellen.

### Projektstruktur

```
verkehrszaehler/
├── pyproject.toml              Paket, Abhängigkeiten, ruff/pytest
├── config/
│   └── standort.example.toml   Vorlage für Standortdateien
├── deploy/
│   ├── verkehrszaehler.service systemd-Unit (gehärtet, ohne Netzwerk)
│   └── journald-volatile.conf  Logs nur im RAM
├── src/verkehrszaehler/
│   ├── default.toml            ALLE Parameter mit Standardwerten
│   ├── config.py               Laden, Mischen, Typprüfung, Plausibilität
│   ├── cli.py                  Befehle run/preview/mic-test/check/report/show-config
│   ├── app.py                  Dauerbetrieb: Threads, Speichern, Signale
│   ├── events.py               Ereignistypen (nur Zahlen)
│   ├── timeutil.py             Intervallgrenzen in lokaler Zeit
│   ├── video/
│   │   ├── source.py           OpenCV/V4L2, Datei, picamera2
│   │   ├── detector.py         Vorverarbeitung, MOG2, Konturen, Randprüfung
│   │   ├── tracker.py          Zuordnung mit Bewegungsvorhersage
│   │   ├── geometry.py         Linienkreuzung, Homographie
│   │   ├── counter.py          Zählen, Tempo, Größe, Klasse
│   │   ├── pipeline.py         Ablauf, Bildratenbegrenzung, Wiederverbindung
│   │   └── overlay.py          Einblendungen der Vorschau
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
│       ├── mic_test.py         Pegel-/Merkmalsanzeige und Schwellenhinweise
│       └── check.py            Systemprüfung
└── tests/                      pytest, synthetische Szenen
```

### Erweitern

- **Neuer Parameter:** In `default.toml` mit Kommentar eintragen, Feld in der
  passenden Dataclass in `config.py` ergänzen, ggf. Prüfung in `validate()`.
  Fehlt einer der Schritte, schlägt das Laden mit klarer Meldung fehl.
- **Neue Bildquelle** (z. B. RTSP-Kamera mit eigenem Backend): Klasse von
  `VideoSource` ableiten, in `create_source()` eintragen.
- **Neue Audioquelle** (z. B. sounddevice): Klasse von `AudioSource` ableiten.
- **Andere Erkennung** (z. B. ein neuronales Netz auf einem Pi 5 mit
  AI-HAT): Ersatz für `MotionDetector.detect()`. Tracker, Zählung, Tempo und
  Statistik bleiben unverändert, solange `Detection`-Objekte geliefert werden.
- **Neue Ereignisart:** Dataclass in `events.py`, Behandlung in
  `Aggregator.add()`, Tabelle/Upsert in `store.py`.

Code-Stil: `uvx ruff check src tests` und `uvx ruff format src tests`.
