"""Git-Filter: gibt ein Notebook ohne Ausgaben weiter (stdin → stdout).

Ausgaben können Kamerabilder enthalten. Mit dem Filter kommt ein Notebook ohne
sie in jeden Commit, auch wenn VS Code sie in der Datei gespeichert hat; die
Datei selbst bleibt, wie sie ist. `.gitattributes` wählt die Notebooks aus.
Einrichten einmal je Klon, im Ordner des Repos:

    git config filter.ohne-ausgaben.clean "python3 notebooks/ohne_ausgaben.py"
    git config filter.ohne-ausgaben.required true
"""

import json
import sys


def strip(nb: dict) -> dict:
    """Entfernt Ausgaben, Zähler, eingefügte Bilder, Zeitstempel und Widgets."""
    nb.get("metadata", {}).pop("widgets", None)
    for cell in nb.get("cells", []):
        if cell.get("cell_type") == "code":
            cell["outputs"] = []
            cell["execution_count"] = None
        cell.pop("attachments", None)
        cell.get("metadata", {}).pop("execution", None)
    return nb


def dump(nb: dict) -> str:
    """Wie VS Code ein Notebook speichert: Schlüssel sortiert, eine Leerstelle
    Einrückung, Zeilenende am Schluss. So ändert Speichern keine Zeile."""
    return json.dumps(nb, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


if __name__ == "__main__":
    try:
        nb = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        if not isinstance(nb, dict):
            raise ValueError("kein JSON-Objekt")
    except ValueError as exc:  # auch UnicodeDecodeError und Konfliktmarken
        sys.exit(f"ohne_ausgaben: kein gültiges Notebook ({exc})")
    sys.stdout.buffer.write(dump(strip(nb)).encode("utf-8"))
