"""Correzioni LLM su piu' file: validazione delle modifiche, verifica in copia temporanea, applicazione con approvazione."""
import json
import subprocess
from pathlib import Path

import pytest

from aigit import fixes, gitutil
from aigit import scope as scopemod
from aigit.llm import LlmGateway
from aigit.llm.gateway import LlmBadResponse
from aigit.pipeline import run_review
from aigit.store import Store
from test_llm import _sh, configure

CALC = "def add(a, b):\n    unused = 1\n    return a + b\n"
APP = "from calc import add\n\n\ndef main():\n    return add(1, 2)\n"
TEST = "from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"


class FixFake:
    """Trasporto finto: risponde alla richiesta di correzione con le risposte in coda, al secondo parere con `recheck`."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls: list[dict] = []
        self.recheck = "resolved"

    def __call__(self, url, headers, body, timeout):
        system, user = body["messages"][0]["content"], body["messages"][1]["content"]
        self.calls.append({"system": system, "user": user})
        if "fixing the reported problems" in system:
            out = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        else:
            out = {"verdict": self.recheck, "confidence": 0.9, "reason": "ok"}
        return {"model": "fake", "choices": [{"message": {"content": out if isinstance(out, str) else json.dumps(out)}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5}}


@pytest.fixture
def proj(tmp_path):
    w = tmp_path / "w"
    (w / "tests").mkdir(parents=True)
    (w / "calc.py").write_text(CALC)
    (w / "app.py").write_text(APP)
    (w / "tests" / "test_calc.py").write_text(TEST)
    (w / ".env").write_text("TOKEN=abc\n")
    _sh(w, "init", "-q", "-b", "main")
    _sh(w, "config", "user.email", "t@t")
    _sh(w, "config", "user.name", "t")
    _sh(w, "config", "core.autocrlf", "false")
    _sh(w, "add", "-A")
    _sh(w, "commit", "-qm", "one")
    return w


def _setup(proj, tmp_path, fake):
    cfg = configure(proj, tmp_path)
    cfg["fixes"]["test_timeout_s"] = 120
    store = Store(proj)
    out = run_review(store, scopemod.build(proj, "all"), cfg, with_deps=False, with_llm=False)
    rows = [r for r in store.finding_dicts(out.review_id) if r["rule_id"] == "F841"]
    assert len(rows) == 1, [r["rule_id"] for r in store.finding_dicts(out.review_id)]
    return cfg, store, rows[0], LlmGateway(cfg, store, transport=fake), out.review_id


GOOD = {"explanation": "tolgo la variabile inutilizzata",
        "edits": [{"file": "calc.py", "old": "    unused = 1\n", "new": ""}]}


def test_verified_multi_file_fix_creates_new_file_and_leaves_project_untouched(proj, tmp_path):
    multi = {"explanation": "tolgo la variabile; annoto il chiamante; nuovo file di note",
             "edits": [{"file": "calc.py", "old": "    unused = 1\n", "new": ""},
                       {"file": "app.py", "old": "    return add(1, 2)\n", "new": "    return add(1, 2)  # somma\n"},
                       {"file": "NOTES.md", "old": "", "new": "# note\n"}]}
    fake = FixFake(multi)
    cfg, store, f, gw, rid = _setup(proj, tmp_path, fake)
    before = {p: (proj / p).read_bytes() for p in ("calc.py", "app.py")}
    p = fixes.propose_fix(store, gw, cfg, proj, f, review_id=rid)
    assert p.files == ["NOTES.md", "app.py", "calc.py"]
    assert "--- /dev/null" in p.diff and "-    unused = 1" in p.diff and "+    return add(1, 2)  # somma" in p.diff
    ck = {c["name"]: c for c in p.checks}
    assert ck["sintassi"]["ok"] is True and ck["problema risolto"]["ok"] is True
    assert ck["nessun problema nuovo"]["ok"] is True and ck["test"]["ok"] is True, ck["test"]
    assert p.verification == "verified"
    # nulla e' cambiato nel progetto, e la copia temporanea e' sparita
    assert {k: (proj / k).read_bytes() for k in before} == before and not (proj / "NOTES.md").exists()
    # il codice di app.py (un chiamante) e' stato mostrato al modello come contesto
    assert "<related" in fake.calls[0]["user"] and "app.py" in fake.calls[0]["user"]
    assert store.get_fix(p.fix_id)["verification"] == "verified"


def test_apply_writes_files_keeps_crlf_never_commits_and_checks_hashes(proj, tmp_path):
    (proj / "calc.py").write_bytes(CALC.replace("\n", "\r\n").encode())
    subprocess.run(["git", "commit", "-qam", "crlf"], cwd=proj, capture_output=True)   # niente da committare se gia' CRLF
    fake = FixFake(GOOD)
    cfg, store, f, gw, rid = _setup(proj, tmp_path, fake)
    p = fixes.propose_fix(store, gw, cfg, proj, f, review_id=rid)
    assert p.verification == "verified"
    head = gitutil.git(proj, "rev-parse", "HEAD").strip()
    assert fixes.apply_fix(store, proj, p.fix_id, cfg, commit=False) == ["calc.py"]
    assert (proj / "calc.py").read_bytes() == b"def add(a, b):\r\n    return a + b\r\n"       # fine riga CRLF mantenuta
    assert gitutil.git(proj, "rev-parse", "HEAD").strip() == head                              # nessun commit
    assert "calc.py" in gitutil.git(proj, "status", "--porcelain")
    with pytest.raises(ValueError, match="gia' stata applicata"):
        fixes.apply_fix(store, proj, p.fix_id, cfg)


def test_apply_follows_a_file_that_changed_elsewhere_and_refuses_when_the_same_code_changed(proj, tmp_path):
    cfg, store, f, gw, rid = _setup(proj, tmp_path, FixFake(GOOD))
    p = fixes.propose_fix(store, gw, cfg, proj, f, review_id=rid, verify=False)
    assert p.verification == "unverified"
    (proj / "calc.py").write_text("# in cima\n\n" + CALC)
    with pytest.raises(ValueError, match="unverified"):
        fixes.apply_fix(store, proj, p.fix_id, {**cfg, "fixes": {**cfg["fixes"], "verify": False, "commit": False}})      # non verificata: serve --force
    (proj / "calc.py").write_text(CALC.replace("unused = 1", "unused = 7"))
    with pytest.raises(ValueError, match="e' cambiato|è cambiato"):
        fixes.apply_fix(store, proj, p.fix_id, cfg, force=True, commit=False)
    assert "unused = 7" in (proj / "calc.py").read_text()
    (proj / "calc.py").write_text("# in cima\n\n" + CALC)
    assert fixes.apply_fix(store, proj, p.fix_id, cfg, commit=False) == ["calc.py"]                                  # riportata sul codice di oggi e provata di nuovo
    assert (proj / "calc.py").read_text() == "# in cima\n\ndef add(a, b):\n    return a + b\n"


def test_syntax_error_in_fix_is_failed_and_needs_force(proj, tmp_path):
    bad = {"explanation": "x", "edits": [{"file": "calc.py", "old": "def add(a, b):\n", "new": "def add(a, b)\n"}]}
    cfg, store, f, gw, rid = _setup(proj, tmp_path, FixFake(bad))
    p = fixes.propose_fix(store, gw, cfg, proj, f, review_id=rid)
    assert p.verification == "failed" and p.checks[0]["name"] == "sintassi" and p.checks[0]["ok"] is False
    with pytest.raises(ValueError, match="--force"):
        fixes.apply_fix(store, proj, p.fix_id, cfg)


def test_fix_that_breaks_tests_is_failed(proj, tmp_path):
    bad = {"explanation": "x", "edits": [{"file": "calc.py", "old": "    unused = 1\n    return a + b\n",
                                           "new": "    return a - b\n"}]}
    cfg, store, f, gw, rid = _setup(proj, tmp_path, FixFake(bad))
    p = fixes.propose_fix(store, gw, cfg, proj, f, review_id=rid)
    ck = {c["name"]: c for c in p.checks}
    assert ck["problema risolto"]["ok"] is True and ck["test"]["ok"] is False and p.verification == "failed"


def test_fix_that_does_not_remove_the_problem_is_failed(proj, tmp_path):
    noop = {"explanation": "x", "edits": [{"file": "calc.py", "old": "    unused = 1\n", "new": "    unused = 2\n"}]}
    cfg, store, f, gw, rid = _setup(proj, tmp_path, FixFake(noop))
    p = fixes.propose_fix(store, gw, cfg, proj, f, review_id=rid)
    assert p.verification == "failed" and {c["name"]: c["ok"] for c in p.checks}["problema risolto"] is False


def test_tests_already_failing_before_do_not_blame_the_fix(proj, tmp_path):
    (proj / "tests" / "test_calc.py").write_text(TEST.replace("== 3", "== 99"))
    _sh(proj, "commit", "-qam", "test rotto")
    cfg, store, f, gw, rid = _setup(proj, tmp_path, FixFake(GOOD))
    p = fixes.propose_fix(store, gw, cfg, proj, f, review_id=rid)
    ck = {c["name"]: c for c in p.checks}
    assert ck["test"]["ok"] is None and "gia' prima" in ck["test"]["detail"] and p.verification == "partial"


def test_a_test_that_fails_once_by_itself_does_not_blame_the_fix(proj, tmp_path):
    seen = (tmp_path / "once").as_posix()
    (proj / "tests" / "test_calc.py").write_text(TEST + f"    import pathlib\n    p = pathlib.Path({seen!r})\n    first = not p.exists()\n    p.write_text('x')\n    assert not first\n")
    _sh(proj, "commit", "-qam", "test che ogni tanto fallisce")
    cfg, store, f, gw, rid = _setup(proj, tmp_path, FixFake(GOOD))
    p = fixes.propose_fix(store, gw, cfg, proj, f, review_id=rid)
    ck = {c["name"]: c for c in p.checks}
    assert ck["test"]["ok"] is True and "secondo tentativo" in ck["test"]["detail"]


def test_old_text_that_does_not_match_is_retried_with_the_reason(proj, tmp_path):
    wrong = {"explanation": "x", "edits": [{"file": "calc.py", "old": "    nonexistent = 1\n", "new": ""}]}
    fake = FixFake(wrong, GOOD)
    cfg, store, f, gw, rid = _setup(proj, tmp_path, fake)
    p = fixes.propose_fix(store, gw, cfg, proj, f, review_id=rid, verify=False)
    fix_calls = [c for c in fake.calls if "fixing the reported" in c["system"]]
    assert len(fix_calls) == 2 and "compare 0 volte" in fix_calls[1]["user"] and p.files == ["calc.py"]
    both_wrong = FixFake(wrong)
    cfg, store, f, gw, rid = _setup(proj, tmp_path, both_wrong)
    with pytest.raises(LlmBadResponse):
        fixes.propose_fix(store, gw, cfg, proj, f, review_id=rid, verify=False)


def test_line_number_prefix_copied_from_the_prompt_is_tolerated(proj):
    new, _ = fixes.apply_edits(proj, [{"file": "calc.py", "old": "    2|     unused = 1\n", "new": ""}],
                                  {"calc.py"}, [], 6)
    assert new["calc.py"] == "def add(a, b):\n    return a + b\n"


@pytest.mark.parametrize("edit, why", [
    ({"file": ".env", "old": "TOKEN=abc\n", "new": ""}, "non modificabile"),
    ({"file": "../fuori.py", "old": "", "new": "x"}, "non ammesso"),
    ({"file": "/etc/passwd", "old": "", "new": "x"}, "non ammesso"),
    ({"file": ".git/config", "old": "", "new": "x"}, "non ammesso"),
    ({"file": "app.py", "old": "return", "new": "x"}, "non e' tra i file mostrati"),     # esiste ma non e' stato mostrato
    ({"file": "calc.py", "old": "", "new": "x"}, "esiste gia'"),
    ({"file": "calc.py", "old": "a", "new": "b"}, "compare"),                          # «a» compare piu' volte
    ({"file": "calc.py", "old": CALC, "new": CALC}, "non cambiano nulla"),
    ({"file": "calc.py", "old": CALC, "new": CALC + 'TOKEN = "[RIMOSSO]"\n'}, "valore nascosto"),
])
def test_edits_are_validated(proj, edit, why):
    with pytest.raises(ValueError, match=why):
        fixes.apply_edits(proj, [edit], {"calc.py"}, [".venv"], 6)


def test_too_many_files_are_refused(proj):
    edits = [{"file": f"n{i}.txt", "old": "", "new": "x"} for i in range(4)]
    with pytest.raises(ValueError, match="troppi file"):
        fixes.apply_edits(proj, edits, set(), [], 3)


def test_sensitive_file_finding_is_never_sent_to_a_model(proj, tmp_path):
    cfg, store, f, gw, rid = _setup(proj, tmp_path, FixFake(GOOD))
    from aigit.llm.gateway import LlmUnavailable
    with pytest.raises(LlmUnavailable, match="sensibile"):
        fixes.propose_fix(store, gw, cfg, proj, {**f, "file": ".env", "line_start": 1}, review_id=rid)


def test_cli_fix_propose_show_apply(proj, tmp_path, monkeypatch, capsys):
    """Il comando vero: propose -> show -> apply, con un trasporto finto al posto della rete."""
    from aigit import cli
    cfg, store, f, _, rid = _setup(proj, tmp_path, FixFake(GOOD))
    reg = cfg["llm"]["registry_path"]
    (proj / ".aigit" / "config.yml").write_text(
        f"llm:\n  registry_path: {json.dumps(reg)}\ndeps:\n  enabled: false\n", encoding="utf-8")
    fake = FixFake(GOOD)
    monkeypatch.setattr("aigit.llm.gateway._http_transport", fake)
    rc = cli.main(["--repo", str(proj), "fix", "propose", f["fingerprint"][:8]])
    out = capsys.readouterr().out
    assert rc == 0 and "verifica: verified" in out and "-    unused = 1" in out, out
    assert cli.main(["--repo", str(proj), "fix", "show", "1"]) == 0
    assert cli.main(["--repo", str(proj), "fix", "apply", "1"]) == 0
    assert "unused" not in (proj / "calc.py").read_text()
    assert cli.main(["--repo", str(proj), "fix", "apply", "1"]) == 1          # gia' applicata
