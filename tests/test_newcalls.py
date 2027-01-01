"""Le funzioni di fuori che una correzione comincia a usare si controllano sul sistema dove gira il programma."""
from __future__ import annotations

from aigit import newcalls

OLD = "import os\n\n\ndef read(p):\n    os.read(p, 1)\n    return p.readline()\n"
NEW = "import os\nimport select\nfrom mine import own\n\n\ndef read(p):\n    own()\n    select.select([p], [], [], 1)\n    return os.read(p, 9)\n"


class Model:
    def __init__(self, **said):
        self.said, self.asked = said, []

    def complete_json(self, role, system, prompt, valid, **_):
        self.asked.append(prompt)
        return valid({"calls": [{"call": "select.select", "rule": "solo socket", "on": "Windows", **self.said}]}), None


def test_only_what_the_file_did_not_call_before_is_asked(tmp_path):
    (tmp_path / "mine").mkdir()
    assert newcalls.fresh(tmp_path, {"a.py": OLD}, {"a.py": NEW}) == [("a.py", "select.select", 8)]
    m = Model(works=False, sure=True)
    ok, said = newcalls.look(m, {"fixes": {"systems": ["Windows 11", "Linux"]}}, tmp_path, {"a.py": OLD}, {"a.py": NEW}, lambda t: t)
    assert ok is False and "solo socket" in said and "Windows 11, Linux" in m.asked[0]


def test_what_is_recalled_vaguely_does_not_stop_a_change_and_nothing_new_asks_nothing(tmp_path):
    assert newcalls.look(Model(works=False, sure=False), {}, tmp_path, {"a.py": OLD}, {"a.py": NEW}, lambda t: t)[0] is True
    m = Model()
    assert newcalls.look(m, {}, tmp_path, {"a.py": OLD, "b.js": "x"}, {"a.py": OLD + "\n\nos.read(1, 1)\n", "b.js": "y"}, lambda t: t)[0] is None and not m.asked
