import re
import subprocess
import sys
from pathlib import Path

import pytest

from aigit import config as cfgmod
from aigit import scope as scopemod
from aigit.deps import sources
from aigit.deps.checker import _merge_aliases
from aigit.pipeline import run_review
from aigit.report import imports, mermaid
from aigit.store import Store

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "mermaid-check"))


def _render_check(md: str):
    """Rende i blocchi con mermaid vero se Chrome/Edge e mermaid ci sono; altrimenti salta."""
    import check
    blocks = check.blocks_of(md)
    if not check.MERMAID.exists() or not any(Path(b).exists() for b in check.BROWSERS):
        pytest.skip("mermaid locale o browser non disponibili")
    bad = [r for r in check.check(blocks) if not r["ok"]]
    assert not bad, bad


def _sh(cwd, *a):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    w = tmp_path
    (w / "app" / "api").mkdir(parents=True)
    (w / "app" / "services").mkdir()
    for p in ("app", "app/api", "app/services"):
        (w / p / "__init__.py").write_text("")
    (w / "app/services/base.py").write_text(
        "from abc import ABC, abstractmethod\n\n\nclass Notifier(ABC):\n    @abstractmethod\n"
        "    def send(self, to): ...\n\n\nclass Mail(Notifier):\n    def send(self, to):\n"
        "        import subprocess\n        subprocess.call('mail ' + to, shell=True)\n")
    (w / "app/api/routes.py").write_text("from app.services import base\n\n\ndef go(u):\n    return base.Mail().send(u)\n")
    (w / "requirements.txt").write_text("requests==2.19.0\n")
    _sh(w, "init", "-q", "-b", "main")
    _sh(w, "config", "user.email", "t@t")
    _sh(w, "config", "user.name", "t")
    _sh(w, "add", "-A")
    _sh(w, "commit", "-qm", "one")
    (w / "app/api/routes.py").write_text("from app.services import base\n\n\ndef go(u):\n    return base.Mail().send(u), 1\n")
    _sh(w, "commit", "-qam", "two")

    def fake(deps):
        v = {"id": "GHSA-x", "aliases": ["CVE-1"], "summary": "creds", "modified": "1",
             "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N"}],
             "affected": []}
        p = dict(v, id="PYSEC-1")
        return {d: ([v, p] if d[1] == "requests" else []) for d in deps}
    monkeypatch.setattr(sources, "osv_query", fake)
    monkeypatch.setattr(sources, "epss_scores", lambda c: {})
    monkeypatch.setattr(sources, "kev_set", lambda *a, **k: set())
    return w


def test_review_writes_document_with_all_sections(repo):
    cfg = cfgmod.load(repo)
    store = Store(repo)
    out = run_review(store, scopemod.build(repo, "range", "HEAD~1..HEAD"), cfg)
    assert out.report_path and out.report_path.exists() and (repo / ".aigit/reports/latest.md").exists()
    md = out.report_path.read_text(encoding="utf-8")
    for h in ("## In sintesi", "## Cosa è stato fatto", "## Cosa è stato trovato", "## Cosa è stato cambiato",
              "## Cosa NON è stato cambiato", "## Diagrammi", "## Come ricontrollare"):
        assert h in md, h
    assert "non ha modificato nessun file" in md and "Correzioni applicate da aigit:** nessuna" in md
    assert "app/api/routes.py" in md and "+1" in md                      # il diff e' nel documento
    assert "classDiagram" in md and "Notifier <|-- Mail" in md           # classi del file vicino
    assert md.count("GHSA-x") + md.count("PYSEC-1") >= 1
    assert "1 advisory" in md                                            # GHSA e PYSEC fusi per alias
    assert md.count("```mermaid") >= 4
    _render_check(md)
    store.close()


def test_marked_findings_explain_why_they_stay(repo):
    cfg = cfgmod.load(repo)
    store = Store(repo)
    out = run_review(store, scopemod.build(repo, "all"), cfg, with_deps=False)
    bl = out.blocking[0]
    store.mark(bl.fingerprint, "false_positive", "ci pensa il WAF")
    out2 = run_review(store, scopemod.build(repo, "all"), cfg, with_deps=False)
    md = out2.report_path.read_text(encoding="utf-8")
    assert "segnato come falso positivo: ci pensa il WAF" in md
    assert not any(f.fingerprint == bl.fingerprint for f in out2.blocking)
    store.close()


def test_report_failure_never_changes_gate(repo, monkeypatch):
    from aigit import report
    monkeypatch.setattr(report, "generate", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    cfg = cfgmod.load(repo)
    store = Store(repo)
    out = run_review(store, scopemod.build(repo, "all"), cfg, with_deps=False)
    assert out.report_path is None and "boom" in out.report_error and out.blocked
    store.close()


def test_hostile_names_are_escaped_and_render():
    hostile = 'we"ird [end] {x} <b>|.py'
    graph = {hostile: {"end.py"}, "end.py": set()}
    rev = imports.importers(graph)
    rows = [{"file": hostile, "status": "open", "severity": 3}]
    code, _ = mermaid.dependency_graph({hostile}, graph, rev, rows)
    assert '["we' in code and "<b>" not in code and 'we"ird' not in code
    nb = mermaid.finding_neighborhood(hostile, graph, rev, 'ru"le', 3)
    _render_check("```mermaid\n" + code + "\n```\n```mermaid\n" + nb + "\n```")


def test_large_scope_collapses_by_folder():
    graph = {f"pkg{i % 5}/m{i}.py": {f"pkg{(i + 1) % 5}/m{(i + 1)}.py"} for i in range(60)}
    for i in range(60):
        graph.setdefault(f"pkg{i % 5}/m{i}.py", set())
    graph = {k: {d for d in v if d in graph} for k, v in graph.items()}
    rev = imports.importers(graph)
    code, note = mermaid.dependency_graph(set(graph), graph, rev, [], max_nodes=30)
    assert "raggruppata per cartella" in note and code.count("subgraph") == 0
    _render_check("```mermaid\n" + code + "\n```")


def test_pattern_diagram_contract_renders():
    p = {"prima": {"classes": [{"name": "OrderService", "methods": ["place"]}]},
         "dopo": {"classes": [{"name": "PaymentStrategy", "stereotype": "interface", "methods": ["pay"]},
                              {"name": "Card", "methods": ["pay"]}],
                  "relations": [["PaymentStrategy", "<|--", "Card"]]}}
    a, b = mermaid.pattern_diagram(p, "prima"), mermaid.pattern_diagram(p, "dopo")
    assert "PaymentStrategy <|-- Card" in b
    _render_check(f"```mermaid\n{a}\n```\n```mermaid\n{b}\n```")


def test_alias_merge_keeps_one_entry_with_max_severity():
    a = {"id": "GHSA-a", "aliases": ["GHSA-a", "CVE-9"], "severity": 2, "fixed": ["2.0"], "summary": "x"}
    b = {"id": "PYSEC-9", "aliases": ["PYSEC-9", "CVE-9"], "severity": 3, "fixed": ["2.1"], "summary": "x"}
    c = {"id": "GHSA-z", "aliases": ["GHSA-z"], "severity": 1, "fixed": [], "summary": "y"}
    out = _merge_aliases([b, a, c])
    assert len(out) == 2
    m = next(e for e in out if e["id"] == "GHSA-a")
    assert m["severity"] == 3 and m["fixed"] == ["2.0", "2.1"] and m["also"] == ["PYSEC-9"]


def test_python_imports_do_not_draw_package_init_for_submodule(tmp_path):
    for p in ("pkg/__init__.py", "pkg/a.py", "pkg/b.py"):
        (tmp_path / p).parent.mkdir(exist_ok=True)
        (tmp_path / p).write_text("")
    (tmp_path / "pkg/a.py").write_text("from pkg import b\nfrom . import b as c\nfrom .b import x\n")
    g = imports.build_graph(tmp_path, ["pkg/__init__.py", "pkg/a.py", "pkg/b.py"], [])
    assert g["pkg/a.py"] == {"pkg/b.py"}


def test_pie_colors_follow_severity_in_slice_order():
    rows = [{"status": "open", "severity": 3}] * 2 + [{"status": "open", "severity": 2}] * 5 + \
           [{"status": "open", "severity": 1}]
    code = mermaid.severity_pie(rows)
    # fette per valore decrescente: media(5), alta(2), bassa(1) -> pie1 ambra, pie2 rosso, pie3 blu
    assert '"pie1": "#b45309"' in code and '"pie2": "#dc2626"' in code and '"pie3": "#0369a1"' in code
    _render_check("```mermaid\n" + code + "\n```")


def test_meta_table_has_no_empty_header(repo):
    cfg = cfgmod.load(repo)
    store = Store(repo)
    md = run_review(store, scopemod.build(repo, "all"), cfg, with_deps=False).report_path.read_text(encoding="utf-8")
    assert "|  |  |" not in md and "| Dato | Valore |" in md
    store.close()


def test_exports_all_formats(repo):
    from aigit.report import export as exp
    cfg = cfgmod.load(repo)
    store = Store(repo)
    out = run_review(store, scopemod.build(repo, "range", "HEAD~1..HEAD"), cfg, with_deps=False)
    rid = out.review_id
    d = repo / "out"
    md = exp.export(store, rid, cfg, "md", d)[0]
    assert "```mermaid" in md.read_text(encoding="utf-8")                       # base: Mermaid nel Markdown
    assert [p.suffix for p in exp.export(store, rid, cfg, "sarif", d)] == [".sarif"]
    assert [p.suffix for p in exp.export(store, rid, cfg, "json", d)] == [".json"]
    if not exp.find_browser():
        pytest.skip("browser non disponibile per disegnare i diagrammi")
    img = exp.export(store, rid, cfg, "md-img", d)[0]
    txt = img.read_text(encoding="utf-8")
    assert "```mermaid" not in txt and "![Diagramma 1](" in txt and "Sorgente Mermaid" in txt
    svg = next((d / f"{img.name.removesuffix('.img.md')}_assets").glob("diagram-1.svg")).read_text(encoding="utf-8")
    assert svg.startswith("<svg") and "foreignObject" not in svg               # SVG portabile, testo nativo
    html = exp.export(store, rid, cfg, "html", d)[0].read_text(encoding="utf-8")
    assert "<svg" in html and 'role="img"' in html and "<script src" not in html and "http://" not in html.split("<body>")[0]
    assert (d / f"review-{rid}.md").exists()                                    # md-img non ha sovrascritto md
    pdf = exp.export(store, rid, cfg, "pdf", d)[0]
    assert pdf.read_bytes()[:4] == b"%PDF" and (d / f"review-{rid}.html").exists()  # pdf non cancella l'html
    z = exp.export(store, rid, cfg, "bundle", d)[-1]
    import zipfile
    names = zipfile.ZipFile(z).namelist()
    assert any(n.endswith(".pdf") for n in names) and any("_assets/diagram-" in n for n in names)
    store.close()


def test_export_rejects_unknown_format(repo):
    from aigit.report import export as exp
    store = Store(repo)
    out = run_review(store, scopemod.build(repo, "all"), cfgmod.load(repo), with_deps=False)
    with pytest.raises(exp.ExportError):
        exp.export(store, out.review_id, cfgmod.load(repo), "docx")
    store.close()
