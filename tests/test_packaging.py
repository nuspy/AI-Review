"""Ogni libreria esterna importata dal codice deve essere dichiarata in pyproject (difetto trovato installando con pipx: mancava tomli su Python 3.10)."""
import ast
import re
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "aigit"
PYPROJECT = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8")
# nome dell'import -> nome del pacchetto
DIST = {"yaml": "pyyaml", "tree_sitter": "tree-sitter"}


def _declared() -> set[str]:
    names = set(re.findall(r'"([A-Za-z0-9_.-]+)(?=[<>=!;\s"\[])', PYPROJECT))
    return {n.lower().replace("_", "-") for n in names}


def _imports() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for f in SRC.rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module] if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module else []
            for m in mods:
                top = m.split(".")[0]
                if top not in sys.stdlib_module_names and top not in ("aigit", "tomllib"):   # tomllib: libreria standard da 3.11, tomli prima
                    found.setdefault(top, set()).add(str(f.relative_to(SRC)))
    return found


def test_every_third_party_import_is_declared():
    declared = _declared()
    missing = {}
    for top, files in _imports().items():
        dist = DIST.get(top, top).lower().replace("_", "-")
        if dist not in declared:
            missing[top] = sorted(files)[:3]
    assert not missing, f"importati ma non dichiarati in pyproject.toml: {missing}"


def test_tomli_is_declared_for_python_310():
    assert re.search(r'"tomli[^"]*python_version\s*<\s*\'3\.11\'', PYPROJECT)


def test_frozen_build_calls_itself_and_finds_python_on_the_path(monkeypatch):
    from aigit import hooks, runtime
    assert runtime.self_command()[-2:] == ["-m", "aigit"] and runtime.python_exe() == sys.executable
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Programmi\aigit\aigit.exe")
    assert runtime.self_command() == [r"C:\Programmi\aigit\aigit.exe"]
    assert 'aigit.exe" hook pre-push' in hooks._script("pre-push") and "-m aigit" not in hooks._script("pre-push")
    monkeypatch.setattr("shutil.which", lambda n: "/usr/bin/python3" if n == "python3" else None)
    assert runtime.python_exe() == "/usr/bin/python3"
    monkeypatch.setattr("shutil.which", lambda n: None)
    assert runtime.python_exe() is None
