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

## Offen

- Nie auf einem echten Raspberry Pi 2 mit Kamera und Mikrofon gelaufen. Die
  Bildrate von 10–15 fps ist hochgerechnet, nicht gemessen.
- Noch nicht auf GitHub. Die Klon-URL in `README.md` und
  `docs/installation.md` enthält den Platzhalter `<benutzer>`.
- Der CI-Workflow ist noch nie auf GitHub gelaufen.
- Autor in `LICENSE` und `pyproject.toml` ist nur "Daniel".

## Nächste Schritte

1. Auf dem Pi installieren, `hupometer check` und `hupometer preview`
   ausführen, echte Bildrate messen.
2. Repo auf GitHub anlegen, Platzhalter `<benutzer>` ersetzen, CI prüfen.
