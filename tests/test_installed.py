"""Il codice delle librerie chiamate: si legge da quelle installate, seguendo i nomi riesportati."""
from __future__ import annotations

import pytest

from aigit import installed


@pytest.fixture
def places(tmp_path, monkeypatch):
    libs, std, repo = tmp_path / "libs", tmp_path / "std", tmp_path / "repo"
    (libs / "wave" / "inner").mkdir(parents=True)
    std.mkdir()
    (repo / "mine").mkdir(parents=True)
    (libs / "wave" / "__init__.py").write_text("from .audio import spectrum\nfrom .inner import Deep as Shown\n")
    (libs / "wave" / "audio.py").write_text("def spectrum(x, padding=0):\n    'adds padding'\n    return x + [0] * padding\n")
    (libs / "wave" / "inner" / "__init__.py").write_text("from .core import Deep\n")
    (libs / "wave" / "inner" / "core.py").write_text("class Deep:\n    def go(self):\n        return 'go'\n" + "    x = 1\n" * 200)
    (std / "shelf.py").write_text("def move(a, b):\n    return b\n")
    (repo / "mine" / "__init__.py").write_text("def own():\n    return 1\n")
    (repo / "a.py").write_text("import wave as w\nfrom mine import own\n\n\ndef f(x):\n    import shelf\n    from wave import Shown\n    own()\n    shelf.move(x, x)\n    Shown()\n    return w.spectrum(x, padding=3)\n")
    monkeypatch.setattr(installed, "roots", lambda exe: ([libs], [std]))
    return repo


def test_the_called_functions_are_shown_as_installed_and_ours_are_not(places):
    said = installed.source(places, {"fixes": {"python": "py"}}, "a.py", 8, 11)
    assert "wave.spectrum (wave/audio.py)" in said and "[0] * padding" in said            # riesportato dal pacchetto
    assert "wave.Shown (inner/core.py)" in said and said.count("    x = 1") < 100 and "…" in said
    assert "shelf.move (std/shelf.py)" in said and "mine" not in said
    assert said.index("wave.") < said.index("shelf.move")                                  # prima le librerie, poi quella standard


def test_nothing_to_show_is_an_empty_text(places):
    (places / "b.py").write_text("def f(x):\n    return x.go()\n")
    (places / "c.py").write_text("def f(:\n")
    assert installed.source(places, {}, "b.py", 1, 2) == installed.source(places, {}, "c.py", 1, 1) == installed.source(places, {}, "d.js", 1, 1) == ""


def test_the_standard_library_is_found_from_the_virtual_environment(tmp_path):
    (tmp_path / "base" / "Lib").mkdir(parents=True)
    (tmp_path / "base" / "Lib" / "ast.py").write_text("")
    (tmp_path / "env" / "Scripts").mkdir(parents=True)
    (tmp_path / "env" / "Lib" / "site-packages").mkdir(parents=True)
    (tmp_path / "env" / "pyvenv.cfg").write_text(f"home = {tmp_path / 'base'}\n")
    third, standard = installed.roots.__wrapped__(str(tmp_path / "env" / "Scripts" / "python.exe"))
    assert third == [tmp_path / "env" / "Lib" / "site-packages"] and standard == [tmp_path / "base" / "Lib"]
