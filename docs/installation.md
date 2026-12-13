# Installation und Einrichtung

## Hardware und Montage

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

## Installation auf dem Raspberry Pi

### Betriebssystem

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

### Projekt auf den Pi bringen

```bash
sudo mkdir -p /opt/hupometer
sudo chown "$USER": /opt/hupometer
git clone https://github.com/danielmader/hupometer.git /opt/hupometer
cd /opt/hupometer
```

### Python-Umgebung mit uv (empfohlen)

uv läuft auch auf dem Pi 2: Der Installer erkennt armv7l und lädt das
passende Programm. Wichtig ist nur, dass uv **das System-Python** verwendet und
numpy/OpenCV aus den Systempaketen übernimmt:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
exec $SHELL -l                      # neue Shell, damit ~/.local/bin im PATH ist
uv --version

cd /opt/hupometer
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
  Entwicklungsrechner sind sie dagegen der richtige Weg ([Entwicklung](entwicklung.md)).

### Python-Umgebung klassisch (ohne uv)

```bash
cd /opt/hupometer
python3 -m venv --system-site-packages .venv
.venv/bin/pip install --no-deps -e .
```

Beide Wege ergeben dasselbe: das Programm `.venv/bin/hupometer`.

### Benutzer, Verzeichnisse, Konfiguration

```bash
# Dienstbenutzer ohne Login, mit Zugriff auf Kamera und Audio
sudo useradd --system --home-dir /var/lib/hupometer --shell /usr/sbin/nologin \
             --groups video,audio hupometer
# dein eigener Benutzer braucht für die Justage ebenfalls Kamera/Audio:
sudo usermod -aG video,audio "$USER"     # danach neu anmelden

sudo mkdir -p /etc/hupometer /var/lib/hupometer
sudo chown hupometer: /var/lib/hupometer
sudo cp config/standort.example.toml /etc/hupometer/standort.toml
# während der Einrichtung editierbar; den Ordner auch, weil die Knöpfe der
# Vorschau die Datei über eine Kopie im selben Ordner ersetzen
sudo chown "$USER": /etc/hupometer /etc/hupometer/standort.toml

# bequem: Programm in den PATH
sudo ln -s /opt/hupometer/.venv/bin/hupometer /usr/local/bin/hupometer
```

Die Standortdatei wird automatisch aus
`/etc/hupometer/standort.toml` gelesen (alternativ `-c datei` oder
Umgebungsvariable `HUPOMETER_CONFIG`).

### Prüfen

```bash
hupometer check
```

Das Programm prüft Python, numpy, OpenCV, Schreibrechte, Geometrie, Kamera
(Bildrate, Auflösung) und Mikrofon (Pegel) und meldet Probleme mit einem
Lösungshinweis.

Auf einem Pi 4/5 oder PC kann bei Tag ein Erkennungsmodell statt der
Bewegungserkennung zählen; es erkennt auch den Fahrzeugtyp
([Erkennungsmodell](modell.md)).

## Konfiguration

**Grundsatz:** Code und Standortparameter sind strikt getrennt.

| Datei | Inhalt |
|---|---|
| `src/hupometer/default.toml` | **alle** Parameter mit Standardwert und Erklärung – nicht ändern |
| `/etc/hupometer/standort.toml` | nur die Abweichungen für diesen Standort |

Beim Start werden beide zusammengeführt. Abschnitte werden dabei rekursiv
gemischt, Listen und Einzelwerte komplett ersetzt. Tippfehler fallen sofort
auf („Unbekannter Schlüssel 'video.detector.min_aera_px' – meinten Sie
'min_area_px'?“), ebenso falsche Typen und unplausible Werte.

```bash
hupometer show-config              # wirksame Konfiguration (JSON)
hupometer show-config --defaults   # nur Standardwerte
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
