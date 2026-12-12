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


if __name__ == "__main__":
    nb = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    sys.stdout.buffer.write((json.dumps(strip(nb), ensure_ascii=False, indent=1) + "\n").encode("utf-8"))
