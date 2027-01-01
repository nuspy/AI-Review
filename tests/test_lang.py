"""La lingua: ogni testo ha il suo inglese, e comandi, risposte e documenti escono nella lingua scelta."""
import json
import re
from pathlib import Path

import pytest
from lang_texts import texts

from aigit import cli, lang


@pytest.fixture
def english(monkeypatch):
    monkeypatch.setenv("AIGIT_LANG", "en")
    monkeypatch.setitem(lang._now, "lang", "")
    yield
    lang._now["lang"] = ""


def test_every_text_has_its_english():
    known = {*lang.catalogue("en"), *(Path(__file__).parent / "lang_same.txt").read_text(encoding="utf-8").splitlines()}        # lang_same: uguali nelle due lingue, o non sono testi per una persona
    missing = {s: where for s, where in texts().items() if s not in known}
    assert not missing, f"{len(missing)} testi senza inglese in src/aigit/lang/en.json: {dict(list(missing.items())[:10])}"


def test_the_english_keeps_the_places_for_names_and_numbers():
    slots = lambda s: sorted(set(re.findall(r"\{\d+\}", s)))  # noqa: E731
    assert not [k for k, v in lang.catalogue("en").items() if slots(k) != slots(v) or not v.strip()]


def test_texts_with_names_and_numbers_come_out_in_english_and_others_stay(english):
    known = lang.catalogue("en")
    whole = next(k for k in known if re.fullmatch(r"[^{}]*\{0\}[^{}]{12,}", k))
    assert lang.tr(whole.replace("{0}", "7")) == known[whole].replace("{0}", "7")
    assert lang.tr("  Impostazioni\n") == "  Settings\n"
    assert lang.tr("una frase scritta da altri, che nessuno conosce, errore") == "una frase scritta da altri, che nessuno conosce, errore"
    assert lang.tree({"status": "aperto", "message": "Impostazioni", "code": "Impostazioni"}) == {"status": "aperto", "message": "Settings", "code": "Impostazioni"}
    assert lang.document("# Impostazioni\n```\nImpostazioni\n```") == "# Settings\n```\nImpostazioni\n```"
    assert lang.asked_of_model("short sentence (Italian)") == "short sentence (English)"


def test_the_command_chooses_the_language(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("AIGIT_LANG")
    monkeypatch.setenv("AIGIT_HOME", str(tmp_path))
    monkeypatch.setitem(lang._now, "lang", "")
    assert cli.main(["lang", "en", "--json"]) == 0 and json.loads(capsys.readouterr().out)["language"] == "en"
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    said = capsys.readouterr().out
    assert "language" in said and not re.search(r"[àèéìòù]|\bche\b", said)
    assert cli.main(["lang", "it"]) == 0 and "Italiano" in capsys.readouterr().out
