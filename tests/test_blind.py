"""Chi non sa della modifica spiega le righe vecchie; se la modifica ne toglie lo scopo non passa."""
from __future__ import annotations

import subprocess

from aigit import blind

OLD = "import os\n\n\ndef size(raw):\n    # the loader narrows to half\n    return raw.nbytes // 2, raw.dst_bytes\n\n\ndef b():\n    return 1\n"


class Model:
    def __init__(self, verdict="good", points=()):
        self.asked, self.out = [], {"verdict": verdict, "points": list(points)}

    def complete_json(self, role, system, prompt, valid, **_):
        self.asked.append((system, prompt))
        return valid(self.out if "<patch>" in prompt else {"lines": [{"line": 1, "gives": "meta'", "why": "il caricatore dimezza"}]}), None


def test_only_the_lines_really_replaced_are_explained():
    new = OLD.replace("import os\n", "import sys\n").replace("# the loader narrows to half", "# x").replace(" // 2", "")
    assert blind.gone(OLD, new) == [(6, "    return raw.nbytes // 2, raw.dst_bytes")]
    moved = "def b():\n    return 1\n\n\n" + OLD.replace("def b():\n    return 1\n", "")
    assert blind.gone(OLD, moved) == []


def test_the_first_question_does_not_know_about_the_change_and_a_lost_purpose_stops_it(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "m.py").write_text(OLD)
    (tmp_path / "loader.cpp").write_text("want = kind == 3 ? dst_bytes : 0;\n")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True, capture_output=True)
    new, diff = OLD.replace(" // 2", ""), "-    return raw.nbytes // 2\n+    return raw.nbytes\n"
    m = Model("bad", [{"line": 1, "purpose_kept": False, "who_is_right": "old", "why": "il caricatore dimezza", "breaks": "conta il doppio"}, {"line": 2, "who_is_right": "patch", "why": "altro"}])
    kept, said = blind.look(m, {}, tmp_path, {"m.py": OLD}, {"m.py": new}, diff, lambda t: t)
    assert kept is False and "conta il doppio" in said and "altro" not in said
    first, second = m.asked
    assert "patch" not in first[0].lower() and "+    return" not in first[1] and "loader.cpp:1:want" in first[1]            # anche chi legge il valore in un altro linguaggio
    assert "il caricatore dimezza" in second[1] and "<patch>" in second[1]
    assert blind.look(Model(), {}, tmp_path, {"m.py": OLD}, {"m.py": new}, diff, lambda t: t)[0] is True


def test_a_change_that_only_adds_has_nothing_to_explain(tmp_path):
    m = Model()
    assert blind.look(m, {}, tmp_path, {"m.py": OLD, "n.py": None}, {"m.py": OLD + "\n\nX = 1\n", "n.py": "Y = 1\n"}, "", lambda t: t)[0] is None and not m.asked
