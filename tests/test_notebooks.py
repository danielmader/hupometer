"""Notebooks im Repo tragen keine Ausgaben: Diese können Kamerabilder enthalten."""

import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


def notebooks(root: Path) -> list[Path]:
    """Alle .ipynb unter ``root``, ohne versteckte Ordner wie .venv oder .ipynb_checkpoints."""
    return sorted(
        p for p in root.rglob("*.ipynb") if not any(part.startswith(".") for part in p.relative_to(root).parts)
    )


def leftovers(path: Path) -> list[str]:
    """Was in einem Notebook gespeichert ist, aber nicht ins Repo gehört."""
    found = []
    for i, cell in enumerate(json.loads(path.read_text("utf-8"))["cells"]):
        if cell.get("outputs"):
            found.append(f"Zelle {i}: Ausgaben")
        if cell.get("execution_count") is not None:
            found.append(f"Zelle {i}: Ausführungszähler")
        if cell.get("attachments"):
            found.append(f"Zelle {i}: eingefügte Bilder")
    return found


def test_the_repo_has_notebooks():
    assert notebooks(REPO), "kein Notebook gefunden: Dann prüft der nächste Test nichts"


@pytest.mark.parametrize("path", notebooks(REPO), ids=lambda p: str(p.relative_to(REPO)))
def test_notebooks_are_saved_without_outputs(path):
    assert leftovers(path) == [], "in VS Code „Clear All Outputs“, dann speichern"


def test_outputs_attachments_and_counters_are_found(tmp_path):
    cells = [
        {"cell_type": "code", "execution_count": 3, "outputs": [{"output_type": "display_data", "data": {}}]},
        {"cell_type": "markdown", "attachments": {"bild.png": {"image/png": "..."}}, "source": []},
        {"cell_type": "code", "execution_count": None, "outputs": []},
    ]
    nb = tmp_path / "x.ipynb"
    nb.write_text(json.dumps({"cells": cells}), "utf-8")
    assert leftovers(nb) == ["Zelle 0: Ausgaben", "Zelle 0: Ausführungszähler", "Zelle 1: eingefügte Bilder"]
    hidden = tmp_path / ".ipynb_checkpoints"
    hidden.mkdir()
    (hidden / "y.ipynb").write_text("{}", "utf-8")
    assert notebooks(tmp_path) == [nb]
