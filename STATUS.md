# Stand

Stand: 2026-12-11

## Erledigt

- Erster Entwurf aus einer claude.ai-Sitzung übernommen und in `hupometer`
  umbenannt (Paket, Befehl, Dienst, Pfade `/etc/hupometer`,
  `/var/lib/hupometer`, Dienstbenutzer `hupometer`).
- README aufgeteilt: Überblick im README, Anleitungen in `docs/`.
- Lizenz (MIT), CHANGELOG, CI (ruff, pytest mit aktuellen Versionen und mit
  den Bookworm-Versionen), `uv.lock`.
- 28 Tests laufen am PC grün, mit Python 3.13 und mit Python 3.11,
  numpy 1.24.0, OpenCV 4.6.0.
- Auf GitHub als privates Repo `danielmader/hupometer`, Arbeit direkt auf
  `main` (Daniel, 2026-12-11: vorerst kein `testing`).

## Offen

- Nie auf einem echten Raspberry Pi 2 mit Kamera und Mikrofon gelaufen. Die
  Bildrate von 10–15 fps ist hochgerechnet, nicht gemessen.
- Das Repo `danielmader/hupometer` ist privat. Öffentlich machen entscheidet
  Daniel. Solange es privat ist, braucht `git clone` auf dem Pi eine
  Anmeldung bei GitHub.

## Nächste Schritte

1. Auf dem Pi installieren, `hupometer check` und `hupometer preview`
   ausführen, echte Bildrate messen.
