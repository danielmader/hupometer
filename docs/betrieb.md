# Betrieb und Auswertung

## Dauerbetrieb

### systemd-Dienst

```bash
sudo cp deploy/hupometer.service /etc/systemd/system/
sudo chown root: /etc/hupometer /etc/hupometer/standort.toml    # Einrichtung abgeschlossen
sudo systemctl daemon-reload
sudo systemctl enable --now hupometer
systemctl status hupometer
journalctl -u hupometer -f       # Live-Log, Statusmeldung jede Minute
```

Der Dienst startet nach Absturz oder Kameraausfall automatisch neu.
Kamera und Mikrofon werden auch im laufenden Betrieb erneut geöffnet, wenn
sie kurz weg waren (z. B. USB-Wackler).

Nach Änderungen an der Standortdatei: `sudo systemctl restart hupometer`.

**Vorschau und Dienst gleichzeitig geht nicht**, weil beide die Kamera
brauchen. Zur Nachjustage den Dienst stoppen, `preview` starten und den
Dienst danach wieder starten.

### SD-Karte schonen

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

### Uhrzeit

Die Intervalle hängen an der Systemzeit. Mit Netzwerk erledigt das
`systemd-timesyncd` automatisch (`timedatectl` zeigt „System clock
synchronized: yes“). Ohne Netzwerk brauchst du ein RTC-Modul.

## Auswertung

```bash
hupometer report                       # je Stunde, alle Daten
hupometer report --day heute -g interval
hupometer report --day gestern
hupometer report --from 2026-12-01 --to 2027-01-01 -g day
hupometer report -g hourofday          # Tagesgang: Mittel je Uhrzeit
hupometer report -g weekday            # Wochengang
hupometer report -g total --direction stadteinwaerts
hupometer report -g day --csv dezember.csv     # CSV für Excel/LibreOffice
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
kopierst du sie einfach (`scp pi@<ip>:/var/lib/hupometer/statistik.sqlite .`).
Tabellen: `vehicle_counts`, `speed_histogram`, `horn_counts`, `operation`,
`events` (optional), `meta`. Das Schema ist in
`src/hupometer/stats/store.py` dokumentiert.

## Fehlersuche

| Problem | Ursache / Lösung |
|---|---|
| `Videoquelle '/dev/video0' lässt sich nicht öffnen` | Kamera belegt (Dienst läuft noch?), Benutzer nicht in Gruppe `video`, falsches Gerät (`v4l2-ctl --list-devices`) |
| Kamera liefert andere Auflösung | Modus wird im gewählten Format nicht unterstützt → `--list-formats-ext` |
| Bild ruckelt, niedrige fps | siehe [Leistung auf dem Pi 2](grenzen.md#leistung-auf-dem-pi-2). USB-Hub mit eigener Versorgung bei Spannungseinbrüchen (`vcgencmd get_throttled` ≠ 0x0) |
| `arecord konnte Gerät … nicht öffnen` | falsche Kartennummer, Gerät belegt, Benutzer nicht in Gruppe `audio`. Mit `plughw:` statt `hw:` probieren |
| Pegel immer um −90 dBFS | Mikrofon stumm geschaltet → `alsamixer`, F4, `M` zum Entstummen |
| Keine Zählungen in der ersten Minute | Hintergrund wird gelernt (`warmup_frames`) |
| Zählung doppelt | Fahrzeug zerfällt in zwei Objekte → [Detektor abstimmen](justage.md#detektor-abstimmen) |
| Geschwindigkeit fehlt („–“) | Objekt war nicht in ≥ 3 Bildern vollständig sichtbar bzw. legte < `min_track_length_m` zurück. Zähllinie/Bereich mittiger legen |
| Konfigurationsfehler beim Start | Meldung nennt Schlüssel und erwarteten Wert. `show-config` zeigt das Ergebnis |
| `report` zeigt keine Daten | Dienst schreibt nur alle 5 min. Pfad der Datenbank prüfen (`--db`) |

Ausführliche Ausgaben: `hupometer -v <befehl>` (zeigt jedes
Fahrzeug und jede Hupe im Log).
