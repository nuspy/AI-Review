from aigit import languages

tidy = languages.of("x.py")

OLD = "import os\n\nX = 1\n\n\ndef f(rows):\n    for r in rows:\n        print(r, os.name)\n"


def test_what_a_correction_leaves_untidy_is_named_with_its_line():
    assert tidy.left(OLD, OLD) == []
    assert "condizione" in tidy.left(OLD, OLD.replace("print(r, os.name)", "print(1 if False else r, os.name)"))[0]
    assert "ciclo (riga 8)" in tidy.left(OLD, OLD.replace("        print", "        import re\n        print"))[0]
    assert "in mezzo al file (riga 4)" in tidy.left(OLD, OLD.replace("X = 1\n", "X = 1\nimport re\n"))[0].replace(" invece che in cima", "")
    assert "globals" in tidy.left(OLD, OLD + "    globals()['Y'] = 1\n")[0]


def test_what_was_already_there_is_not_held_against_it():
    old = OLD.replace("X = 1\n", "X = 1\nimport re\n")
    assert tidy.left(old, old + "    return re\n") == []
    assert tidy.left(None, "import os\nimport re\n\nwhile True:\n    break\n") == []
