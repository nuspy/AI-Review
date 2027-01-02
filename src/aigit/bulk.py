"""Le correzioni in blocco: quelle che si possono applicare tutte insieme, gia' provate, con una spunta per ognuna.

Due gruppi. «Formali»: le calcola uno strumento (Ruff, ESLint, Clippy) che le dichiara sicure, cioe' che non cambiano cosa fa il programma. «Dimostrate»: proposte del
modello che hanno passato tutte le prove. Il blocco intero si scrive in una copia del progetto e li' si eseguono i test: se uno si rompe, si cerca quale correzione e' stata,
le si toglie la spunta e si dice perche'. Nel progetto non si scrive niente finche' la persona non lo applica.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import bench, changes, commits, fixes, gitutil, lostnames, worth
from .analyzers.base import find_tool, run_on
from .models import STATUS_FIXED, STATUS_OPEN
from .scope import Scope

ROUNDS = 8                   # correzioni che toccano le stesse righe si applicano una dopo l'altra


@dataclass
class Item:
    kind: str                # formal | proved
    tool: str
    rule: str
    file: str
    line: int
    message: str
    before: str = ""
    after: str = ""
    edits: list[list] = field(default_factory=list)       # [inizio, fine, testo] in caratteri, sul file di partenza
    fix: int = 0
    files: list[str] = field(default_factory=list)
    on: bool = True
    why: str = ""            # perche' non ha la spunta
    passed: bool = False     # il blocco provato la conteneva
    id: str = ""

    def key(self) -> tuple:
        return (self.file, self.tool, self.rule, self.message)


# ---------------------------------------------------------------------------- le formali
def _offsets(text: str) -> list[int]:
    out, at = [0], 0
    for line in text.split("\n"):
        at += len(line) + 1
        out.append(at)
    return out


def _shown(text: str, edits: list[list]) -> tuple[int, str, str]:
    """(riga, prima, dopo) delle righe toccate."""
    a, b = min(e[0] for e in edits), max(e[1] for e in edits)
    start, end = text.rfind("\n", 0, a) + 1, text.find("\n", b - 1 if b > a and text[b - 1:b] == "\n" else b)
    end = len(text) if end < 0 else end
    new = _write(text[start:end], [[x - start, y - start, t] for x, y, t in edits])
    return text.count("\n", 0, a) + 1, text[start:end], new


def _write(text: str, edits: list[list]) -> str:
    for a, b, t in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
        text = text[:a] + t + text[b:]
    return text


def _ruff(root: Path, files: list[str], cfg: dict, read) -> list[Item]:
    opts = cfg.get("analyzers", {}).get("ruff", {})
    files = [f for f in files if f.endswith((".py", ".pyi"))]
    cmd = [str(opts["path"])] if opts.get("path") else find_tool("ruff", root)
    if not files or not cmd or opts.get("enabled") is False:
        return []
    more = str(cfg.get("bulk", {}).get("ruff_rules") or "")
    args = [str(a) for a in opts.get("args") or []] + (["--extend-select", more] if more else [])
    out = []
    for r in run_on([*cmd, "check", "--output-format", "json", "--no-cache", "--exit-zero", *args], files, root):
        try:
            rows = json.loads(r.stdout)
        except ValueError:
            raise RuntimeError((r.stderr or r.stdout).strip()[-400:]) from None
        for it in rows:
            fx = it.get("fix") or {}
            if fx.get("applicability") != "safe" or not it.get("code"):
                continue
            rel = Path(it["filename"]).resolve().relative_to(root.resolve()).as_posix()
            text = read(rel)
            at = _offsets(text)
            spot = lambda p, at=at, n=len(text): min(n, at[min(p["row"], len(at)) - 1] + p["column"] - 1)          # noqa: E731
            out.append(Item("formal", "ruff", it["code"], rel, 0, it["message"], edits=[[spot(e["location"]), spot(e["end_location"]), e["content"].replace("\r\n", "\n")] for e in fx["edits"]]))
    return out


def _eslint(root: Path, files: list[str], cfg: dict, read) -> list[Item]:
    """ESLint del progetto: le sue correzioni (`fix`) per definizione non cambiano cosa fa il codice."""
    from .analyzers.base import run
    from .analyzers.js_tools import EXTS, _has_config, _local_bin
    from .analyzers.projects import rel as to_rel
    from .analyzers.projects import roots
    if cfg.get("analyzers", {}).get("eslint", {}).get("enabled") is False:
        return []
    out = []
    scope = Scope(root, "all", "", "", [f for f in files if f.endswith(EXTS)], {})
    for base, mine in roots(scope, EXTS, ("package.json",)).items() if scope.files else ():
        exe = _local_bin(base, root)
        if not exe or not _has_config(base, root):
            continue
        r = run([exe, "-f", "json", "--", *[str((root / f).relative_to(base)) for f in mine]], base)
        for fr in json.loads(r.stdout[r.stdout.index("["):]) if "[" in r.stdout else []:
            rel = to_rel(fr.get("filePath", ""), base, root)
            raw = (root / rel).read_bytes().decode("utf-8", errors="replace") if rel else ""
            for m in fr.get("messages", []) if rel else ():
                if m.get("fix") and m.get("ruleId"):
                    spans = [_units(raw, n) for n in m["fix"]["range"]]
                    out.append(Item("formal", "eslint", m["ruleId"], rel, 0, m.get("message", ""), edits=[[*spans, m["fix"]["text"].replace("\r\n", "\n")]]))
    return out


def _units(raw: str, n: int) -> int:
    """Da posizione in unita' UTF-16 del file com'e' su disco a posizione in caratteri del testo con \\n."""
    return len(raw.encode("utf-16-le")[:2 * n].decode("utf-16-le", errors="ignore").replace("\r\n", "\n"))


def _clippy(root: Path, files: list[str], cfg: dict, read) -> list[Item]:
    from .analyzers.base import run
    from .analyzers.projects import rel as to_rel
    from .analyzers.projects import roots
    cmd = find_tool("cargo")
    files = [f for f in files if f.endswith(".rs")]
    if not files or not cmd or cfg.get("analyzers", {}).get("clippy", {}).get("enabled") is False:
        return []
    out, seen = [], set()
    for base in roots(Scope(root, "all", "", "", files, {}), (".rs",), ("Cargo.toml",)):
        for line in run([*cmd, "clippy", "--message-format=json", "--quiet"], base, timeout=900).stdout.splitlines():
            m = (json.loads(line).get("message") or {}) if line.startswith("{") else {}
            if not isinstance(m, dict) or not m.get("code"):
                continue
            for group in [m, *m.get("children", [])]:
                spans = [s for s in group.get("spans", []) if s.get("suggestion_applicability") == "MachineApplicable" and s.get("suggested_replacement") is not None]
                rels = {to_rel(s["file_name"], base, root) for s in spans}
                if len(rels) != 1 or not (rel := rels.pop()) or rel not in files:
                    continue
                raw = (root / rel).read_bytes()
                at = lambda n, raw=raw: len(raw[:n].decode("utf-8", errors="ignore").replace("\r\n", "\n"))           # noqa: E731
                it = Item("formal", "clippy", m["code"]["code"], rel, 0, m.get("message", ""), edits=[[at(s["byte_start"]), at(s["byte_end"]), s["suggested_replacement"]] for s in spans])
                if (it.key(), str(it.edits)) not in seen:
                    seen.add((it.key(), str(it.edits)))
                    out.append(it)
    return out


def formal(root: Path, files: list[str], cfg: dict) -> list[Item]:
    """Le correzioni che gli strumenti dichiarano sicure, per i file di `root`."""
    texts: dict[str, str] = {}

    def read(rel: str) -> str:
        if rel not in texts:
            texts[rel] = fixes._read(root, rel)[0]
        return texts[rel]
    same: dict[tuple, Item] = {}
    never = {r.strip() for r in str(cfg.get("bulk", {}).get("skip_rules") or "").split(",")}
    for x in (x for tool in (_ruff, _eslint, _clippy) for x in tool(root, files, cfg, read) if x.rule not in never):
        twin = same.setdefault((x.file, x.tool, x.rule, str(x.edits)), x)
        if twin is not x:                                   # due avvisi con la stessa modifica (due nomi inutili nella stessa riga): una voce sola
            twin.message += " · " + x.message
    out = list(same.values())
    for x in out:
        x.files = [x.file]
        x.line, x.before, x.after = _shown(read(x.file), x.edits)
    return sorted(out, key=lambda x: (x.tool, x.rule, x.file, x.line))


# ---------------------------------------------------------------------------- il blocco scritto
def _merge(now: str, base: str, new: str) -> str | None:
    """Le modifiche da `base` a `new` riportate su `now`; None se toccano le stesse righe."""
    if now == base:
        return new
    with tempfile.TemporaryDirectory() as d:
        names = []
        for name, text in (("now", now), ("base", base), ("new", new)):
            (Path(d) / name).write_bytes(text.encode("utf-8"))
            names.append(name)
        r = subprocess.run(["git", "merge-file", "-p", *names], cwd=d, capture_output=True)
    return r.stdout.decode("utf-8", errors="replace") if r.returncode == 0 else None


class Written:
    """Il testo dei file con dentro un insieme di correzioni."""
    def __init__(self, b: bench.Bench, cfg: dict, store):
        self.b, self.cfg, self.store = b, cfg, store
        self.start: dict[str, tuple[str | None, bool]] = {}
        self.left: dict[str, str] = {}                      # id -> perche' non c'e' entrata

    def was(self, rel: str) -> tuple[str | None, bool]:
        if rel not in self.start:
            self.start[rel] = fixes._read(self.b.repo, rel) if (self.b.repo / rel).is_file() else (None, False)
        return self.start[rel]

    def texts(self, items: list[Item]) -> dict[str, str]:
        out: dict[str, str] = {}
        self.left = {}
        todo: dict[str, list[Item]] = {}
        for x in items:
            if x.kind == "formal":
                todo.setdefault(x.file, []).append(x)
        later: dict[str, Counter] = {}
        for rel, xs in todo.items():
            text, end, edits = self.was(rel)[0], -1, []
            for x in sorted(xs, key=lambda x: min(e[0] for e in x.edits)):
                if min(e[0] for e in x.edits) <= end:
                    later.setdefault(rel, Counter())[x.key()] += 1
                    continue
                edits += x.edits
                end = max(e[1] for e in x.edits)
            out[rel] = _write(text, edits)
        for _ in range(ROUNDS):                             # quelle rimaste si ricalcolano sul testo gia' corretto
            if not later:
                break
            for rel in later:
                self.b.put(rel, out[rel], self.was(rel)[1])
            again: dict[str, Counter] = {}
            by_file: dict[str, list[Item]] = {}
            for x in formal(self.b.tmp, sorted(later), self.cfg):
                by_file.setdefault(x.file, []).append(x)
            for rel, want in later.items():
                end, edits = -1, []
                for x in sorted(by_file.get(rel, []), key=lambda x: min(e[0] for e in x.edits)):
                    if not want[x.key()]:
                        continue
                    if min(e[0] for e in x.edits) <= end:
                        again[rel] = want
                        continue
                    want[x.key()] -= 1
                    edits += x.edits
                    end = max(e[1] for e in x.edits)
                out[rel] = _write(out[rel], edits)
            later = again
        for x in items:
            if x.kind != "proved":
                continue
            try:
                new, old, _ = fixes.materialize(self.store, self.b.repo, self.store.get_fix(x.fix))
            except ValueError as e:
                self.left[x.id] = str(e)
                continue
            joined = {}
            for rel in new:
                now = out.get(rel, self.was(rel)[0])
                joined[rel] = new[rel] if now is None and old[rel] is None else _merge(now or "", old[rel] or "", new[rel])
            if any(t is None for t in joined.values()):
                self.left[x.id] = "tocca le stesse righe di un'altra del blocco: si applica dopo, da sola"
                continue
            out.update(joined)
        return {rel: t for rel, t in out.items() if t != self.was(rel)[0]}

    def lay(self, texts: dict[str, str]) -> None:
        """La copia diventa: il progetto com'e', piu' questi testi."""
        for rel in set(self.b.dirty) - set(texts):
            self.b.put(rel, *(self.was(rel)))
        for rel, text in texts.items():
            self.b.put(rel, text, self.was(rel)[1])


# ---------------------------------------------------------------------------- la prova
def _pick(items: list[Item], breaks) -> list[Item]:
    """Quali correzioni rompono, cercate per meta': si allunga il blocco finche' si rompe, e l'ultima aggiunta e' la colpevole. Si ripete finche' il resto passa."""
    rest, guilty = list(items), []
    while rest and breaks(rest):
        lo, hi = 0, len(rest)                               # rest[:lo] passa, rest[:hi] rompe
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if breaks(rest[:mid]):
                hi = mid
            else:
                lo = mid
        guilty.append(rest.pop(hi - 1))
    return guilty


def _quick(w: Written, texts: dict[str, str]) -> dict[str, str]:
    """I file che il blocco rovina, visti senza eseguire niente: sintassi, nomi tolti e ancora usati."""
    bad: dict[str, str] = {}
    for rel, text in texts.items():
        if fixes._syntax_errors(rel, text) and not fixes._syntax_errors(rel, w.was(rel)[0] or ""):
            bad[rel] = "il file non si legge piu'"
    was = {rel: w.was(rel)[0] for rel in texts}
    for rel, gone in lostnames.lost_from(w.b.repo, was, texts):
        bad.setdefault(rel, f"toglie un nome ancora usato: {gone}")
    for rel, name in lostnames.unmade(w.b.repo, was, texts):
        bad.setdefault(rel, f"usa un nome che nessuno crea: {name}")
    return bad


def try_block(b: bench.Bench, cfg: dict, store, items: list[Item], say=lambda _t: None) -> dict:
    """Prova le correzioni con la spunta, tutte insieme; toglie la spunta a quelle che rompono qualcosa. Torna cosa e' stato provato."""
    bcfg = cfg.get("bulk", {})
    w = Written(b, cfg, store)
    on = lambda: [x for x in items if x.on]                 # noqa: E731

    def off(x: Item, why: str) -> None:
        x.on, x.why = False, why

    texts = w.texts(on())
    for x in items:
        if x.id in w.left:
            off(x, w.left[x.id])
    for rel, why in _quick(w, texts).items():           # di un file che si rovina si cerca la colpevole dentro quel file
        mine = [x for x in on() if rel in x.files]
        found = _pick(mine, lambda xs, rel=rel: rel in _quick(w, w.texts(xs)))
        for x in found:
            off(x, why)
    texts = w.texts(on())
    out: dict = {"files": len(texts), "tests": [], "state": "no_tests"}
    how = bcfg.get("tests", "related")
    if not texts or how == "never":
        return {**out, "detail": "test disattivati" if texts else "niente da provare"}
    py = bench.interpreter(b.repo, cfg)
    if py is None:
        return {**out, "detail": "pytest non c'e' ne' nell'ambiente del progetto ne' in quello di aigit"}
    args = [str(a) for a in bcfg.get("pytest_args") or []]
    limit = int(bcfg.get("test_timeout_s", 3600))
    if how == "all":
        rels = [str(r) for r in bcfg.get("test_paths") or []]
    else:
        most = int(bcfg.get("tests_per_file", 3))
        rels = sorted({t for rel in texts for t in bench.related_tests(b.repo, [rel], [], most)})
    if how != "all" and not rels:
        return {**out, "detail": "nessun test nomina questi file"}
    say(f"provo {len(on())} correzioni in {len(texts)} file con {len(rels) or 'tutti i'} file di test")
    w.lay(texts)
    ok, bad, tail = bench.pytest(b, py, rels, limit, args)
    out["tests"] = rels
    if ok is None:
        return {**out, "state": "unproven", "detail": tail.splitlines()[-1] if tail else "i test non hanno risposto"}
    if not ok:
        say(f"{len(bad) or 'alcuni'} test falliscono: guardo quali fallivano gia' prima")
        where = sorted({t.split("::")[0] for t in bad}) or rels
        w.lay({})
        _, was, _ = bench.pytest(b, py, where, limit, args)
        broken = sorted(bad - was)
        if broken:                                          # una seconda volta: un test che a volte fallisce da solo non accusa nessuno
            w.lay(texts)
            _, twice, _ = bench.pytest(b, py, broken, limit)
            broken = sorted(set(broken) & twice)
        if broken:
            say(f"{len(broken)} test rotti dal blocco: cerco da quale correzione")

            def breaks(xs: list[Item]) -> bool:
                w.lay(w.texts(xs))
                good, _, _ = bench.pytest(b, py, broken, limit)
                return good is False
            for x in _pick(on(), breaks):
                off(x, f"rompe un test: {', '.join(broken[:3])}")
        elif not bad:
            return {**out, "state": "unproven", "detail": tail[-600:]}
        out["already_failing"] = sorted(bad & was)[:50]
        out["broken"] = broken
    return {**out, "state": "passed", "detail": f"{len(rels) or 'tutti i'} file di test"}


# ---------------------------------------------------------------------------- quello che la persona vede
def _file(repo: Path) -> Path:
    return repo / ".aigit" / "bulk.json"


def load(repo: Path) -> dict:
    try:
        return json.loads(_file(repo).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"items": [], "left_out": {}, "base": {}, "tried": {}, "made": 0, "scope": ""}


def _save(repo: Path, d: dict) -> None:
    tmp = _file(repo).with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    tmp.replace(_file(repo))


def _sha(repo: Path, rel: str) -> str:
    p = repo / rel
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else ""


def _name(x: Item) -> str:
    return "|".join([x.file, x.tool, x.rule, re.sub(r"\s+", " ", x.before).strip()])


def find(repo: Path, cfg: dict, store, scope: Scope, say=lambda _t: None) -> dict:
    """Cerca le correzioni del blocco, le prova tutte insieme e tiene l'elenco."""
    from .llm.redact import is_sensitive_file
    say("cerco le correzioni che gli strumenti dichiarano sicure")
    tracked = set(gitutil.tracked_files(repo))
    files = [f for f in scope.files if f in tracked and (repo / f).is_file() and not is_sensitive_file(f)]
    items = formal(repo, files, cfg) if cfg.get("bulk", {}).get("formal", True) else []
    if cfg.get("bulk", {}).get("proved", True):
        changes.sync(store, repo)
        for r in store.fixes():
            if r["status"] == "proposed" and r["verification"] == "verified" and not r["recheck"]:
                mine = sorted(json.loads(r["base"]))
                if set(mine) & set(files):
                    outside = any(((store.finding_by_fp(fp) or {"extra": {}})["extra"].get("judge") or {}).get("outside") for fp in json.loads(r["members"]))
                    new, was, _ = fixes.materialize(store, repo, r)
                    unfit = worth.unfit(cfg, fixes.members_of(store, r), was, new)
                    items.append(Item("proved", "modello", "", r["file"], r["line"], r["explanation"], fix=r["id"], files=mine, on=not outside and not unfit,
                                      why=unfit or ("si basa su un fatto fuori dal progetto: controllalo prima" if outside else "")))
    kept = load(repo).get("left_out", {})
    for i, x in enumerate(items, 1):
        x.id = str(i)
        if _name(x) in kept:
            x.on, x.why = False, kept[_name(x)]
    base = {rel: _sha(repo, rel) for x in items for rel in x.files}
    tried: dict = {"state": "no_tests", "detail": "niente da provare", "tests": [], "files": 0}
    if items:
        with bench.borrow(repo, cfg) as b:
            if b is None:
                tried["detail"] = "progetto oltre fixes.copy_limit_mb: il blocco non si prova"
            else:
                tried = try_block(b, cfg, store, items, say)
    for x in items:
        x.passed = x.on and tried["state"] == "passed"
    d = {"made": time.time(), "scope": scope.spec or scope.kind, "items": [asdict(x) for x in items], "left_out": kept, "base": base, "tried": tried}
    _save(repo, d)
    return d


def choose(repo: Path, ids: list[str], on: bool) -> dict:
    """Mette o toglie la spunta."""
    d, want = load(repo), set(ids)
    unknown = want - {x["id"] for x in d["items"]}
    if unknown:
        raise ValueError(f"non sono nel blocco: {', '.join(sorted(unknown))}")
    for x in d["items"]:
        if x["id"] in want:
            x["on"] = on
    _save(repo, d)
    return d


def _groups(items: list[Item], most: int) -> list[list[Item]]:
    """Un gruppo per commit: le correzioni di una regola insieme (per cartella, se toccano piu' di `most` file), ogni modifica del modello da sola."""
    touched: dict[tuple, set[str]] = {}
    for x in items:
        touched.setdefault((x.tool, x.rule), set()).add(x.file)
    out: dict[tuple, list[Item]] = {}
    for x in items:
        out.setdefault((x.tool, x.rule, x.file.split("/")[0] if len(touched[x.tool, x.rule]) > most else "") if x.kind == "formal" else ("modello", x.id), []).append(x)
    return list(out.values())


def _commit_text(store, group: list[Item], every: list[Item]) -> tuple[str, str]:
    x = group[0]
    if x.kind == "proved":
        return store.get_fix(x.fix)["commit_line"] or f"{Path(x.file).stem}: {x.message}", x.message
    name = x.rule
    if x.tool == "ruff" and (cmd := find_tool("ruff")):
        said = subprocess.run([*cmd, "rule", x.rule, "--output-format", "json"], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
        name = f"{json.loads(said)['name']} ({x.rule})" if said.strip().startswith("{") else x.rule
    part = f" in {x.file.split('/')[0]}" if sum(y.rule == x.rule and y.tool == x.tool for y in every) > len(group) else ""
    return f"lint: {name}{part}, {len(group)} correction{'s' if len(group) > 1 else ''} by {x.tool}", ""


def apply(repo: Path, cfg: dict, store, *, ids: list[str] | None = None, rules: list[str] | None = None, force: bool = False, commit: bool | None = None) -> dict:
    """Scrive nel progetto tutte le correzioni con la spunta (o solo `ids`, o solo quelle di queste regole), in un colpo.
    Con `commit` (o `fixes.commit`) un commit per ogni regola e uno per ogni modifica del modello.
    Quelle lasciate senza spunta si ricordano: la prossima volta si ripresentano senza."""
    with changes.one_at_a_time(repo):
        d = load(repo)
        items = [Item(**x) for x in d["items"]]
        chosen = [x for x in items if (x.id in set(ids) if ids else x.on) and (not rules or x.rule in rules)]
        if not chosen:
            raise ValueError("nessuna correzione scelta")
        moved = sorted({rel for x in chosen for rel in x.files if _sha(repo, rel) != d["base"].get(rel)})
        if moved:
            raise ValueError(f"questi file sono cambiati da quando il blocco e' stato provato: {', '.join(moved[:8])}. Cerca di nuovo")
        unproven = [x for x in chosen if not x.passed]
        if unproven and not force:
            why = sorted({x.why or d["tried"].get("detail", "") for x in unproven})
            raise ValueError(f"{len(unproven)} non hanno passato le prove ({'; '.join(w for w in why if w)[:400]}): toglile o usa --force")
        each = commits.wanted(cfg, commit)
        if each:
            commits.check_clean(repo, sorted({rel for x in chosen for rel in x.files}))
        steps: list[tuple[list[Item], dict[str, str]]] = []
        with bench.borrow(repo, {**cfg, "fixes": {**cfg.get("fixes", {}), "copy_limit_mb": 10 ** 6}}) as b:
            w = Written(b, cfg, store)
            if each:
                so_far: list[Item] = []
                for group in _groups(chosen, int(cfg["fixes"].get("commit_files", 20))):
                    so_far += group
                    steps.append((group, w.texts(so_far)))
            texts = w.texts(chosen)
        done = [x for x in chosen if x.id not in w.left]
        branch = commits.go_to_branch(repo, cfg) if each else ""
        made, now = [], {}
        sha_of: dict[tuple, str] = {}
        closed: dict[str, list[str]] = {}
        for group, upto in [*steps, ([], texts)]:                              # l'ultimo passo e' il blocco intero, com'e' stato provato
            fresh = {rel: t for rel, t in upto.items() if now.get(rel) != t}
            for rel, text in fresh.items():
                fixes._write(repo / rel, text, w.was(rel)[1])
            now.update(fresh)
            if each and fresh:
                proved = [x.fix for x in group if x.kind == "proved"]
                made.append(commits.make(repo, cfg, sorted(fresh), *_commit_text(store, group or chosen, chosen), store=store, fixes=proved,
                                         problems=[fp for i in proved for fp in json.loads(store.get_fix(i)["members"])]))
                sha_of.update({(x.file, x.rule): made[-1] for x in group if x.kind == "formal"})
        for x in done:
            if x.kind == "proved":
                row = store.get_fix(x.fix)
                store.update_fix(x.fix, applied_files=sorted(json.loads(row["base"])), status="applied")
                for fp in json.loads(row["members"]):
                    if store.problem(fp) is not None:
                        store.mark(fp, STATUS_FIXED, f"correzione #{x.fix}")
        gone = Counter(x.key() for x in done if x.kind == "formal")
        for p in store.problems():
            f = store.finding_by_fp(p["fingerprint"]) if (p["file"], p["source"]) in {(k[0], k[1]) for k in gone} else None
            state = store.finding_state(p["fingerprint"]) if f else None
            if f and gone[(f["file"], f["source"], f["rule_id"], f["message"])] and (state is None or state["status"] == STATUS_OPEN):
                gone[(f["file"], f["source"], f["rule_id"], f["message"])] -= 1
                store.mark(p["fingerprint"], STATUS_FIXED, "correzioni in blocco")
                if (sha := sha_of.get((f["file"], f["rule_id"]))):
                    closed.setdefault(sha, []).append(p["fingerprint"])
        for sha, fps in closed.items():
            store.commit_problems(sha, fps)
        if not ids and not rules:
            d["left_out"].update({_name(x): x.why or "l'hai lasciata fuori" for x in items if not x.on and x.kind == "formal"})
        ids_done = {x.id for x in done}
        d["items"] = [x for x in d["items"] if x["id"] not in ids_done and not (set(x["files"]) & set(texts) and x["kind"] == "formal")]
        d["again"] = len(items) - len(done) - len(d["items"])                  # dei file appena scritti: le loro posizioni non valgono piu'
        _save(repo, d)
        changes.sync(store, repo)
    return {"applied": len(done), "files": sorted(texts), "not_joined": {x.id: w.left[x.id] for x in chosen if x.id in w.left}, "left": len(d["items"]), "look_again": d["again"], "commits": made, "branch": branch}
