"""Il server MCP vero, su stdio, guidato dal client ufficiale: una review in un processo suo contro un modello finto servito su HTTP."""
import asyncio
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

pytest.importorskip("mcp")
from mcp import ClientSession, StdioServerParameters          # noqa: E402
from mcp.client.stdio import stdio_client                     # noqa: E402

from aigit import config as cfgmod                            # noqa: E402
from test_llm import FakeLlm, _sh                             # noqa: E402


class Model:
    """Un server OpenAI-compatibile che risponde come FakeLlm; `hold` lo fa aspettare dopo `free` risposte."""

    def __init__(self):
        fake, self.fake = FakeLlm(), None
        self.fake, self.hold, self.free = fake, threading.Event(), 10 ** 9
        self.hold.set()
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if len(fake.calls) >= outer.free:
                    outer.hold.wait(60)
                raw = json.dumps(outer.fake(self.path, {}, body, 0)).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                try:
                    self.wfile.write(raw)
                except OSError:
                    pass

            def log_message(self, *a):
                pass
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()


@pytest.fixture
def model():
    m = Model()
    yield m
    m.hold.set()
    m.http.shutdown()


@pytest.fixture
def project(tmp_path, model):
    w = tmp_path / "w"
    (w / ".aigit").mkdir(parents=True)
    _sh(w, "init", "-q", "-b", "main")
    _sh(w, "config", "user.email", "t@t")
    _sh(w, "config", "user.name", "t")
    (w / "app.py").write_text("\n\n".join(f"def f{i}(x):\n    y = x + {i}\n    return y" for i in range(4)) + "\n")
    _sh(w, "add", "app.py")
    _sh(w, "commit", "-qm", "one")
    (w / ".aigit" / "providers.json").write_text(json.dumps({"version": 1, "providers": [
        {"id": "finto", "type": "openai_compat", "base_url": f"http://127.0.0.1:{model.http.server_port}/v1", "model": "finto", "api_key": ""}],
        "assignments": {r: "finto" for r in ("triage", "review", "judge", "fix", "study")}}))
    (w / ".aigit" / "config.yml").write_text(f"llm:\n  registry_path: {json.dumps(str(w / '.aigit' / 'providers.json'))}\n  json_mode: true\n  triage: false\n  lenses_per_call: 1\n  packet_lines: 0\n")
    return w


def talk(work):
    async def go():
        async with stdio_client(StdioServerParameters(command=sys.executable, args=["-m", "aigit.cli", "mcp"])) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()

                async def call(name, **args):
                    res = await s.call_tool(name, args)
                    text = "".join(getattr(c, "text", "") for c in res.content)
                    bad = getattr(res, "is_error", getattr(res, "isError", False))
                    return ("error", text) if bad else json.loads(text)
                return await work(s, call)
    return asyncio.run(asyncio.wait_for(go(), 240))


def test_a_review_is_followed_to_its_end_and_each_finding_comes_once(project, model):
    async def work(s, call):
        names = {t.name for t in (await s.list_tools()).tools}
        assert {"review_start", "search_start", "fixes_start", "tests_start", "coverage_start", "progress", "stop", "findings", "gate", "mark_finding", "patterns", "orphans", "propose_fix", "fixes",
                "show_fix", "revise_fix", "reject_fix", "apply_fix", "commits", "undo_commit", "reread_start", "reach", "bulk_start", "bulk", "bulk_tick", "bulk_apply", "coverage", "tests", "accept_test", "discard_test", "language", "dependencies", "lenses"} == names
        assert (await call("lenses", repo=str(project)))["model"]["ready"]
        model.free = 5                                                       # dopo la prima funzione il modello aspetta
        model.hold.clear()
        started = await call("review_start", repo=str(project), scope="all", lenses=["security", "errors"], deps=False)
        assert started == {"run": 1, "kind": "review", "scope": "all", "state": "running"}
        early = await call("progress", repo=str(project), wait_s=50)
        assert early["state"] == "running" and early["packets"] and early["units"]["done"] < early["units"]["total"] == 4      # arriva mentre lavora
        busy = await call("review_start", repo=str(project), scope="all")
        assert busy[0] == "error" and "in corso" in busy[1]
        model.hold.set()
        seen, state = list(early["packets"]), early
        while state["state"] == "running" or state["more"]:
            state = await call("progress", repo=str(project), after=state["next"], wait_s=20)
            seen += state["packets"]
        assert state["state"] == "done" and state["units"]["done"] == 4
        assert len(seen) == 4
        seen = [{**f, "file": p["file"]} for p in seen for f in p["findings"]]
        keys = [(f["file"], f["line_start"], f["lens"]) for f in seen]
        assert len(keys) == len(set(keys)) == 8 and {f["lens"] for f in seen} == {"security", "errors"}
        rows = await call("findings", repo=str(project), source="llm:")
        assert rows["total"] == 8 and rows["findings"][0]["severity"] == "high"
        fp = rows["findings"][0]["fingerprint"]
        assert (await call("mark_finding", repo=str(project), fingerprint=fp, status="accepted", note="va bene"))["status"] == "accepted"
        assert (await call("findings", repo=str(project), source="llm:"))["total"] == 7
        assert (await call("mark_finding", repo=str(project), fingerprint=fp, status="open"))["status"] == "open"
        assert "blocked" in await call("gate", repo=str(project))
    talk(work)
    assert all(c["body"]["response_format"] == {"type": "json_object"} for c in model.fake.calls)


def test_a_stopped_review_goes_on_from_where_it_was(project, model):
    async def first(s, call):
        model.free = 3
        model.hold.clear()
        await call("review_start", repo=str(project), scope="all", lenses=["security"], deps=False)
        await call("progress", repo=str(project), wait_s=50)
        t = time.monotonic()
        while len(model.fake.calls) < 3 and time.monotonic() - t < 30:
            await asyncio.sleep(0.1)
        assert (await call("stop", repo=str(project)))["state"] == "stopped"
    talk(first)
    model.hold.set()
    model.free = 10 ** 9
    time.sleep(0.5)
    before = len(model.fake.calls)

    async def second(s, call):                                               # un altro server: ritrova la review di prima
        assert (await call("progress", repo=str(project), wait_s=0))["state"] == "stopped"
        await call("review_start", repo=str(project), scope="all", lenses=["security"], deps=False)
        state = {"state": "running", "next": 0}
        while state["state"] == "running":
            state = await call("progress", repo=str(project), after=state["next"], wait_s=20)
        assert state["state"] == "done" and state["units"]["done"] == 4
    talk(second)
    assert len(model.fake.calls) - before < 10                               # le risposte gia' avute non si chiedono di nuovo


LOADER = "def load_{0}(path):\n    out = []\n    with open(path) as src:\n        for line in src:\n            name, _, value = line.strip().partition('=')\n            if name and value:\n                out.append((name.strip(), value.strip()))\n            elif name:\n                out.append((name.strip(), ''))\n    return sorted(out)\n"


class Author:
    """Un modello che giudica, corregge e scrive test."""

    def __init__(self):
        self.calls = []

    def __call__(self, url, headers, body, timeout):
        system, user = body["messages"][0]["content"], body["messages"][1]["content"]
        self.calls.append(system)
        out = []
        if "software architect" in system:
            out = [{"n": 1, "worth": True, "pattern": "funzione comune", "what": "uguali", "plan": "load(path) in one.py", "why": "un posto solo"}]
        elif "called by nobody" in system:
            out = [{"n": n, "what": "legge un file", "same_as": 0, "difference": "", "verdict": "never_connected", "why": "collegarla"} for n in range(1, user.count("Function ") + 1)]
        elif "senior engineer fixing" in system:
            word = "seconda" if "in un modo diverso" in user else "prima"
            out = {"explanation": word, "edits": [{"file": "two.py", "old": LOADER.format("b"), "new": "from one import load_a\n\n\ndef load_b(path):\n    return load_a(path)  # " + word + "\n"}]}
        elif "verify whether a patch" in system:
            out = {"verdict": "resolved", "confidence": 1, "reason": "si'"}
        elif "test" in system.lower():
            out = {"content": "from one import load_a\n\n\ndef test_load(tmp_path):\n    p = tmp_path / 'x'\n    p.write_text('k = v')\n    assert load_a(p) == [('k', 'v')]\n", "covers": ["una riga"]}
        return {"model": "finto", "choices": [{"message": {"content": json.dumps(out)}}], "usage": {}}


def test_an_agent_has_patterns_joined_and_tests_written_one_decision_at_a_time(project, model):
    for name, n in (("one.py", "a"), ("two.py", "b")):
        (project / name).write_text(LOADER.format(n))
    (project / "tests").mkdir()
    (project / "tests" / "test_app.py").write_text("import sys\nsys.path.insert(0, '.')\nfrom app import f0\nimport one\nimport two\n\n\ndef test_f0():\n    assert f0(1) == 1\n")
    _sh(project, "add", "-A", "--", "one.py", "two.py", "tests")
    _sh(project, "commit", "-qm", "two")
    model.fake = Author()
    repo = str(project)

    async def work(s, call):
        async def follow():
            seen, state = [], {"state": "running", "next": 0, "more": True}
            while state["state"] == "running" or state["more"]:
                state = await call("progress", repo=repo, after=state["next"], wait_s=20)
                seen += state["packets"]
            assert state["state"] == "done", state
            return seen, state
        await call("search_start", repo=repo, what="patterns")
        seen, _ = await follow()
        assert seen[0]["about"] == "pattern" and "funzione comune" in seen[0]["findings"][0]["message"]
        got = (await call("patterns", repo=repo))["patterns"]
        assert [p["symbol"] for p in got[0]["places"]] == ["load_a", "load_b"] and got[0]["answer"]["pattern"] == "funzione comune"
        fp = got[0]["fingerprint"]
        await call("fixes_start", repo=repo, fingerprints=[fp])
        seen, state = await follow()
        assert state["changes"] == {"done": 1, "total": 1} and seen[0]["fix"]["explanation"] == "prima" and "two.py" in seen[0]["fix"]["diff"]
        first = state["proposed"][0]
        new = await call("revise_fix", repo=repo, fix_id=first, indication="in un modo diverso")
        assert new["explanation"] == "seconda" and new["replaces"] == first and new["indications"] == ["in un modo diverso"]
        assert [f["id"] for f in (await call("fixes", repo=repo))["fixes"]] == [new["id"]]
        done = await call("apply_fix", repo=repo, fix_id=new["id"])
        assert done.get("applied") == ["two.py"], (done, new["checks"])
        assert (await call("fixes", repo=repo))["total"] == 0 and "# seconda" in (project / "two.py").read_text()

        await call("search_start", repo=repo, what="orphans")
        await follow()
        assert all(o["answer"]["verdict"] == "never_connected" for o in (await call("orphans", repo=repo))["orphans"])

        assert await call("coverage", repo=repo) == {}
        await call("coverage_start", repo=repo)
        await follow()
        cov = await call("coverage", repo=repo)
        worst = cov["functions"][0]
        assert worst["symbol"] == "load_a" and worst["never_run"] >= 8 and cov["percent"] < 70
        await call("tests_start", repo=repo, scope="all", limit=1)
        seen, state = await follow()
        t = seen[0]["test"]
        assert t["symbol"] == "load_a" and t["status"] == "verified", t
        assert (await call("tests", repo=repo))["tests"][0]["id"] == t["id"] and not (project / t["path"]).exists()
        assert (project / (await call("accept_test", repo=repo, test_id=t["id"]))["path"]).is_file()
        again = await call("accept_test", repo=repo, test_id=t["id"])
        assert again["ok"] is False
    talk(work)


def test_errors_say_what_is_wrong(project, tmp_path):
    (tmp_path / "vuota").mkdir()

    async def work(s, call):
        for args, said in (({"repo": str(tmp_path / "manca")}, "non esiste"), ({"repo": str(tmp_path / "vuota")}, "repository git"),
                           ({"repo": str(project), "settings": {"llm.boh": 1}}, "llm.boh")):
            r = await call("review_start", **args)
            assert r[0] == "error" and said in r[1]
        r = await call("progress", repo=str(project))
        assert r[0] == "error" and "nessun lavoro" in r[1]
        await call("review_start", repo=str(project), scope="range:nonesiste..HEAD", deps=False)
        state = await call("progress", repo=str(project), wait_s=50)
        assert state["state"] == "failed" and "nonesiste" in state["error"]
    talk(work)


def test_settings_for_one_run():
    cfg = cfgmod.override(cfgmod.DEFAULTS, ["llm.max_units=500", 'llm.lenses=["errors"]', "llm.triage=false", "llm.temperature=0"])
    assert (cfg["llm"]["max_units"], cfg["llm"]["lenses"], cfg["llm"]["triage"], cfg["llm"]["temperature"]) == (500, ["errors"], False, 0)
    assert cfgmod.DEFAULTS["llm"]["max_units"] == 30
    for bad in ("llm.nope=1", "nope", "llm.max_units=tanti", "llm.triage=1", "llm.max_units=true"):
        with pytest.raises(ValueError):
            cfgmod.override(cfgmod.DEFAULTS, [bad])
