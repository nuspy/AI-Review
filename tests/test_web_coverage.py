"""Il JavaScript eseguito dai test si misura, nel browser e in node, e cio' che nessun test apre si vede."""
import json
import os
import shutil
import subprocess

import pytest

from aigit import coverage_gaps, web_coverage
from aigit.analyzers.coverage_tool import add_pages

PAGE = "// la pagina è servita così 🙂\nfunction used(a) {\n  return a + 1;\n}\n\nfunction never(a) {\n  // mai\n  return a - 1;\n}\nmodule.exports = { used, never };\n"


def test_what_runs_in_node_and_what_no_test_opens(tmp_path):
    if not shutil.which("node"):
        pytest.skip("node non c'e'")
    for rel, text in {"web/page.js": PAGE, "web/alone.js": "function x() {\n  return 1;\n}\n", "tests/a.test.js": "require('../web/page.js').used(1);\n"}.items():
        (tmp_path / rel).parent.mkdir(exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8", newline="\n")
    subprocess.run("git init -q . && git add .", shell=True, cwd=tmp_path, check=True)
    out = tmp_path / "out"
    subprocess.run(["node", "tests/a.test.js"], cwd=tmp_path, env={**os.environ, **web_coverage.environment(out, {})}, check=True)
    data = {"files": {"a.py": {"executed_lines": [1], "missing_lines": []}}}
    add_pages(data, out, tmp_path, [])
    assert data["files"]["web/page.js"] == {"executed_lines": [2, 3, 10], "missing_lines": [6, 8]}
    assert data["files"]["web/alone.js"] == {"executed_lines": [], "missing_lines": [1, 2]} and "tests/a.test.js" not in data["files"]
    coverage_gaps.save(tmp_path, data)
    assert [f["symbol"] for f in coverage_gaps.overview(tmp_path)["functions"]] == ["x", "never"]


def test_two_visits_of_a_page_are_joined_and_the_right_file_is_taken(tmp_path):
    text = "function a() {\n  one();\n}\nfunction b() {\n  two();\n}\n"
    for rel in ("one/p.js", "two/p.js"):
        (tmp_path / rel).parent.mkdir()
        (tmp_path / rel).write_text(text, encoding="utf-8", newline="\n")
    a, b = text.index("function b"), len(text)

    def visit(n, first, second):
        rows = [(0, b, 1), (0, a - 1, first), (a, b - 1, second)]
        (tmp_path / f"{n}.json").write_text(json.dumps({"result": [{"url": "http://127.0.0.1:1/two/p.js?v=3", "functions": [{"ranges": [{"startOffset": s, "endOffset": e, "count": c}]} for s, e, c in rows]}]}))
    visit(1, 1, 0)
    got = web_coverage.read(tmp_path, tmp_path, ["one/p.js", "two/p.js"])
    assert got["two/p.js"] == {"executed_lines": [1, 2], "missing_lines": [4, 5]} and not got["one/p.js"]["executed_lines"]
    visit(2, 0, 1)
    assert web_coverage.read(tmp_path, tmp_path, ["two/p.js"])["two/p.js"]["missing_lines"] == []
