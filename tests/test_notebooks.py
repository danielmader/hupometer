"""Notebooks im Repo tragen keine Ausgaben: Diese können Kamerabilder enthalten."""

import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
FILTER = REPO / "notebooks" / "ohne_ausgaben.py"


def git_env() -> dict[str, str]:
    """Umgebung für git ohne die Einstellungen des Entwicklers (Hooks, Signieren)
    und ohne GIT_DIR, das ein Hook setzen kann."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return env | {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def committed(root: Path = REPO, env: dict[str, str] | None = None) -> dict[str, str]:
    """Notebooks, wie sie in den nächsten Commit kämen (Index), sonst die Dateien.
    Mit eingerichtetem Filter behält die Datei ihre Ausgaben, der Index nicht.
    Nur lesend, daher in der Umgebung des Aufrufers (in einem Hook mit dessen Index)."""

    def run(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=root, env=env, capture_output=True, text=True, encoding="utf-8")

    listed = run("ls-files", "-z", "--", "*.ipynb") if shutil.which("git") else None
    if listed is None or listed.returncode != 0:
        return {str(p.relative_to(root)): p.read_text("utf-8") for p in notebooks(root)}
    found = {}
    for name in dict.fromkeys(n for n in listed.stdout.split("\0") if n):  # bei Konflikten mehrfach gelistet
        shown = run("show", f":0:{name}")
        assert shown.returncode == 0, f"{name} nicht im Index lesbar (Konflikt?): {shown.stderr.strip()}"
        found[name] = shown.stdout
    return found


def load_filter():
    spec = importlib.util.spec_from_file_location("ohne_ausgaben", FILTER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def notebooks(root: Path) -> list[Path]:
    """Alle .ipynb unter ``root``, ohne versteckte Ordner wie .venv oder .ipynb_checkpoints."""
    return sorted(
        p for p in root.rglob("*.ipynb") if not any(part.startswith(".") for part in p.relative_to(root).parts)
    )


def leftovers(nb: dict) -> list[str]:
    """Was in einem Notebook gespeichert ist, aber nicht ins Repo gehört."""
    found = ["Widgets"] if nb.get("metadata", {}).get("widgets") else []
    for i, cell in enumerate(nb["cells"]):
        if cell.get("outputs"):
            found.append(f"Zelle {i}: Ausgaben")
        if cell.get("execution_count") is not None:
            found.append(f"Zelle {i}: Ausführungszähler")
        if cell.get("attachments"):
            found.append(f"Zelle {i}: eingefügte Bilder")
        if "data:image" in "".join(cell.get("source", [])):
            found.append(f"Zelle {i}: Bild im Text")
    return found


def with_everything() -> dict:
    """Notebook mit allem, was nicht ins Repo gehört."""
    cells = [
        {
            "cell_type": "code",
            "execution_count": 3,
            "metadata": {"execution": {"iopub.status.idle": "2026-12-12T19:00:00Z"}},
            "outputs": [{"output_type": "display_data", "data": {"image/jpeg": "..."}}],
            "source": ["x = 1"],
        },
        {"cell_type": "markdown", "attachments": {"bild.png": {"image/png": "..."}}, "metadata": {}, "source": []},
    ]
    return {"cells": cells, "metadata": {"widgets": {"state": {}}}, "nbformat": 4, "nbformat_minor": 5}


def test_the_repo_has_notebooks():
    assert committed(), "kein Notebook gefunden: Dann prüft der nächste Test nichts"


@pytest.mark.parametrize("name", sorted(committed()))
def test_notebooks_are_committed_without_outputs_as_the_filter_writes_them(name):
    text = committed()[name]
    assert leftovers(json.loads(text)) == [], "Filter einrichten (docs/entwicklung.md) oder „Clear All Outputs“"
    # wie VS Code und der Filter schreiben: sonst ändert das erste Speichern jede Zeile
    assert load_filter().dump(json.loads(text)) == text


def test_outputs_attachments_and_counters_are_found(tmp_path):
    nb = with_everything()
    nb["cells"].append({"cell_type": "markdown", "metadata": {}, "source": ["![x](data:image/png;base64,AAAA)"]})
    assert leftovers(nb) == [
        "Widgets",
        "Zelle 0: Ausgaben",
        "Zelle 0: Ausführungszähler",
        "Zelle 1: eingefügte Bilder",
        "Zelle 2: Bild im Text",
    ]
    hidden = tmp_path / ".ipynb_checkpoints"
    hidden.mkdir()
    (hidden / "y.ipynb").write_text("{}", "utf-8")
    (tmp_path / "x.ipynb").write_text("{}", "utf-8")
    assert notebooks(tmp_path) == [tmp_path / "x.ipynb"]


def test_the_filter_removes_outputs_and_keeps_the_code():
    clean = load_filter().strip(with_everything())
    assert leftovers(clean) == []
    assert clean["cells"][0]["source"] == ["x = 1"] and clean["cells"][0]["metadata"] == {}


@pytest.mark.skipif(shutil.which("git") is None, reason="ohne git")
def test_a_commit_takes_the_notebook_without_outputs(tmp_path):
    """Der Filter aus .gitattributes wirkt beim Commit, auch wenn die Datei Ausgaben hat."""

    def git(*args: str) -> str:
        done = subprocess.run(["git", *args], cwd=tmp_path, env=git_env(), check=True, capture_output=True, text=True)
        return done.stdout

    git("init", "-q")
    (tmp_path / "notebooks").mkdir()
    shutil.copy(REPO / ".gitattributes", tmp_path / ".gitattributes")
    shutil.copy(FILTER, tmp_path / "notebooks" / FILTER.name)
    for key, value in (("clean", f"python3 notebooks/{FILTER.name}"), ("required", "true")):
        git("config", f"filter.ohne-ausgaben.{key}", value)
    (tmp_path / "notebooks" / "x.ipynb").write_text(json.dumps(with_everything()), "utf-8")
    git("add", ".")
    git("-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "--no-verify", "-qm", "x")
    assert leftovers(json.loads(git("show", "HEAD:notebooks/x.ipynb"))) == []
    assert leftovers(json.loads((tmp_path / "notebooks" / "x.ipynb").read_text("utf-8"))) != []  # Datei bleibt


@pytest.mark.parametrize("text", ["<<<<<<< HEAD\n", "[]"])
def test_the_filter_names_a_broken_notebook_in_one_line(text):
    done = subprocess.run(["python3", str(FILTER)], input=text, capture_output=True, text=True)
    assert done.returncode == 1
    assert "Traceback" not in done.stderr and "kein gültiges Notebook" in done.stderr


@pytest.mark.skipif(shutil.which("git") is None, reason="ohne git")
def test_notebooks_with_umlauts_and_spaces_are_read_from_the_index(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, env=git_env(), check=True)
    for name in ("Zählung.ipynb", "a b.ipynb"):
        (tmp_path / name).write_text('{"cells": []}\n', "utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, env=git_env(), check=True)
    assert committed(tmp_path, git_env()) == {"Zählung.ipynb": '{"cells": []}\n', "a b.ipynb": '{"cells": []}\n'}
