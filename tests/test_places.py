"""Ritrovare un pezzo di codice dopo che il file e' cambiato."""
import random

import pytest

from aigit import places

OLD = "import os\n\n\ndef a(x):\n    y = x\n    return y\n\n\ndef b(x):\n    z = x + 1\n    print(z)\n    return z\n"


@pytest.mark.parametrize("new, span, state", [
    (OLD, (9, 12), places.SAME),
    ("# una riga in piu'\n" + OLD, (10, 13), places.SAME),
    (OLD.replace("import os\n", ""), (8, 11), places.SAME),
    (OLD.replace("    y = x\n", "    y = x\n    y += 1\n    y -= 1\n"), (11, 14), places.SAME),
    (OLD.replace("z = x + 1", "z = x + 2"), (9, 12), places.TOUCHED),
    (OLD.replace("    print(z)\n", ""), (9, 11), places.TOUCHED),
    (OLD.replace("    print(z)\n", "    print(z)\n    print(z)\n"), (9, 13), places.TOUCHED),
    (OLD[:OLD.index("def b")], (0, 0), places.GONE),
])
def test_follow(new, span, state):
    a, b, s = places.follow(OLD, new, 9, 12)
    assert ((a, b), s) == (span, state)


def test_one_rewritten_line_is_still_its_place():
    assert places.follow(OLD, OLD.replace("z = x + 1", "z = x + 100"), 10, 10) == (10, 10, places.TOUCHED)
    assert places.follow(OLD, OLD.replace("    z = x + 1\n", "    # somma\n    z = (x + 1)\n"), 10, 10) == (11, 11, places.TOUCHED)
    assert places.follow(OLD, OLD.replace("    z = x + 1\n", ""), 10, 10)[2] == places.GONE


def test_a_function_moved_to_another_file_is_found_and_two_equal_ones_are_not_guessed(tmp_path):
    body = OLD[OLD.index("def b"):]
    (tmp_path / "m.py").write_text(OLD[:OLD.index("def b")])
    (tmp_path / "n.py").write_text("# nuovo posto\n\n" + body)
    p = places.Finder(tmp_path, ["m.py", "n.py"]).locate("m.py", OLD, 9, 12)
    assert p == places.Place("n.py", 3, 6, places.SAME, True)
    (tmp_path / "o.py").write_text(body)
    assert places.Finder(tmp_path, ["m.py", "n.py", "o.py"]).locate("m.py", OLD, 9, 12).state == places.GONE
    (tmp_path / "m.py").unlink()
    (tmp_path / "o.py").unlink()
    assert places.Finder(tmp_path, ["n.py"]).locate("m.py", OLD, 9, 12).file == "n.py"                          # file rinominato


def test_reordered_functions_keep_their_place(tmp_path):
    parts = ["def f%d(x):\n    k = x * %d\n    print(k)\n    return k\n\n" % (i, i) for i in range(30)]
    old = "".join(parts)
    rng = random.Random(3)
    for _ in range(20):
        mixed = parts[:]
        rng.shuffle(mixed)
        new = "".join(mixed)
        (tmp_path / "m.py").write_text(new)
        finder = places.Finder(tmp_path, [])
        for i in range(30):
            at = old[:old.index(f"def f{i}(")].count("\n") + 1
            want = new[:new.index(f"def f{i}(")].count("\n") + 1
            p = finder.locate("m.py", old, at, at + 3)
            assert (p.start, p.end, p.state) == (want, want + 3, places.SAME)


def test_merge_joins_what_is_apart_and_refuses_what_is_not():
    mine = OLD.replace("    print(z)\n", "")
    assert places.merge(OLD, mine, "# su\n" + OLD) == "# su\n" + mine
    assert places.merge(OLD, mine, OLD.replace("print(z)", "print(z, 1)")) is None
    assert places.merge(OLD, mine, mine) == mine and places.merge(OLD, mine, OLD) == mine


def test_changed_spans():
    assert places.changed_spans(OLD, OLD.replace("    print(z)\n", "")) == [(11, 11)]
    assert places.changed_spans(OLD, OLD.replace("    y = x\n", "    y = x\n    q = 1\n")) == [(5, 6)]
    assert places.changed_spans(OLD, OLD) == []
