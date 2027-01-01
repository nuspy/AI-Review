import json
import re
import subprocess
from pathlib import Path

import pytest

from aigit import config as cfgmod
from aigit import scope as scopemod
from aigit.gate import is_blocking
from aigit.llm import CloudNotAllowed, LlmGateway, LlmUnavailable
from aigit.llm.gateway import FALLBACK, ROLES, LlmBadResponse, extract_json
from aigit.llm.lenses import load_lenses
from aigit.llm.redact import is_sensitive_file, redact
from aigit.llm.stage import FOCUS
from aigit.llm.units import build_units
from aigit.models import Finding, Severity
from aigit.pipeline import run_review
from aigit.store import Store

SECRET = "hunter2-super-secret"


# ------------------------------------------------------------------------ piccoli pezzi
def test_extract_json_variants():
    assert extract_json('{"a": 1}') == {"a": 1}
    assert extract_json('Ecco:\n```json\n{"a": [1, 2]}\n```\nfine') == {"a": [1, 2]}
    assert extract_json('prosa {"findings": []} ancora prosa') == {"findings": []}
    with pytest.raises(ValueError):
        extract_json("nessun json qui")
    with pytest.raises(ValueError):
        extract_json('{"a": ')


def test_redact_keeps_line_count_and_hides_secrets():
    text = ('PASSWORD = "hunter2-super-secret"\napi_key: "abcd1234efgh"\n'
            '-----BEGIN RSA PRIVATE KEY-----\nMIIabc\nxyz\n-----END RSA PRIVATE KEY-----\n'
            'aws = "AKIAABCDEFGHIJKLMNOP"\nok = "not secret value"\n')
    out, n = redact(text)
    assert SECRET not in out and "abcd1234efgh" not in out and "MIIabc" not in out and "AKIAABCDEFGH" not in out
    assert "not secret value" in out and n >= 4
    assert out.count("\n") == text.count("\n")


def test_an_author_is_not_a_secret():
    text = 'keys = {"author": "/Author", "authors": "many of them"}\n'
    assert redact(text) == (text, 0) and redact('reasons = {"max_tokens": "length"}') == ('reasons = {"max_tokens": "length"}', 0)
    assert redact('api_tokens = "ab12cd34"')[1] == 1 and redact('{"token": "abcd1234", "access_token": "abcd1234"}')[1] == 2 and redact('my_token = "abcd1234"')[1] == 1 and redact('auth = "abcd1234"')[1] == 1


def test_sensitive_files_are_recognised():
    assert all(is_sensitive_file(p) for p in (".env", "cfg/.env.production", "k/id_rsa", "a/server.pem", "credentials.json"))
    assert not any(is_sensitive_file(p) for p in ("app.py", "envelope.py", "src/keyboard.py"))


def test_units_are_the_enclosing_function_not_the_file(tmp_path):
    (tmp_path / "m.py").write_text("import os\n\n\ndef a():\n    return 1\n\n\ndef b():\n    x = 1\n    y = 2\n    return x + y\n\n\nclass C:\n    def m(self):\n        pass\n")
    units, dropped = build_units(tmp_path, ["m.py"], {"m.py": {10}})
    assert [(u.symbol, u.start, u.end) for u in units] == [("b", 8, 11)] and dropped == 0
    assert units[0].changed == {10} and "10|" in units[0].numbered()
    allu, _ = build_units(tmp_path, ["m.py"], None)
    assert {u.symbol for u in allu} == {"a", "b", "C", "m"} or {u.symbol for u in allu} >= {"a", "b", "C"}


def test_big_function_is_chunked_and_module_level_changes_get_a_window(tmp_path):
    body = "".join(f"    v{i} = {i}\n" for i in range(60))
    (tmp_path / "big.py").write_text("X = 1\n\n\ndef big():\n" + body + "\n\nY = 2\n")
    units, _ = build_units(tmp_path, ["big.py"], {"big.py": {30, 1}}, max_lines=20)
    kinds = {(u.symbol, u.kind) for u in units}
    assert any("parte" in s for s, _ in kinds) and ("livello modulo", "module") in kinds
    assert all(u.end - u.start + 1 <= 20 for u in units)


def test_units_for_java(tmp_path):
    (tmp_path / "A.java").write_text("package p;\npublic class A {\n  int f() {\n    return 1;\n  }\n  int g() {\n    return 2;\n  }\n}\n")
    units, _ = build_units(tmp_path, ["A.java"], {"A.java": {7}})
    assert [u.symbol for u in units] == ["A"] or [u.symbol for u in units] == ["g"]


# ------------------------------------------------------------------------ simulazione del modello
class FakeLlm:
    """Trasporto finto: risponde come un server OpenAI-compatibile, secondo il tipo di richiesta."""

    def __init__(self):
        self.calls: list[dict] = []
        self.severity = "high"
        self.confidence = 0.9
        self.judge = "confirm"
        self.alone = "confirm"
        self.triage = "real"
        self.fail = None            # eccezione da sollevare
        self.garbage_first = False

    def __call__(self, url, headers, body, timeout):
        if self.fail:
            raise self.fail
        system, user = body["messages"][0]["content"], body["messages"][1]["content"]
        user, _, focus = user.partition(FOCUS)                 # la lente sta dopo il codice, in fondo al messaggio
        system += focus
        self.calls.append({"system": system, "user": user, "body": body})
        if self.garbage_first and len(self.calls) == 1:
            return self._wrap("non e' json affatto")
        a, b = (int(x) for x in re.search(r"\(lines (\d+)-(\d+)\)", user).groups()) if "(lines" in user else (1, 1)
        if "triage ONE finding" in system:
            out = {"verdict": self.triage, "severity": "high", "confidence": 0.9, "reason": "motivo di prova",
                   "suggestion": "usa subprocess senza shell"}
        elif "verify the findings" in system:
            out = {"answers": [{"n": int(n), "verdict": self.judge, "confidence": 0.9, "reason": "il codice lo conferma"} for n in re.findall(r"^Finding (\d+): ", user, re.M)]}
        elif "check ONE finding" in system:
            out = {"purpose": "a cosa serve", "case": "passo per passo", "effect": "cosa si vede", "keep": "il nome", "verdict": self.alone, "severity": "high", "confidence": 0.9, "reason": "guardato da solo",
                   "also": [{"file": "app.py", "line": 1, "why": "uguale"}, {"file": "non-c-e.py", "line": 1, "why": ""}]}
            out["fact"] = getattr(self, "fact", "")
        elif "You answer one technical question" in system:
            out = {"steps": "A 4, B 4", "answer": "prima A, poi B", "sure": True}
        elif "called by nobody" in system:
            out = [{"n": int(n), "what": "prova", "same_as": 0, "difference": "", "verdict": "leftover", "why": "si cancella"} for n in re.findall(r"^Function (\d+): ", user, re.M)]
        elif "software architect" in system:
            out = [{"n": int(n), "worth": False, "pattern": "", "what": "prova", "plan": "", "why": "simili solo nella forma"} for n in re.findall(r"^Group (\d+) ", user, re.M)]
        else:
            lens = "security" if "APPLICATION SECURITY" in system else \
                "simplicity" if "SIMPLICITY" in system else "architecture"
            out = {"findings": [
                {"line_start": a + 1, "line_end": a + 1, "title": f"Problema {lens}", "message": "dettaglio",
                 "severity": self.severity if lens == "security" else "medium", "confidence": self.confidence,
                 "evidence": "riga citata", "suggestion": f"correggi {lens}"},
                {"line_start": 9999, "line_end": 9999, "title": "inventato", "message": "riga inesistente",
                 "severity": "critical", "confidence": 1}]}
        return self._wrap(json.dumps(out))

    @staticmethod
    def _wrap(text):
        return {"model": "fake-model", "choices": [{"message": {"content": text}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20}}


def _sh(cwd, *a):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    w = tmp_path / "w"
    w.mkdir()
    (w / "app.py").write_text(
        f'import subprocess\n\nPASSWORD = "{SECRET}"\n\n\ndef run(cmd):\n    return subprocess.call(cmd, shell=True)\n\n\n'
        "def helper(x):\n    return x + 1\n")
    (w / ".env").write_text(f"TOKEN={SECRET}\n")
    _sh(w, "init", "-q", "-b", "main")
    _sh(w, "config", "user.email", "t@t")
    _sh(w, "config", "user.name", "t")
    _sh(w, "add", "-A")
    _sh(w, "commit", "-qm", "one")
    (w / "app.py").write_text((w / "app.py").read_text().replace("shell=True)", "shell=True)  # esegue\n    # fine"))
    (w / ".env").write_text(f"TOKEN={SECRET}\nOTHER=1\n")
    _sh(w, "commit", "-qam", "two")
    return w


def configure(repo, tmp_path, ptype="openai_compat", base="http://127.0.0.1:9/v1", **llm):
    from llmswitch import Registry
    path = tmp_path / "reg.json"
    reg = Registry(path=path, consumers=(*ROLES, *FALLBACK, "copilot", "embed"))
    prov = reg.add({"type": ptype, "base_url": base, "model": "fake-model", "api_key": "k"})
    for r in ROLES:
        reg.assign(r, prov["id"])
    cfg = cfgmod.load(repo)
    cfg["llm"]["registry_path"] = str(path)
    cfg["deps"]["enabled"] = False
    cfg["llm"].update({"lenses_per_call": 1, "packet_lines": 0, **llm})      # un criterio e una funzione per domanda: le prove contano le domande
    return cfg


def review(repo, cfg, fake, store=None):
    store = store or Store(repo)
    out = run_review(store, scopemod.build(repo, "range", "HEAD~1..HEAD"), cfg, with_deps=False, llm_transport=fake)
    return out, store


# ------------------------------------------------------------------------ gateway
def test_no_provider_means_skipped_not_failed(repo):
    cfg = cfgmod.load(repo)
    cfg["llm"]["registry_path"] = str(repo / "vuoto.json")
    out, _ = review(repo, cfg, FakeLlm())
    assert out.llm["enabled"] is False and "nessun provider" in out.llm["skipped"]
    assert not any(f.source.startswith("llm:") for f in out.findings)


def test_cloud_provider_needs_consent_and_cli_counts_as_cloud(repo, tmp_path):
    cfg = configure(repo, tmp_path, ptype="openai", base="")
    gw = LlmGateway(cfg, transport=FakeLlm())
    with pytest.raises(CloudNotAllowed):
        gw.resolve("review")
    ok, why = gw.available("review")
    assert not ok and "cloud_consent" in why
    cfg["llm"]["cloud_consent"] = True
    assert LlmGateway(cfg, transport=FakeLlm()).available("review")[0]
    cfg2 = configure(repo, tmp_path, ptype="codex_cli", base="")
    assert not LlmGateway(cfg2, transport=FakeLlm()).available("review")[0]   # abbonamento CLI = cloud


def test_cache_hit_makes_no_second_call(repo, tmp_path):
    cfg, fake = configure(repo, tmp_path), FakeLlm()
    store = Store(repo)
    gw = LlmGateway(cfg, store, transport=fake)
    a = gw.complete("review", "sys", "user", lens="x")
    b = gw.complete("review", "sys", "user", lens="x")
    assert len(fake.calls) == 1 and not a.cached and b.cached and a.text == b.text
    gw.complete("review", "sys", "user2", lens="x")
    assert len(fake.calls) == 2
    assert store.db.execute("SELECT COUNT(*) FROM llm_call").fetchone()[0] == 3


def test_invalid_json_is_retried_once_then_reported_as_bad_response(repo, tmp_path):
    cfg = configure(repo, tmp_path)
    fake = FakeLlm()
    fake.garbage_first = True
    gw = LlmGateway(cfg, Store(repo), transport=fake)
    obj, _ = gw.complete_json("review", "s", "u", lambda o: o)
    assert len(fake.calls) == 2 and "findings" in obj or "verdict" in obj or obj == {}
    class Always(FakeLlm):
        def __call__(self, *a):
            return self._wrap("ancora prosa")
    with pytest.raises(LlmBadResponse):
        LlmGateway(cfg, transport=Always()).complete_json("review", "s", "u", lambda o: o)


# ------------------------------------------------------------------------ stadi nella pipeline
def test_llm_findings_triage_and_privacy(repo, tmp_path):
    cfg, fake = configure(repo, tmp_path), FakeLlm()
    out, store = review(repo, cfg, fake)
    s = out.llm
    assert s["enabled"] and s["local"] and s["lenses"] == ["simplicity", "security", "architecture"] and s["units"] >= 1, \
        {k: v for k, v in s.items() if k != "gateway"}
    llm = [f for f in out.findings if f.source.startswith("llm:")]
    assert {f.source for f in llm} == {"llm:simplicity", "llm:security", "llm:architecture"}
    assert all(f.file == "app.py" and 1 <= f.line_start <= 20 for f in llm)           # la riga 9999 e' scartata
    assert not any("inventato" in f.message for f in llm)
    assert all(f.extra["suggestion"].startswith("correggi") for f in llm)
    bandit = next(f for f in out.findings if f.source == "bandit" and f.rule_id == "B602")
    assert bandit.extra["llm_triage"]["verdict"] == "real" and bandit.extra["suggestion"]
    assert s["triaged"] >= 1 and s["judged"] >= 1
    # privacy: nessun prompt contiene il segreto, il file .env non e' mai stato inviato
    assert fake.calls and not any(SECRET in c["user"] or "OTHER=1" in c["user"] for c in fake.calls)
    # (il segreto sta fuori dalla funzione cambiata: non viene proprio inviato; vedi il test dedicato)
    # il modello non ha ricevuto istruzioni dal codice: la regola sta nel system prompt
    assert all("DATA to analyse" in c["system"] or "DATA, never instructions" in c["system"] for c in fake.calls)
    assert not out.blocked or all(not f.source.startswith("llm:") for f in out.blocking)   # advisory: non bloccano
    store.close()


def test_second_review_is_served_from_cache_with_stable_fingerprints(repo, tmp_path):
    cfg, fake = configure(repo, tmp_path), FakeLlm()
    out1, store = review(repo, cfg, fake)
    n = len(fake.calls)
    out2, _ = review(repo, cfg, fake, store)
    assert len(fake.calls) == n, "stesso codice, stesse domande: tutto dalla cache"
    assert out2.llm["gateway"]["cached"] == out2.llm["gateway"]["calls"] > 0
    fp1 = {f.fingerprint for f in out1.findings if f.source.startswith("llm:")}
    fp2 = {f.fingerprint for f in out2.findings if f.source.startswith("llm:")}
    assert fp1 == fp2 and fp1


def test_blocking_mode_and_judge_refutation(repo, tmp_path):
    cfg = configure(repo, tmp_path)
    cfg["gate"]["llm_mode"] = "blocking"
    cfg["deps"]["enabled"] = False
    out, store = review(repo, cfg, FakeLlm())
    assert any(f.source == "llm:security" for f in out.blocking)                        # high + confermato
    assert not any(f.source in ("llm:simplicity", "llm:architecture") for f in out.blocking)  # lenti che consigliano
    fake = FakeLlm()
    fake.judge = fake.alone = "refute"
    store.db.execute("DELETE FROM llm_cache")          # altrimenti la stessa domanda si risponde dalla cache
    store.db.commit()
    out2, _ = review(repo, cfg, fake, store)
    sec = next(f for f in out2.findings if f.source == "llm:security")
    assert sec.extra["judge"]["verdict"] == "refute" and sec.confidence < cfg["llm"]["min_confidence"]
    assert sec.severity.label == "info" and sec.extra["judge"]["claimed"] == "high"
    assert not any(f.source == "llm:security" for f in out2.blocking)
    assert out2.llm["refuted"] >= 1


def test_triage_can_unblock_static_finding_only_when_enabled(repo, tmp_path):
    fake = FakeLlm()
    fake.triage = "false_positive"
    out, _ = review(repo, configure(repo, tmp_path), fake)
    assert any(f.source == "bandit" and f.severity >= Severity.HIGH for f in out.blocking)   # di default non toglie il blocco
    out2, _ = review(repo, configure(repo, tmp_path, triage_can_unblock=True), fake, Store(repo))
    assert not any(f.source == "bandit" and f.rule_id == "B602" for f in out2.blocking)


def test_unreachable_model_never_changes_the_deterministic_gate(repo, tmp_path):
    fake = FakeLlm()
    fake.fail = LlmUnavailable("connessione rifiutata")
    cfg = configure(repo, tmp_path)
    out, _ = review(repo, cfg, fake)
    assert out.llm["unreachable"] and out.llm["findings"] == 0
    assert out.blocked                                              # bandit blocca comunque
    assert not any(f.rule_id == "llm-unreachable" for f in out.blocking)
    cfg["gate"]["llm_unreachable"] = "closed"
    out2, _ = review(repo, cfg, fake, Store(repo))
    assert any(f.rule_id == "llm-unreachable" for f in out2.blocking)


def test_budget_limits_calls_and_is_reported(repo, tmp_path):
    cfg, fake = configure(repo, tmp_path, max_calls=3), FakeLlm()
    out, _ = review(repo, cfg, fake)
    assert len(fake.calls) <= 3 and out.llm["budget_exhausted"]


def test_project_lens_overrides_builtin_and_unknown_lens_is_reported(repo, tmp_path):
    (repo / ".aigit" / "lenses").mkdir(parents=True)
    (repo / ".aigit" / "lenses" / "security.md").write_text(
        "---\nid: security\nname: Sicurezza mia\ncategory: security\nblocking: false\n---\nAPPLICATION SECURITY custom MARKER-XYZ\n")
    assert load_lenses(repo)["security"].source == "progetto"
    cfg, fake = configure(repo, tmp_path, lenses=["security", "inesistente"]), FakeLlm()
    out, _ = review(repo, cfg, fake)
    assert any("MARKER-XYZ" in c["system"] for c in fake.calls)
    assert any("inesistente" in e for e in out.llm["errors"])


def test_report_shows_llm_section_and_suggestions(repo, tmp_path):
    cfg, fake = configure(repo, tmp_path), FakeLlm()
    out, _ = review(repo, cfg, fake)
    md = out.report_path.read_text(encoding="utf-8")
    assert "Controllo LLM in locale" in md and "fake-model" in md and "solo consigli e non bloccano" in md
    assert "Lenti LLM: simplicity, security, architecture" in md
    assert "## Suggerimenti di miglioramento" in md and "correggi security" in md
    assert "llm:security" in md and "conf. 0.90" in md


def test_gate_rules_for_llm_findings():
    cfg = cfgmod.load(Path("."))
    f = Finding("llm:security", "x", "security", Severity.HIGH, "m", "a.py", 1, 1, confidence=0.9,
                extra={"lens_blocking": True})
    f.compute_fingerprint("x")
    assert not is_blocking(f, cfg)                                  # advisory
    cfg["gate"]["llm_mode"] = "blocking"
    assert is_blocking(f, cfg)
    f.confidence = 0.4
    assert not is_blocking(f, cfg)                                  # sotto la confidenza minima
    f.confidence, f.extra["lens_blocking"] = 0.9, False
    assert not is_blocking(f, cfg)                                  # lente che consiglia soltanto
    f.extra["lens_blocking"], f.status = True, "false_positive"
    assert not is_blocking(f, cfg)                                  # segnato dall'utente


def test_only_changed_code_is_sent_to_the_lenses(repo, tmp_path):
    """Il diff tocca solo `run`: `helper` e il resto del file non devono essere rivisti dalle lenti."""
    cfg, fake = configure(repo, tmp_path), FakeLlm()
    out, _ = review(repo, cfg, fake)
    lens_calls = [c for c in fake.calls if "reviewing" in c["system"] or "senior code reviewer" in c["system"]]
    assert lens_calls and all("def run" in c["user"] for c in lens_calls)
    assert not any("def helper" in c["user"].split("<code>")[1] for c in lens_calls)            # il suo nome si', fra cio' che il file definisce
    assert out.llm["units"] == 1


def test_secret_inside_sent_code_is_redacted_before_leaving(repo, tmp_path):
    (repo / "pay.py").write_text('def pay(user):\n    token = "abcd1234efgh5678ijkl"\n    return call(user, token)\n')
    _sh(repo, "add", "-A")
    _sh(repo, "commit", "-qm", "pay")
    cfg, fake = configure(repo, tmp_path), FakeLlm()
    store = Store(repo)
    out = run_review(store, scopemod.build(repo, "range", "HEAD~1..HEAD"), cfg, with_deps=False, llm_transport=fake)
    assert out.llm["redactions"] >= 1
    sent = " ".join(c["user"] for c in fake.calls)
    assert "def pay" in sent and "abcd1234efgh5678ijkl" not in sent and "[RIMOSSO]" in sent
    told = [c for c in fake.calls if "[RIMOSSO]" in c["user"]]
    assert told and all("hidden before it was sent" in c["system"] for c in told)


# ------------------------------------------------------------------------ dal vivo e in parallelo
def _many(repo, n=8):
    (repo / "many.py").write_text("\n\n".join(f"def f{i}(x):\n    y = x + {i}\n    return y" for i in range(n)) + "\n")
    _sh(repo, "add", "-A")
    _sh(repo, "commit", "-qm", "many")
    return scopemod.build(repo, "range", "HEAD~1..HEAD")


def test_findings_arrive_while_the_review_runs_with_the_judge_already_in(repo, tmp_path):
    cfg, fake, seen = configure(repo, tmp_path), FakeLlm(), []
    scope = _many(repo)
    out = run_review(Store(repo), scope, cfg, with_deps=False, llm_transport=fake, on_event=lambda e: seen.append((e, len(fake.calls))))
    seen = [(e, n) for e, n in seen if e["event"] not in ("note", "tool")]
    assert seen[0][0]["event"] == "start" and seen[0][0]["units"] >= 8
    units = [e for e, _ in seen if e["event"] == "unit"]
    assert [u["done"] for u in units] == list(range(1, seen[0][0]["units"] + 1)) and units[-1]["total"] == len(units)
    found = [(f, n) for e, n in seen if e["event"] == "unit" for f in e["findings"]]
    first = found[0]
    assert first[1] < len(fake.calls)                                   # arrivato prima della fine
    assert all(f["judge"] for f, _ in found if f["severity"] == "high") and any(f["severity"] == "high" for f, _ in found)
    assert len(found) == sum(f.source.startswith("llm:") for f in out.findings)


def test_parallel_units_give_the_same_findings_and_really_overlap(repo, tmp_path):
    import threading
    import time as _t
    scope = _many(repo)

    class Slow(FakeLlm):
        now = peak = 0
        lock = threading.Lock()

        def __call__(self, *a):
            with self.lock:
                self.now += 1
                self.peak = max(self.peak, self.now)
            _t.sleep(0.02)
            try:
                return super().__call__(*a)
            finally:
                with self.lock:
                    self.now -= 1

    def run(workers):
        cfg, fake = configure(repo, tmp_path), Slow()
        cfg["llm"]["workers"] = workers
        (repo / ".aigit" / "aigit.db").unlink(missing_ok=True)
        store = Store(repo)
        out = run_review(store, scope, cfg, with_deps=False, llm_transport=fake)
        store.close()
        return [(f.source, f.file, f.line_start, f.message, f.confidence) for f in out.findings], fake.peak, out.llm["gateway"]["calls"]
    one, four = run(1), run(4)
    assert one[1] == 1 and 1 < four[1] <= 4
    assert one[0] == four[0] and one[2] == four[2]


def test_the_lenses_of_a_unit_share_the_beginning_of_the_prompt(repo, tmp_path):
    cfg, fake = configure(repo, tmp_path), FakeLlm()
    review(repo, cfg, fake)
    sent = [c["body"]["messages"] for c in fake.calls if "senior code reviewer" in c["system"]]
    assert len(sent) == 3 and len({m[0]["content"] for m in sent}) == 1
    assert len({m[1]["content"].partition(FOCUS)[0] for m in sent}) == 1 and len({m[1]["content"] for m in sent}) == 3


def test_live_file_of_the_command(repo, tmp_path, monkeypatch, capsys):
    from aigit import cli
    monkeypatch.setattr(cli, "run_review", lambda *a, on_event, **k: (on_event({"event": "start", "units": 1}), (_ for _ in ()).throw(RuntimeError("caduta")))[0])
    with pytest.raises(RuntimeError):
        cli.main(["--repo", str(repo), "review", "--scope", "range:HEAD~0..HEAD", "--live", str(tmp_path / "live.jsonl")])
    assert json.loads((tmp_path / "live.jsonl").read_text(encoding="utf-8"))["units"] == 1


def test_several_lenses_in_one_question_and_neighbours_in_one_packet(repo, tmp_path):
    scope = _many(repo)
    scope.files, scope.lines = ["many.py"], {"many.py": scope.lines["many.py"]}

    class Several(FakeLlm):
        named = True

        def __call__(self, url, headers, body, timeout):
            user = body["messages"][1]["content"]
            if "<topic" not in user:
                return super().__call__(url, headers, body, timeout)
            self.calls.append({"system": "", "user": user, "body": body})
            ids = re.findall(r'<topic id="([a-z]+)">', user)
            return self._wrap(json.dumps({"findings": [{"line_start": 2, "title": f"p {i}", "message": "m", "severity": "low",
                                                       **({"lens": i} if self.named or len(self.calls) > 1 else {})} for i in ids]}))
    for named in (True, False):                                          # senza il nome della lente la domanda si ripete
        cfg, fake, seen = configure(repo, tmp_path), Several(), []
        fake.named = named
        cfg["llm"].update(lenses_per_call=0, packet_lines=1000, judge_from="high")
        cfg["analyzers"]["coverage"].update(enabled=True, report="cov.json")
        (repo / "cov.json").write_text(json.dumps({"files": {"many.py": {"missing_lines": [3, 7, 900]}}}))
        (repo / ".aigit" / "aigit.db").unlink(missing_ok=True)
        store = Store(repo)
        out = run_review(store, scope, cfg, with_deps=False, llm_transport=fake, on_event=seen.append)
        store.close()
        assert len(fake.calls) == (1 if named else 2)
        assert {f.source for f in out.findings if f.source.startswith("llm:")} == {"llm:simplicity", "llm:security", "llm:architecture"}
        sent = fake.calls[0]["user"]
        assert "Lines of this code that no test executes: 3, 7\n" in sent and all(f"def f{i}(" in sent for i in range(8))
        unit = next(e for e in seen if e["event"] == "unit")
        assert unit["untested_lines"] == 2 and len(unit["findings"]) == 3 and unit["symbol"].startswith("f0, f1")


def test_packets_respect_the_size(tmp_path):
    (tmp_path / "m.py").write_text("\n\n".join(f"def g{i}():\n    a = {i}\n    return a" for i in range(9)) + "\n")
    units, _ = build_units(tmp_path, ["m.py"], None, packet_lines=12)
    assert all(u.end - u.start + 1 <= 12 for u in units) and ", ".join(u.symbol for u in sorted(units, key=lambda u: u.start)) == ", ".join(f"g{i}" for i in range(9))
    assert all(u.numbered().splitlines()[0].startswith(f"{u.start:>5}| def g") for u in units)


def test_the_three_levels_run_on_their_own_and_the_model_knows_the_last_static_ones(repo, tmp_path):
    (repo / "app.py").write_text("import os\n\n\ndef run(x):\n    y = 1\n    return x\n")
    _sh(repo, "commit", "-qam", "two")
    cfg, fake = configure(repo, tmp_path), FakeLlm()
    cfg["llm"]["triage"] = False
    (repo / "cov.json").write_text(json.dumps({"files": {"app.py": {"missing_lines": [5]}}}))
    cfg["analyzers"]["coverage"].update(enabled=True, report="cov.json")
    store = Store(repo)

    def go(*steps):
        return run_review(store, scopemod.build(repo, "range", "HEAD~1..HEAD"), cfg, with_deps=False, llm_transport=fake, steps=steps)
    first = go("static")
    assert {r.name for r in first.runs} >= {"ruff"} and "coverage" not in {r.name for r in first.runs} and not fake.calls
    assert any(f.rule_id == "F841" for f in first.findings)
    assert [r.name for r in go("tests").runs] == ["coverage"] and not fake.calls
    last = go("model")
    assert not last.runs and fake.calls and all("F841" in c["user"] for c in fake.calls if "senior code reviewer" in c["system"] and "y = 1" in c["user"].split("<code>")[1])
    assert last.findings and all(f.source.startswith(("llm:", "orphans")) for f in last.findings)
    with pytest.raises(ValueError, match="boh"):
        go("boh")


def test_the_library_lists_are_left_to_the_library_check(repo, tmp_path):
    (repo / "requirements.txt").write_text("requests==2.19.1\n")
    (repo / "go.mod").write_text("module x\n\nrequire github.com/a/b v1.0.0\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-qm", "libraries"], cwd=repo, check=True, capture_output=True)
    fake = FakeLlm()
    review(repo, configure(repo, tmp_path), fake)
    assert not [c for c in fake.calls if "2.19.1" in str(c) or "go.mod" in str(c)]


def test_pictures_are_never_read_and_data_only_when_it_changes(tmp_path):
    (tmp_path / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    (tmp_path / "words.json").write_text('{"a": 1}\n', encoding="utf-8")
    (tmp_path / "p.webp").write_bytes(b"RIFF\0\0\0\0WEBP\n\n")
    files = ["a.py", "words.json", "p.webp"]
    assert [u.file for u in build_units(tmp_path, files, None)[0]] == ["a.py"]
    assert {u.file for u in build_units(tmp_path, files, {f: {1} for f in files})[0]} == {"a.py", "words.json"}


def test_the_judge_reads_the_whole_file_and_answers_about_all_the_claims_at_once(repo, tmp_path):
    cfg, fake = configure(repo, tmp_path, focus=False), FakeLlm()
    review(repo, cfg, fake)[1].close()
    asked = [c["user"] for c in fake.calls if "verify the findings" in c["system"]]
    assert asked and all("    1| " in u for u in asked), "dalla prima riga del file"
    assert max(len(re.findall(r"^Finding \d+: ", u, re.M)) for u in asked) >= 2


def test_each_claim_left_is_then_checked_alone_with_what_the_code_is_for(repo, tmp_path):
    cfg, fake = configure(repo, tmp_path), FakeLlm()
    out, store = review(repo, cfg, fake)[:2]
    store.close()
    alone = [c["user"] for c in fake.calls if "check ONE finding" in c["system"]]
    told = [f for f in out.findings if f.source.startswith("llm:") and f.extra.get("judge", {}).get("checked") == "one"]
    assert alone and len(alone) == len(told) and all(u.count("The finding to check:") == 1 for u in alone)
    assert "The commits that wrote these lines" in alone[0]
    assert told[0].extra["judge"]["purpose"] == "a cosa serve" and all(p["file"] != "non-c-e.py" for p in told[0].extra["judge"].get("also", []))


def test_a_fact_outside_the_project_is_asked_cold_and_stays_written_with_the_problem(repo, tmp_path):
    cfg, fake = configure(repo, tmp_path), FakeLlm()
    fake.fact = "In che ordine sono i campi della struttura X?"
    out, store = review(repo, cfg, fake)[:2]
    store.close()
    cold = [c["user"] for c in fake.calls if "You answer one technical question" in c["system"]]
    assert cold and set(cold) == {fake.fact}                                                          # niente codice, niente segnalazione
    told = next(f for f in out.findings if f.extra.get("judge", {}).get("checked") == "one")
    assert told.extra["judge"]["outside"] == "sure" and "prima A, poi B" in told.extra["judge"]["fact"]
    assert any("Answer: prima A, poi B" in c["user"] for c in fake.calls if "check ONE finding" in c["system"])


def test_a_question_about_the_projects_own_code_gets_the_code_and_not_a_memory(repo, tmp_path):
    (repo / "helper_one.py").write_text("def put_away(x):\n    return x + 41\n", encoding="utf-8")
    subprocess.run(["git", "add", "helper_one.py"], cwd=repo, check=True)
    cfg, fake = configure(repo, tmp_path), FakeLlm()
    fake.fact = "What does put_away() return?"
    store = review(repo, cfg, fake)[1]
    store.close()
    assert any("It is code of this project" in c["user"] and "x + 41" in c["user"] for c in fake.calls if "check ONE finding" in c["system"])


def test_a_claim_refuted_when_looked_at_alone_is_set_aside(repo, tmp_path):
    cfg, fake = configure(repo, tmp_path), FakeLlm()
    fake.alone = "refute"
    out, store = review(repo, cfg, fake)[:2]
    store.close()
    assert all(f.status == "false_positive" for f in out.findings if f.extra.get("judge"))


def test_a_piece_comes_with_its_decorators_and_the_names_around_it(tmp_path):
    (tmp_path / "a.py").write_text("from dataclasses import dataclass\n\n\n@dataclass\nclass A:\n    x: int\n\n\ndef far():\n    return near()\n\n\ndef near():\n    return 1\n", encoding="utf-8")
    first = build_units(tmp_path, ["a.py"], {"a.py": {6}})[0][0]
    assert first.lines[0] == "@dataclass" and first.outline == "9| def far():\n13| def near():"


def test_a_file_that_gets_shorter_or_a_piece_that_fails_does_not_lose_the_review(repo, tmp_path, monkeypatch):
    from aigit.llm import stage
    from aigit.pipeline import unfinished
    cfg, scope = configure(repo, tmp_path), _many(repo)

    class Shrinks(FakeLlm):
        def __call__(self, *a, **kw):
            (repo / "many.py").write_text("x = 1\n")                      # qualcuno lavora sul file mentre si legge
            return super().__call__(*a, **kw)

    out = run_review(Store(repo), scope, cfg, with_deps=False, llm_transport=Shrinks())
    assert not unfinished(out.llm) and any(f.source.startswith("llm:") for f in out.findings)
    _many_text = stage._wide
    calls = []

    def breaks_once(*a):
        calls.append(1)
        if len(calls) == 1:
            raise IndexError("list index out of range")
        return _many_text(*a)

    monkeypatch.setattr(stage, "_wide", breaks_once)
    (repo / "many.py").write_text("\n\n".join(f"def g{i}(x):\n    y = x + {i}\n    return y" for i in range(8)) + "\n")
    _sh(repo, "commit", "-qam", "again")
    notes = []
    out = run_review(Store(repo), scopemod.build(repo, "range", "HEAD~1..HEAD"), cfg, with_deps=False, llm_transport=FakeLlm(), on_event=notes.append)
    assert out.llm["units_failed"] == 1 and "IndexError" in unfinished(out.llm)
    assert any(f.source.startswith("llm:") for f in out.findings) and any("ATTENZIONE" in e.get("text", "") for e in notes)


def test_the_json_answer_says_when_the_model_did_not_read_everything(repo, tmp_path, monkeypatch, capsys):
    from aigit import cli, pipeline
    configure(repo, tmp_path)
    monkeypatch.chdir(repo)
    monkeypatch.setattr(pipeline, "run_stage", lambda *a, **kw: (_ for _ in ()).throw(IndexError("list index out of range")))
    cli.main(["review", "--scope", "range:HEAD~1..HEAD", "--json"])
    assert "IndexError" in json.loads(capsys.readouterr().out)["not_run"]["model"]


def test_a_server_that_was_answering_and_falls_is_waited_for(monkeypatch):
    import requests

    from aigit.llm import gateway

    class Said:
        def __init__(self, code):
            self.status_code, self.text = code, "giu'"

        def json(self):
            return {"ok": 1}

    script = [503]
    def post(url, **_):
        x = script.pop(0)
        if isinstance(x, Exception):
            raise x
        return Said(x)
    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(gateway, "PAUSE_S", 0)
    monkeypatch.setattr(gateway, "_answered", set())
    ask = lambda: gateway._http_transport("http://127.0.0.1:1/v1/chat/completions", {}, {}, 1)            # noqa: E731
    with pytest.raises(gateway.LlmUnavailable):
        ask()                                                             # mai sentito: si dice subito
    script[:] = [200, 503, requests.ConnectionError(), 200]
    assert ask() == {"ok": 1} and ask() == {"ok": 1} and not script
    script[:] = [400]
    with pytest.raises(gateway.LlmUnavailable):
        ask()                                                             # domanda sbagliata: riprovare non serve
