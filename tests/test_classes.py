"""Classi e relazioni per Java, TypeScript/JavaScript, C#, Rust e Go (tree-sitter), disegnate nel diagramma delle classi del documento."""
import pytest

from aigit.report import imports, mermaid

SAMPLES = {
    "A.java": ("abstract class B {}\nabstract class A extends B implements C, D<E> { void run(){} abstract int f(); }\ninterface I extends J, K { void m(); }\n"
               "enum Color { RED }\nrecord P(int x) implements Q {}\n",
               {"A": (["B", "C", "D"], ["run", "f"], True), "I": (["J", "K"], ["m"], True), "Color": ([], [], False), "P": (["Q"], [], False)}),
    "a.ts": ("class B {}\nabstract class A extends B<T> implements C, D { run(): void {} }\ninterface I extends J, K { m(): void }\n",
             {"A": (["B", "C", "D"], ["run"], True), "I": (["J", "K"], ["m"], True)}),
    "a.js": ("class B {}\nclass A extends B { run() {} static s() {} }\n", {"A": (["B"], ["run", "s"], False)}),
    "a.cs": ("class B {}\npublic abstract class A : B, IC { public void Run() {} }\ninterface I : J { void M(); }\nstruct S : IC {}\n",
             {"A": (["B", "IC"], ["Run"], True), "I": (["J"], ["M"], True), "S": (["IC"], [], False)}),
    "a.rs": ("trait T { fn f(&self); }\nstruct S { x: i32 }\nimpl T for S { fn f(&self) {} }\nimpl S { fn g(&self) {} }\nenum E { A }\n",
             {"T": ([], ["f"], True), "S": (["T"], ["f", "g"], False), "E": ([], [], False)}),
    "a.go": ("package main\ntype Base struct{}\ntype S struct { Base; x int }\ntype I interface { M() }\nfunc (s *S) Run() {}\n",
             {"S": (["Base"], ["Run"], False), "I": ([], ["M"], True)}),
}


@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_classes_bases_and_methods_per_language(tmp_path, name):
    src, expected = SAMPLES[name]
    (tmp_path / name).write_text(src, encoding="utf-8")
    got = {c["name"]: (c["bases"], c["methods"], c["abstract"]) for c in imports.ts_classes(tmp_path, name)}
    for cls, exp in expected.items():
        assert got[cls] == exp, (name, cls, got.get(cls))


def test_inheritance_arrows_appear_for_known_classes_only_and_python_is_left_to_ast(tmp_path):
    (tmp_path / "a.ts").write_text(SAMPLES["a.ts"][0], encoding="utf-8")
    d = mermaid.class_diagram(imports.ts_classes(tmp_path, "a.ts"))
    assert d.startswith("classDiagram") and "B <|-- A" in d and "C <|--" not in d           # C, D, J, K non sono nel progetto: nessuna freccia a vuoto
    (tmp_path / "x.py").write_text("class A: pass\n")
    assert imports.ts_classes(tmp_path, "x.py") == [] and imports.ts_classes(tmp_path, "notes.txt") == []
    (tmp_path / "bad.java").write_text("class { {{ ", encoding="utf-8")
    assert isinstance(imports.ts_classes(tmp_path, "bad.java"), list)                        # sorgente rotto: non solleva


def test_a_diagram_the_model_wrote_badly_is_drawn_without_the_bad_parts():
    from aigit.report.mermaid import pattern_diagram
    spec = {"classes": [{"name": "A", "methods": None}, {"name": "B", "methods": ["run", 3]}, "C", {"methods": []}],
            "relations": [["A", "<|--", "B", "extends"], ["A", "B"], "A --> B", ["A", "-->", "B"]]}
    drawn = pattern_diagram({"after": spec}, "after")
    assert drawn.count("class ") == 2 and "A <|-- B" in drawn and "A --> B" in drawn
    assert pattern_diagram({"after": "none"}, "after") == ""
