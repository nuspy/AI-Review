"""Il disordine che una correzione lascia nel codice Python: funziona, passa i test, e chi legge dopo non capisce perche' e' li'. Si guarda solo cio' che prima non c'era."""
from __future__ import annotations

import ast
from collections import Counter

DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
LOOPS = (ast.For, ast.AsyncFor, ast.While)


def _found(text: str) -> list[tuple[str, int]]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return []
    out = []
    for n in ast.walk(tree):
        if isinstance(n, (ast.If, ast.IfExp)) and isinstance(n.test, ast.Constant):
            out.append(("una condizione scritta fissa, che sceglie sempre lo stesso ramo", n.lineno))
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "globals":
            out.append(("un valore del modulo tenuto con globals() invece che con il suo nome", n.lineno))
        elif isinstance(n, LOOPS):
            out += [("un import dentro un ciclo", x.lineno) for b in n.body for x in ast.walk(b) if isinstance(x, (ast.Import, ast.ImportFrom))]
    first = next((n.lineno for n in tree.body if isinstance(n, DEFS)), None)
    plain = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    if plain:
        top = plain[0].lineno
        for a in tree.body:                                    # il primo blocco di import finisce dove comincia altro codice
            if a.lineno >= top and not isinstance(a, (ast.Import, ast.ImportFrom, ast.Try, ast.If)):
                first = min(first or a.lineno, a.lineno)
                break
    out += [("un import in mezzo al file invece che in cima", n.lineno) for n in plain if first and n.lineno > first]
    return out


def left(old: str | None, new: str) -> list[str]:
    """Cosa la modifica lascia in disordine: «che cosa (riga N)»."""
    had = Counter(what for what, _ in _found(old or ""))
    rows: dict[str, list[int]] = {}
    for what, line in _found(new):
        rows.setdefault(what, []).append(line)
    return [f"{what} ({'riga' if len(lines) == 1 else 'righe'} {', '.join(map(str, sorted(set(lines))))})" for what, lines in rows.items() if len(lines) > had[what]]
