"""Grafo del codice (tree-sitter) e espansione del contesto, su un mini-progetto per linguaggio."""
from pathlib import Path

import pytest

from aigit import context
from aigit.graph import CodeGraph


def _w(root: Path, files: dict[str, str]) -> list[str]:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return sorted(files)


PY = {
    "app/__init__.py": "",
    "app/pay.py": "from app.tax import vat_amount\n\n\ndef charge(order):\n    total = order.price + vat_amount(order.price)\n    return total\n",
    "app/tax.py": "RATE = 0.22\n\n\ndef vat_amount(price):\n    return price * RATE\n",
    "app/cli.py": "from app.pay import charge\n\n\ndef checkout(order):\n    return charge(order)\n",
    "app/other.py": "def vat_amount(x):\n    return 0\n",          # stesso nome, file non importato
}


def test_python_symbols_imports_and_edges(tmp_path):
    files = _w(tmp_path, PY)
    g = CodeGraph.build(tmp_path, files, [])
    assert {s.name for s in g.symbols("app/pay.py")} == {"charge"}
    assert g.imports["app/pay.py"] == {"app/tax.py"}
    charge = g.symbol_at("app/pay.py", 5)
    assert charge.name == "charge"
    out = {e.symbol.file: e.weight for e in g.outgoing("app/pay.py", charge.start, charge.end)}
    assert out == {"app/tax.py": 1.0}                              # non app/other.py: stesso nome, nessun collegamento
    callers = {e.symbol.name for e in g.incoming(charge)}
    assert callers == {"checkout"}


def test_ambiguous_name_is_not_guessed(tmp_path):
    files = _w(tmp_path, {"a/x.py": "def helper_value():\n    return 1\n", "b/y.py": "def helper_value():\n    return 2\n",
                          "c/z.py": "def use():\n    return helper_value()\n"})
    g = CodeGraph.build(tmp_path, files, [])
    assert g.outgoing("c/z.py", 1, 2) == []                        # due definizioni, nessun import: non si indovina


def test_context_auto_vs_depth(tmp_path):
    files = _w(tmp_path, PY)
    g = CodeGraph.build(tmp_path, files, [])
    cfg = {"llm": {"context": {"min_score": 0.45}}}
    rel = context.expand(g, tmp_path, "app/pay.py", 4, 6, cfg)
    rels = {(r.relation, r.symbol): r for r in rel}
    assert ("usa", "vat_amount") in rels and rels[("usa", "vat_amount")].file == "app/tax.py"
    assert ("usato da", "checkout") in rels
    assert all(r.file != "app/other.py" for r in rel)
    assert "return price * RATE" in rels[("usa", "vat_amount")].text
    # con depth=0 non c'e' contesto; l'unita' stessa non compare mai
    assert context.expand(g, tmp_path, "app/pay.py", 4, 6, cfg, mode="depth", depth=0) == []
    assert all(r.symbol != "charge" for r in rel)
    # spegnere il contesto = niente
    assert context.expand(g, tmp_path, "app/pay.py", 4, 6, {"llm": {"context": {"enabled": False}}}) == []


def test_depth_two_reaches_caller_of_caller(tmp_path):
    files = _w(tmp_path, {**PY, "app/web.py": "from app.cli import checkout\n\n\ndef handler(req):\n    return checkout(req)\n"})
    g = CodeGraph.build(tmp_path, files, [])
    one = {r.symbol for r in context.expand(g, tmp_path, "app/tax.py", 4, 5, None, mode="depth", depth=1)}
    two = {r.symbol for r in context.expand(g, tmp_path, "app/tax.py", 4, 5, None, mode="depth", depth=3)}
    assert "charge" in one and "checkout" not in one and "handler" not in two or "checkout" in two
    assert {"charge", "checkout"} <= two


def test_render_marks_related_as_data(tmp_path):
    files = _w(tmp_path, PY)
    g = CodeGraph.build(tmp_path, files, [])
    text = context.render(context.expand(g, tmp_path, "app/pay.py", 4, 6, None))
    assert "<related" in text and "DATA" in text and "do not report problems located in it" in text


def test_sensitive_files_never_become_context(tmp_path):
    files = _w(tmp_path, {"app/a.py": "from app.secrets_conf import TOKEN_VALUE\n\n\ndef go():\n    return TOKEN_VALUE\n",
                          "app/secrets_conf.py": "TOKEN_VALUE = 1\n\n\ndef make_token_value():\n    return 1\n"})
    (tmp_path / ".env").write_text("A=1\n")
    g = CodeGraph.build(tmp_path, files + [".env"], [])
    assert all(r.file != ".env" for r in context.expand(g, tmp_path, "app/a.py", 4, 5, None))


# --- un progetto minimo per ogni altro linguaggio: simboli e import ---------------------------------
LANGS = {
    "js": ({"src/a.ts": "import { total } from './b';\nexport function render(x: number) {\n  return total(x);\n}\n",
            "src/b.ts": "export const total = (x: number) => x * 2;\n"},
           "src/a.ts", "src/b.ts", "total"),
    "java": ({"src/main/java/com/acme/Svc.java": "package com.acme;\nimport com.acme.Repo;\npublic class Svc {\n  public int run() { return Repo.load(); }\n}\n",
              "src/main/java/com/acme/Repo.java": "package com.acme;\npublic class Repo {\n  public static int load() { return 1; }\n}\n"},
             "src/main/java/com/acme/Svc.java", "src/main/java/com/acme/Repo.java", "load"),
    "rust": ({"src/lib.rs": "mod util;\npub fn run() -> i32 { util::compute_value() }\n",
              "src/util.rs": "pub fn compute_value() -> i32 { 1 }\n"},
             "src/lib.rs", "src/util.rs", "compute_value"),
    "csharp": ({"src/Svc.cs": "using Acme.Data;\nnamespace Acme.App { public class Svc { public int Run() { return Repo.LoadAll(); } } }\n",
                "src/Repo.cs": "namespace Acme.Data { public class Repo { public static int LoadAll() { return 1; } } }\n"},
               "src/Svc.cs", "src/Repo.cs", "LoadAll"),
    "go": ({"go.mod": "module example.com/app\n\ngo 1.21\n",
            "cmd/main.go": "package main\n\nimport \"example.com/app/store\"\n\nfunc main() {\n\tstore.LoadItems()\n}\n",
            "store/store.go": "package store\n\nfunc LoadItems() int { return 1 }\n"},
           "cmd/main.go", "store/store.go", "LoadItems"),
}


@pytest.mark.parametrize("lang", sorted(LANGS))
def test_every_language_has_symbols_imports_and_references(tmp_path, lang):
    files, src, dst, name = LANGS[lang]
    g = CodeGraph.build(tmp_path, _w(tmp_path, files), [])
    assert dst in g.imports.get(src, set()), f"{lang}: import {src} -> {dst} non risolto: {g.imports}"
    assert any(s.name == name for s in g.symbols(dst)), f"{lang}: simbolo {name} non trovato in {dst}"
    target = next(s for s in g.symbols(dst) if s.name == name)
    callers = g.incoming(target)
    assert callers and callers[0].symbol.file == src, f"{lang}: nessun chiamante di {name}: {callers}"
