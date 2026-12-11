# Genauigkeit, Grenzen und Leistung

## Genauigkeit und Grenzen

Ehrliche Erwartung bei guter Montage:

- **Zählung:** typischerweise ±5–10 % bei Tageslicht. Fehlerquellen sind
  Fahrzeuge, die sich verdecken oder dicht hintereinander fahren (werden zu
  einem verschmolzen), Stau (stehende Fahrzeuge werden zum Hintergrund),
  starker Regen und Schneefall.
- **Nacht:** Der Nachtmodus zählt Fahrzeuge an ihren Lichtern
  ([Nachtmodus](justage.md#nachtmodus)). Auf zwei Testaufnahmen einer
  USB-Webcam (2 und 5 Minuten, Stadtstraße) zählte er 6 Fahrzeuge bei 6
  tatsächlichen und 20 bei etwa 19, nach Augenschein geprüft. Ohne
  Nachtmodus waren es auf denselben Aufnahmen 16 bzw. 39 Zählungen.
  Fahrzeuge ohne Licht und Fußgänger zählt er nicht, Radfahrer nur mit
  Lampe. Spiegelungen auf nasser Fahrbahn sind noch nicht getestet. Die
  Klasse ist nachts `unbekannt`. Das Tempo misst er an den Lichtern statt
  am Aufstandspunkt; in der Synthetik-Prüfung wich es um bis zu 8 % ab.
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
([Geschwindigkeit kalibrieren](justage.md#geschwindigkeit-kalibrieren)).

## Leistung auf dem Pi 2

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
