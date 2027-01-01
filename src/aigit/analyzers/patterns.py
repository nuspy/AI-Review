"""Strutture ripetute che chiedono un pattern: lo stesso lavoro scritto più volte, invece che in un posto solo.

Quattro forme, cercate leggendo la struttura del codice (non il testo: nomi e valori diversi non nascondono la somiglianza):
- similar: funzioni quasi uguali in posti diversi -> una funzione sola con parametri, o un metodo comune;
- dispatch: una lunga catena di confronti sulla stessa cosa -> una tabella, o un oggetto per caso;
- family: classi con gli stessi metodi e nessuna base comune -> un'interfaccia o una classe base;
- clump: gli stessi parametri che viaggiano insieme in molte funzioni -> un oggetto che li tiene.
Se ne valga la pena lo dice il modello, che legge tutti i posti (llm/patterns.py); la modifica che riunisce è una correzione come le altre.
"""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

from ..gitutil import tracked_files
from ..llm.units import _LANGS, _parser
from ..models import Finding, Severity
from ..places import read
from ..scope import Scope
from .orphans import Orphans, _definition_name, is_test

SHINGLE = 5
TITLES = {"similar": "codice quasi uguale", "dispatch": "catena di confronti", "family": "classi con gli stessi metodi", "clump": "parametri che viaggiano insieme"}
_CALL = ("call", "call_expression", "method_invocation", "invocation_expression", "new_expression")
_LITERAL = ("string", "integer", "float", "number", "true", "false", "none", "null")
_IF = ("if_statement", "if_expression")
_PARAM_NAME = re.compile(r"[A-Za-z_]\w*")


class _Fn:
    __slots__ = ("file", "name", "parent", "start", "end", "marks", "params", "weight")

    def __init__(self, file, name, parent, start, end):
        self.file, self.name, self.parent, self.start, self.end = file, name, parent, start, end
        self.marks, self.params, self.weight = set(), (), 0

    @property
    def symbol(self) -> str:
        return f"{self.parent}.{self.name}" if self.parent else self.name

    def place(self) -> dict:
        return {"file": self.file, "symbol": self.symbol, "start": self.start, "end": self.end}


def _tokens(node, src: bytes) -> list[str]:
    """La forma del codice: i tipi dei nodi in ordine, con i soli nomi di ciò che viene chiamato; variabili e valori contano tutti uguali."""
    out, stack = [], [(node, False)]
    while stack:
        n, called = stack.pop()
        if n.type == "comment" or n.type == "expression_statement" and n.named_child_count == 1 and n.named_children[0].type == "string":
            continue
        if n.type.startswith(_LITERAL):
            out.append("lit")
            continue
        if n.child_count == 0:
            out.append("." + n.text.decode("utf-8", "replace") if called else "id" if n.type.endswith("identifier") else n.type)
            continue
        fn = n.child_by_field_name("function") or n.child_by_field_name("name") if n.type in _CALL else None
        last = fn
        while last is not None and last.child_count:
            last = last.children[-1]
        for c in reversed(n.children):
            stack.append((c, c == last))
        if last is not None and last != fn:
            out.append("." + last.text.decode("utf-8", "replace"))
    return out


def _branches(node, src: bytes) -> tuple[str, int]:
    """(la cosa confrontata, quanti rami) di una catena if/elif/else if; ("", 0) se i rami non confrontano sempre la stessa cosa."""
    subjects, n = [], node
    while n is not None:
        cond = n.child_by_field_name("condition")
        text = src[cond.start_byte:cond.end_byte].decode("utf-8", "replace").strip("() \n") if cond is not None else ""
        m = re.match(r"(?:!?\s*)([\w.$\[\]\"']+(?:\(\))?)\s*(?:===?|in\b|\.startswith\b|\.startsWith\b|\.equals\b)", text)
        subjects.append(re.sub(r"\.(startswith|startsWith|equals)$", "", m.group(1)) if m else "")
        elifs = [c for c in n.children if c.type == "elif_clause"]
        for e in elifs:
            c = e.child_by_field_name("condition")
            t = src[c.start_byte:c.end_byte].decode("utf-8", "replace").strip("() \n") if c is not None else ""
            m = re.match(r"(?:!?\s*)([\w.$\[\]\"']+(?:\(\))?)\s*(?:==|in\b|\.startswith\b)", t)
            subjects.append(re.sub(r"\.startswith$", "", m.group(1)) if m else "")
        alt = n.child_by_field_name("alternative")
        if alt is not None and alt.type == "else_clause" and not elifs:
            alt = next((c for c in alt.named_children if c.type in _IF), None)
        n = alt if alt is not None and alt.type in _IF else None
    named = [s for s in subjects if s]
    best = max(set(named), key=named.count) if named else ""
    return best, named.count(best)


class Patterns(Orphans):
    name = "patterns"

    def run(self, cmd: list[str], scope: Scope) -> list[Finding]:
        exclude = {*self.options.get("exclude", []), ".git", ".venv", "venv", "node_modules", "target", "build", "dist", "__pycache__", ".aigit"}
        want = set(scope.files)
        fns: list[_Fn] = []
        chains, methods, bases = [], defaultdict(dict), {}
        for f in tracked_files(scope.repo):
            ext = Path(f).suffix.lower()
            if ext not in _LANGS or is_test(f) or set(Path(f).parts) & exclude:
                continue
            parser, text = _parser(ext), read(scope.repo, f)
            if parser is None or text is None or len(text) > 1_500_000:
                continue
            self._read(f, text.encode("utf-8"), parser, _LANGS[ext][2], fns, chains, methods, bases)
        groups = [*self._similar(fns), *self._chains(chains), *self._families(methods, bases), *self._clumps(fns)]
        out = []
        for kind, places, about in groups:
            here = [p for p in places if p["file"] in want]
            if not here:
                continue
            first = here[0]
            info = {"kind": kind, "about": about, "places": places}
            lines = (read(scope.repo, first["file"]) or "").split("\n")
            out.append(Finding(self.name, kind, "pattern", Severity.LOW, message(info), first["file"], first["start"], first["start"], confidence=0.6,
                               evidence=lines[first["start"] - 1].strip(), extra={"pattern": info, "symbol": first["symbol"], "end": first["end"],
                                                                                   "places": [p for p in places if p is not first]}))
        return out

    # ------------------------------------------------------------------------ lettura
    def _read(self, file: str, src: bytes, parser, defs: set, fns: list, chains: list, methods: dict, bases: dict) -> None:
        least = int(self.options.get("min_lines", 8))
        stack = [(parser.parse(src).root_node, "", "", None)]
        while stack:
            node, parent, inside, fn = stack.pop()
            name = _definition_name(node, src, defs)
            if name:
                start, end = node.start_point[0] + 1, node.end_point[0] + 1
                if "class" in node.type or node.type in ("impl_item", "struct_item"):
                    sup = node.child_by_field_name("superclasses") or node.child_by_field_name("superclass") or node.child_by_field_name("interfaces") \
                        or next((c for c in node.children if c.type in ("class_heritage", "base_list")), None)
                    bases[file, name] = (sup is not None and bool(sup.named_child_count), start, end)
                else:
                    fn = _Fn(file, name, parent, start, end)
                    ps = node.child_by_field_name("parameters") or getattr(node.child_by_field_name("value"), "child_by_field_name", lambda _: None)("parameters")
                    if ps is not None:
                        names = [_PARAM_NAME.search(c.text.decode("utf-8", "replace")) for c in ps.named_children]
                        fn.params = tuple(m.group(0) for m in names if m and m.group(0) not in ("self", "cls", "this", "args", "kwargs", "_"))
                    if parent:
                        methods[file, parent][name] = fn
                    if end - start + 1 >= least:
                        body = node.child_by_field_name("body") or node
                        toks = _tokens(body, src)
                        fn.weight = len(toks)
                        fn.marks = {hash(tuple(toks[i:i + SHINGLE])) for i in range(max(0, len(toks) - SHINGLE + 1))}
                    fns.append(fn)
                parent = name
            if node.type in _IF and not inside:
                subject, n = _branches(node, src)
                if n >= int(self.options.get("min_branches", 8)):
                    chains.append((file, subject, n, node.start_point[0] + 1, node.end_point[0] + 1, fn.symbol if fn else ""))
            chained = "x" if node.type in _IF else ""
            for c in reversed(node.children):
                stack.append((c, parent, chained if c.type in _IF or c.type == "else_clause" else "", fn))

    # ------------------------------------------------------------------------ le quattro forme
    def _similar(self, fns: list[_Fn]):
        """Gruppi di funzioni con la stessa forma: coppie sopra la soglia, unite finché ognuna somiglia alla prima del gruppo."""
        need = float(self.options.get("similarity", 0.7))
        big = [f for f in fns if f.weight >= 40 and f.marks]
        where = defaultdict(list)
        for i, f in enumerate(big):
            for m in f.marks:
                where[m].append(i)
        met: set[tuple[int, int]] = set()
        for ids in where.values():
            if 2 <= len(ids) <= 40:                                           # una forma che hanno tutti non distingue nessuno
                for a, i in enumerate(ids):
                    met.update((i, k) for k in ids[a + 1:])
        pairs = []
        for i, k in met:
            a, b = big[i], big[k]
            if min(len(a.marks), len(b.marks)) < need * max(len(a.marks), len(b.marks)):
                continue
            n = len(a.marks & b.marks)
            score = n / (len(a.marks) + len(b.marks) - n)
            if score >= need and not (a.file == b.file and a.start <= b.end and b.start <= a.end):
                pairs.append((score, i, k))
        home: dict[int, int] = {}
        teams: dict[int, list[int]] = {}
        linked = {(i, k) for _, i, k in pairs}
        for _score, i, k in sorted(pairs, reverse=True):
            a, b = home.get(i), home.get(k)
            if a is None and b is None:
                home[i] = home[k] = i
                teams[i] = [i, k]
            elif a is None or b is None:
                lead, new = (b, i) if a is None else (a, k)
                if (min(lead, new), max(lead, new)) in linked:
                    home[new] = lead
                    teams[lead].append(new)
        for ids in teams.values():
            ids.sort(key=lambda i: (big[i].file, big[i].start))
            total = sum(big[i].end - big[i].start + 1 for i in ids)
            longest = max(big[i].end - big[i].start + 1 for i in ids)
            yield "similar", [big[i].place() for i in ids], f"{len(ids)} funzioni quasi uguali, {total} righe in tutto: riunite ne restano circa {longest}"

    def _chains(self, chains):
        for file, subject, n, start, end, symbol in chains:
            yield "dispatch", [{"file": file, "symbol": symbol or "livello modulo", "start": start, "end": end}], f"{n} rami che confrontano «{subject}»"

    def _families(self, methods: dict, bases: dict):
        least = int(self.options.get("family_methods", 3))
        by_class = {k: {m for m in v if not m.startswith("_")} for k, v in methods.items() if k in bases and not bases[k][0]}
        keys = [k for k, v in by_class.items() if len(v) >= least]
        owners = defaultdict(set)
        for k in keys:
            for m in by_class[k]:
                owners[m].add(k)
        done = set()
        for k in keys:
            if k in done:
                continue
            near = defaultdict(int)
            for m in by_class[k]:
                for o in owners[m]:
                    near[o] += 1
            team = [o for o, n in near.items() if o not in done and n >= least and n / len(by_class[k] | by_class[o]) >= 0.5]
            if len(team) >= 2:
                shared = set.intersection(*(by_class[o] for o in team))
                if len(shared) >= least:
                    done |= set(team)
                    yield "family", [{"file": o[0], "symbol": o[1], "start": bases[o][1], "end": bases[o][2]} for o in sorted(team)], \
                        f"{len(team)} classi con gli stessi metodi ({', '.join(sorted(shared)[:6])}) e nessuna base comune"

    def _clumps(self, fns: list[_Fn]):
        size, least = int(self.options.get("clump_params", 5)), int(self.options.get("clump_functions", 5))
        by_param = defaultdict(set)
        for i, f in enumerate(fns):
            for p in f.params:
                by_param[p].add(i)
        used: set[int] = set()
        for i, f in sorted(enumerate(fns), key=lambda x: -len(x[1].params)):
            if len(f.params) < size or i in used:
                continue
            shared, team = set(f.params), {i}
            for k in sorted(set().union(*(by_param[p] for p in f.params)) - used - {i}, key=lambda k: -len(shared & set(fns[k].params))):
                both = shared & set(fns[k].params)
                if len(both) < size:
                    break
                shared, team = both, team | {k}
            if len(team) >= least:
                used |= team
                places = [fns[k].place() for k in sorted(team, key=lambda k: (fns[k].file, fns[k].start))]
                yield "clump", places, f"{len(team)} funzioni ricevono sempre insieme {', '.join(p for p in f.params if p in shared)}"


def message(info: dict) -> str:
    """Il problema in parole; dopo il modello anche quale pattern, perché e come."""
    where = ", ".join(f"«{p['symbol']}» ({p['file']})" for p in info["places"][:4]) + (f" e altre {len(info['places']) - 4}" if len(info["places"]) > 4 else "")
    text = f"{TITLES[info['kind']].capitalize()}: {info['about']}. Dove: {where}."
    a = info.get("answer")
    if not a:
        return text
    if not a["worth"]:
        return f"{text} Meglio lasciarlo così: {a['why']}"
    return f"{text} Pattern: {a['pattern']}. {a['what']} Come: {a['plan']} Perché: {a['why']}"
