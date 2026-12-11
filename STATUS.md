# Stand

Stand: 2026-12-11

## Erledigt

- Erster Entwurf aus einer claude.ai-Sitzung übernommen und in `hupometer`
  umbenannt (Paket, Befehl, Dienst, Pfade `/etc/hupometer`,
  `/var/lib/hupometer`, Dienstbenutzer `hupometer`).
- README aufgeteilt: Überblick im README, Anleitungen in `docs/`.
- Lizenz (MIT), CHANGELOG, CI (ruff, pytest mit aktuellen Versionen und mit
  den Bookworm-Versionen), `uv.lock`.
- 49 Tests laufen am PC grün, mit Python 3.13 und mit Python 3.11,
  numpy 1.24.0, OpenCV 4.6.0.
- Auf GitHub als privates Repo `danielmader/hupometer`, Arbeit direkt auf
  `main` (Daniel, 2026-12-11: vorerst kein `testing`).
- Kamera gewählt: DICOTA D31841 (USB, mit Mikrofon; Daniel, 2026-12-11).
- Nachtmodus (`src/hupometer/video/night.py`): zählt an Scheinwerfern und
  Rücklichtern. Geprüft an zwei Nachtaufnahmen außerhalb des Repos
  (`TrafficCounting/aufnahmen/nacht-2026-12-11-1928.mkv` und `-1948.mkv`,
  Daniel behält sie bis auf Weiteres für Tests): 6 von 6 bzw. 20 Zählungen
  bei etwa 19 Verkehrsteilnehmern; ohne Nachtmodus 16 bzw. 39.

## Offen

- Nie auf einem echten Raspberry Pi 2 mit Kamera und Mikrofon gelaufen. Die
  Bildrate von 10–15 fps ist hochgerechnet, nicht gemessen.
- Nachtmodus nicht geprüft bei Regen (Spiegelungen auf nasser Fahrbahn) und
  in der Dämmerung (Umschaltschwellen `enter_below`/`leave_above` sind
  geschätzt, nicht an einer Aufnahme über den Sonnenuntergang gemessen).
- Das Repo `danielmader/hupometer` ist privat. Öffentlich machen entscheidet
  Daniel. Solange es privat ist, braucht `git clone` auf dem Pi eine
  Anmeldung bei GitHub.

## Nächste Schritte

1. Auf dem Pi installieren, `hupometer check` und `hupometer preview`
   ausführen, echte Bildrate messen.
