"""Cio' che serve sapere di un pezzo di codice per controllare una modifica, letto dalla grammatica del suo linguaggio."""
from __future__ import annotations

import functools
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

IDS = ("identifier", "type_identifier", "shorthand_property_identifier", "field_identifier", "property_identifier", "constant", "name", "namespace_identifier", "simple_identifier")


@dataclass
class Fn:
    """Una funzione vista da chi la chiama."""
    name: str                                     # con il contenitore davanti: Classe.metodo
    start: int
    end: int
    parameters: str = ""
    returns: list[str] = field(default_factory=list)
    yields: list[str] = field(default_factory=list)
    raises: list[str] = field(default_factory=list)
    least: int = 0                                # quanti valori servono, e quanti al massimo (None: quanti si vuole)
    most: int | None = None
    node: object = field(default=None, repr=False, compare=False)

    def seen(self) -> dict[str, list[str]]:
        return {"parameters": [self.parameters], "returns": sorted(set(self.returns)), "yields": sorted(set(self.yields)), "raises": sorted(set(self.raises))}


@dataclass
class Call:
    line: int
    chain: str                                    # com'e' scritta: os.chmod, obj->go, Math.Max
    given: int = 0
    unsure: bool = False                          # passa valori che si contano solo mentre gira (...x)

    @property
    def name(self) -> str:
        return re.split(r"[^\w$]+", self.chain)[-1]

    @property
    def owner(self) -> str:
        return re.split(r"[^\w$]+", self.chain)[0] if re.search(r"[^\w$]", self.chain) else ""


def words(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def walk(node):
    stack = [node]
    while stack:
        n = stack.pop()
        yield n
        stack.extend(reversed(n.children))


OWN = re.compile(r"(?<![\w$.])(?:\$?this|self|Self|cls)(?:\?\.|\.|->|::)\$?#?([A-Za-z_]\w*)")
HEIR = re.compile(r"(?m)^[ \t]*(?:[\w@]+[ \t]+)*(?:class|struct|interface|object|impl|trait)\b[^\n{;]*(?:\bextends\b|\bfor\b|<(?![^<>\n{]*>\s*[{(])|[^:]:[^:])")


@dataclass
class Language:
    name: str
    exts: tuple[str, ...]
    grammar: tuple[str, str]
    defs: set[str]                                # nodi che definiscono qualcosa (funzioni, classi, tipi)
    fns: set[str]                                 # fra quelli, le funzioni
    grammar_of: dict[str, str] = field(default_factory=dict)
    family: str = ""
    counts: bool = True                           # un numero sbagliato di valori e' un errore: falso dove chiamare con meno o piu' valori e' normale
    call_nodes: dict[str, tuple[str, ...]] = field(default_factory=dict)       # nodo della chiamata -> campi che ne fanno il nome, nell'ordine
    import_nodes: tuple[str, ...] = ()
    return_nodes: tuple[str, ...] = ("return_statement",)
    raise_nodes: tuple[str, ...] = ("throw_statement",)
    yield_nodes: tuple[str, ...] = ("yield_expression", "yield_statement")
    loops: tuple[str, ...] = ("for_statement", "while_statement", "do_statement")
    late_imports: bool = False                    # un import in mezzo al file o in un ciclo e' normale
    fixed_ok: bool = False                        # una condizione scritta fissa e' un uso del linguaggio (`if (0)` del preprocessore, `loop`)
    open_house: bool = False                      # i file della stessa cartella si vedono senza import
    system: tuple[str, ...] = ()                  # nomi del sistema che si usano senza import
    own_words: frozenset[str] = frozenset()       # metodi dei tipi di base: non sono mai una funzione del progetto
    test_file: str = ""                           # regex sul percorso: un file di prove
    imports_as: str = ""                          # regex con {name}: come un test nomina il file che prova
    libraries: Callable[[Path, str], list[Path]] | None = None          # (progetto, nome importato) -> cartelle dove stanno i sorgenti di quella libreria
    runner: str = ""                              # adattatore dei test (testgen.langs)

    # ------------------------------------------------------------------ lettura
    def tree(self, text: str, ext: str = ""):
        from ..llm.units import _parser
        parser = _parser(ext or self.exts[0])
        return parser.parse(text.encode("utf-8")).root_node if parser is not None else None

    def broken(self, text: str, ext: str = "") -> bool | None:
        """True se il testo ha errori di sintassi; None se non si puo' dire."""
        root = self.tree(text, ext)
        return None if root is None else root.has_error

    def bare(self, text: str, ext: str = "") -> object | None:
        """Il codice senza commenti e impaginazione: due testi con lo stesso risultato fanno la stessa cosa."""
        root = self.tree(text, ext)
        if root is None or root.has_error:
            return None
        out, stack = [], [root]
        while stack:
            n = stack.pop()
            if "comment" in n.type:
                continue
            if n.child_count == 0 or "string" in n.type:
                out.append((n.type, n.text))
            else:
                stack.extend(reversed(n.children))
        return out

    def _title(self, node) -> str:
        n = node.child_by_field_name("name")
        at = node
        while n is None and (at := at.child_by_field_name("declarator")) is not None:             # C e C++: il nome sta in fondo ai dichiaratori
            if at.type in IDS or at.type in ("qualified_identifier", "destructor_name", "operator_name"):
                n = at
        return words(n.text.decode("utf-8", "replace")).replace("::", ".") if n is not None else ""

    def _parameters(self, node):
        at = node
        while at is not None:
            got = at.child_by_field_name("parameters") or next((c for c in at.named_children if c.type in ("function_value_parameters", "formal_parameters")), None)
            if got is not None:
                return got
            at = at.child_by_field_name("declarator") or at.child_by_field_name("value")
        return None

    def _bounds(self, params) -> tuple[int, int | None]:
        least, most, skip = 0, 0, False
        for c in params.named_children if params is not None else ():
            text = c.text.decode("utf-8", "replace")
            if "comment" in c.type or c.type in ("self_parameter", "block_parameter") or text in ("void", "this", "self"):
                continue
            if c.type == "parameter_modifiers":
                skip = "vararg" in text
                continue
            if c.type in ("splat_parameter", "hash_splat_parameter", "spread_parameter", "rest_pattern") or skip or "variadic" in c.type or text.startswith(("...", "params ")) or "..." in text.split("=")[0]:
                most = None
                break
            if c.type in ("array_type", "modifier") and "params" in params.text.decode("utf-8", "replace"):          # C#: `params T[] x` non ha un nodo suo
                most = None
                break
            if not (c.type in IDS or "param" in c.type or c.type.endswith("_pattern")):                              # il valore di partenza di chi lo precede (Kotlin)
                least -= 1
                continue
            many = max(1, len(c.children_by_field_name("name"))) if c.type == "parameter_declaration" else 1          # Go: `a, b int`
            most += many
            given = c.child_by_field_name("default_value") or c.child_by_field_name("value") or "optional" in c.type or c.type == "assignment_pattern" or "=" in text.split("(")[0]
            least += 0 if given else many
        return max(0, least), most

    def functions(self, text: str, ext: str = "") -> dict[str, Fn]:
        root, out = self.tree(text, ext), {}
        if root is None:
            return out

        def visit(node, parent: str) -> None:
            for c in node.named_children:
                name = self._title(c) if c.type in self.defs or c.type in self.fns else ""
                body = c.child_by_field_name("value") if c.type == "variable_declarator" else None
                if body is not None and body.type not in ("arrow_function", "function_expression"):
                    name = ""
                if not name:
                    visit(c, parent)
                    continue
                full = f"{parent}.{name}" if parent else name
                if c.type in self.fns and (c.type != "variable_declarator" or body is not None):
                    params = self._parameters(c)
                    fn = Fn(full, c.start_point[0] + 1, c.end_point[0] + 1, words(params.text.decode("utf-8", "replace")) if params is not None else "()")
                    fn.least, fn.most = self._bounds(params)
                    self._gives(c, fn)
                    if full in out:                            # due con lo stesso nome (un altro tipo di valori): si tengono divise, e non si contano
                        out[full].most, out[full].least, fn.most, fn.least = None, 0, None, 0
                        full = f"{full}{fn.parameters}"
                    out[full] = fn
                visit(c, full)
        visit(root, "")
        return out

    def _gives(self, node, fn: Fn) -> None:
        stack = list(node.children)
        while stack:
            n = stack.pop()
            if n.type in self.fns:                             # cio' che torna una funzione dentro la funzione e' suo
                continue
            kind = fn.returns if n.type in self.return_nodes else fn.raises if n.type in self.raise_nodes else fn.yields if n.type in self.yield_nodes else None
            if kind is not None and n.is_named:
                kind.append(words(re.sub(r"^(return|throw|yield|raise)\b|;$", "", words(n.text.decode("utf-8", "replace"))))[:200])
            stack.extend(n.children)

    def calls(self, text: str, ext: str = "") -> list[Call]:
        root, out = self.tree(text, ext), []
        for n in walk(root) if root is not None else ():
            fields = self.call_nodes.get(n.type)
            if fields is None:
                continue
            parts = [p for f in fields if (p := n.child_by_field_name(f)) is not None] or n.named_children[:1]
            chain = ".".join(words(p.text.decode("utf-8", "replace")) for p in parts)
            if not chain or len(chain) > 200 or "\n" in chain or not re.search(r"[\w$]$", chain):
                continue
            args = n.child_by_field_name("arguments") or next((c for c in n.named_children if "arguments" in c.type), None)
            given = [a for a in args.named_children if "comment" not in a.type] if args is not None else []
            out.append(Call(n.start_point[0] + 1, chain, len(given), any("spread" in a.type or "splat" in a.type or a.text.decode("utf-8", "replace").startswith(("...", "*")) or a.type == "pair" for a in given)
                            or any(":" in a.text.decode("utf-8", "replace")[:30].split("(")[0] and a.type == "argument" for a in given)))
        return sorted(out, key=lambda c: c.line)

    def imports(self, text: str, ext: str = "") -> dict[str, str]:
        """Nome usato nel file -> da dove viene, com'e' scritto."""
        root, out = self.tree(text, ext), {}
        for n in walk(root) if root is not None else ():
            if n.type in self.import_nodes:
                said = words(n.text.decode("utf-8", "replace"))
                quoted = re.findall(r"[\"'<]([^\"'>]+)[\"'>]", said)
                for w in {x.text.decode("utf-8", "replace") for x in walk(n) if x.type in IDS} | {re.split(r"[/.]", q)[-1] for q in quoted}:
                    out.setdefault(w, quoted[-1] if quoted else said[:200])
        for name, where in re.findall(r"(?:const|let|var)\s+(\w+|\{[^}]*\})\s*=\s*require\(\s*[\"']([^\"']+)[\"']", text) if self.family == "web" else ():
            out.update(dict.fromkeys(re.findall(r"\w+", name), where))
        return out

    def outside(self, repo: Path, text: str, ext: str = "") -> dict[str, int]:
        """Le funzioni di sistema o di libreria che il testo chiama, con la prima riga."""
        known, out = self.imports(text, ext), {}
        for c in self.calls(text, ext):
            root = c.owner or c.name
            if (root in known and not known[root].startswith(".") or root in self.system) and not re.search(r"[()\[\]{}]", c.chain):
                out.setdefault(c.chain, c.line)
        return out

    # ------------------------------------------------------------------ nomi
    def names(self, text: str, ext: str = "") -> tuple[set[str], set[str], set[str]] | None:
        """(dichiarati, dichiarati al livello del file, usati)."""
        root = self.tree(text, ext)
        if root is None:
            return None
        declared, top, used = set(), set(), set()
        stack = [(root, 0)]
        while stack:
            node, depth = stack.pop()
            named = None
            if re.search(r"declar|definition|(class|struct|enum|union)_specifier$|_item$|^(method|class|module)$", node.type):
                named = node.child_by_field_name("name") or node.child_by_field_name("declarator")
                while named is not None and named.type not in IDS:
                    named = named.child_by_field_name("declarator") or (named.child_by_field_name("name") if named.type == "qualified_identifier" else None)
            if named is not None:
                name = named.text.decode("utf-8", errors="replace")
                declared.add(name)
                if depth <= 3:
                    top.add(name)
            for c in node.children:
                if c.type in IDS and (named is None or c.start_byte != named.start_byte):
                    used.add(c.text.decode("utf-8", errors="replace"))
                stack.append((c, depth + 1))
        return declared, top, used

    def own_reads(self, text: str, ext: str = "") -> set[str]:
        """I nomi che il codice legge dal proprio oggetto (`this.nome`). Vuoto se nel file una classe ne estende un'altra: il nome puo' venire da li'."""
        return set() if HEIR.search(text) else {m[1] for m in OWN.finditer(text)}

    def takes(self, text: str, module: str, name: str, ext: str = "") -> bool:
        """Vero se `text` prende `name` dal file che si chiama `module`; senza `module`: se lo usa e non e' suo."""
        if module and not re.search(rf"\b{re.escape(module)}\b", text):
            return False
        there = self.names(text, ext)
        return bool(there and name in there[2] and name not in there[0])

    def touched(self, old: str, new: str, ext: str = "") -> list[str]:
        """I nomi che una modifica tocca: le funzioni delle righe cambiate e, per un valore del file, le funzioni che lo leggono."""
        import difflib
        names: dict[str, None] = {}
        ops = [o for o in difflib.SequenceMatcher(None, old.splitlines(), new.splitlines(), autojunk=False).get_opcodes() if o[0] != "equal"]
        for text, a, b in ((old, 1, 2), (new, 3, 4)):
            lines = {n for o in ops for n in range(o[a] + 1, o[b] + 1)}
            fns = list(self.functions(text, ext).values())
            inside = [f for f in fns if any(f.start <= n <= f.end for n in lines)]
            names.update(dict.fromkeys(f.name.split(".")[-1] for f in inside))
            loose, rows = {n for n in lines if not any(f.start <= n <= f.end for f in fns)}, text.splitlines()
            held = {w for n in loose if n <= len(rows) for w in re.findall(r"([A-Za-z_]\w{2,})\s*(?::[^=]*)?=(?![=>])", rows[n - 1])[:1]}
            names.update(dict.fromkeys(held))
            names.update(dict.fromkeys(f.name.split(".")[-1] for f in fns if any(re.search(rf"\b{re.escape(h)}\b", "\n".join(rows[f.start - 1:f.end])) for h in held)))
        return list(names)

    # ------------------------------------------------------------------ ordine
    def untidy(self, text: str, ext: str = "") -> list[tuple[str, int]]:
        root, out = self.tree(text, ext), []
        for n in walk(root) if root is not None else ():
            if re.match(r"(if$|if_|ternary|conditional_expression|unless|elsif)", n.type) and not self.fixed_ok:
                test = n.child_by_field_name("condition")
                if test is not None and re.fullmatch(r"\(*\s*(true|false|True|False|[01])\s*\)*", test.text.decode("utf-8", "replace")):
                    out.append(("una condizione scritta fissa, che sceglie sempre lo stesso ramo", n.start_point[0] + 1))
            elif n.type in self.loops and not self.late_imports:
                out += [("un import dentro un ciclo", x.start_point[0] + 1) for x in walk(n) if x.type in self.import_nodes]
        return out

    def left(self, old: str | None, new: str, ext: str = "") -> list[str]:
        """Cosa la modifica lascia in disordine e prima non c'era: «che cosa (riga N)»."""
        had = Counter(what for what, _ in self.untidy(old or "", ext))
        rows: dict[str, list[int]] = {}
        for what, line in self.untidy(new, ext):
            rows.setdefault(what, []).append(line)
        return [f"{what} ({'riga' if len(lines) == 1 else 'righe'} {', '.join(map(str, sorted(set(lines))))})" for what, lines in rows.items() if len(lines) > had[what]]

    # ------------------------------------------------------------------ chi chiama
    def misfits(self, name: str, was: Fn, now: Fn, text: str, several: bool, ext: str = "") -> list[tuple[int, str]]:
        """Le chiamate a `name` in `text` che con i parametri di prima andavano e con quelli di oggi no: (riga, perche')."""
        if not self.counts or was.parameters == now.parameters:
            return []
        short, method, out = name.split(".")[-1], "." in name, []
        for c in self.calls(text, ext):
            if c.name != short or c.unsure or several and method and c.owner not in ("self", "this", name.split(".")[0]):
                continue

            def wrong(f: Fn, n: int = c.given) -> str:
                return f"passa {n} valori, ne accetta {f.most}" if f.most is not None and n > f.most else f"passa {n} valori, ne servono {f.least}" if n < f.least else ""
            if (why := wrong(now)) and not wrong(was):
                out.append((c.line, why))
        return out

    # ------------------------------------------------------------------ prove e librerie
    def is_test(self, rel: str) -> bool:
        return bool(self.test_file and re.search(self.test_file, rel))

    def named_by_tests(self, rel: str) -> list[tuple[str, int]]:
        """(regex da cercare nei file di prova, quanto conta) per il file `rel`."""
        p = Path(rel)
        stem = p.parent.name if p.stem in ("index", "mod", "lib") else p.stem
        return [(self.imports_as.format(name=re.escape(stem)) if self.imports_as else rf"\b{re.escape(stem)}\b", 3)] if stem else []

    def library_code(self, repo: Path, cfg: dict, file: str, start: int, end: int, *, most: int = 3, lines: int = 70) -> str:
        """Il codice installato delle funzioni di libreria chiamate vicino a queste righe; vuoto se non c'e'."""
        if self.libraries is None:
            return ""
        try:
            text = (repo / file).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        ext, out = Path(file).suffix.lower(), []
        known = self.imports(text, ext)
        near = [c for c in self.calls(text, ext) if start - 12 <= c.line <= end + 12]
        for c in dict((c.chain, c) for c in sorted(near, key=lambda c: abs(c.line - (start + end) / 2))).values():
            where = known.get(c.owner or c.name)
            if len(out) >= most or not where or where.startswith("."):
                continue
            got = next((x for d in self.libraries(repo, where) if (x := _in_folder(self, str(d), c.name))), None)
            if got:
                path, a, b = got
                code = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
                last = min(b, a + lines - 1)
                out.append(f"{c.chain} ({Path(path).parent.name}/{Path(path).name})\n<related>\n" + "\n".join(code[a - 1:last]) + ("\n…" if last < b else "") + "\n</related>")
        return LIBRARY + "\n".join(out) if out else ""


LIBRARY = "Code of the library functions called there, as they are installed for this project. Read here what they return and how they count, do not go by memory:\n"


@functools.lru_cache(maxsize=512)
def _in_folder(lang_key, folder: str, name: str) -> tuple[str, int, int] | None:
    """(file, prima riga, ultima riga) della funzione `name` fra i sorgenti di una libreria: il file piu' vicino alla sua cima."""
    found = sorted((p for p in Path(folder).rglob("*") if p.suffix.lower() in lang_key.exts and not re.search(r"(^|[\\/])(tests?|__tests__|examples?|node_modules)[\\/]|\.min\.js$|\.d\.ts$|_test\.go$", str(p.relative_to(folder)))),
                   key=lambda p: (len(p.parts), str(p)))[:400]
    for p in found:
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if len(text) > 1_500_000 or name not in text:
            continue
        for f in lang_key.functions(text, p.suffix.lower()).values():
            if f.name.split(".")[-1] == name:
                return str(p), f.start, f.end
    return None


Language.__hash__ = object.__hash__                            # un adattatore e' uno solo per linguaggio: si riconosce per identita'
Language.__eq__ = object.__eq__
