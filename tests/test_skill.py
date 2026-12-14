"""La skill per agenti: SKILL.md coerente con la CLI vera, `aigit skill install`, e i comandi JSON usati da un agente."""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from aigit import cli

SKILL = Path(cli.__file__).parent / "skill" / "SKILL.md"
SRC = str(Path(cli.__file__).resolve().parents[1])


def run(repo: Path, *args: str, check_json: bool = True):
    r = subprocess.run([sys.executable, "-m", "aigit.cli", "--repo", str(repo), *args], capture_output=True, text=True,
                       encoding="utf-8", env={**__import__("os").environ, "PYTHONPATH": SRC}, timeout=300)
    return r.returncode, (json.loads(r.stdout) if check_json else r.stdout), r.stderr


def test_skill_file_has_frontmatter_and_is_packaged():
    text = SKILL.read_text(encoding="utf-8")
    m = re.match(r"---\nname: aigit-review\ndescription: (.+)\n---\n", text)
    assert m and len(m.group(1)) > 80
    assert 'skill/SKILL.md' in (Path(cli.__file__).resolve().parents[2] / "pyproject.toml").read_text(encoding="utf-8")


def _expand(argv: list[str]) -> list[list[str]]:
    """Le alternative `a|b|c` (fuori dalle opzioni) diventano una riga per alternativa."""
    combos = [[]]
    for a in argv:
        opts = a.split("|") if "|" in a and not a.startswith("-") else [a]
        combos = [c + [o] for c in combos for o in opts]
    return combos


def test_every_command_in_the_skill_table_parses():
    """Ogni `aigit ...` della tabella dei comandi deve essere accettato dal parser vero (nessun comando inventato)."""
    table = SKILL.read_text(encoding="utf-8").split("## Commands")[1].split("## Reading a finding")[0]
    parser = cli.build_parser()
    seen = 0
    for cmd in re.findall(r"`(aigit [^`]+)`", table):
        cmd = cmd.replace("\\|", "|")                                           # in una tabella Markdown la barra e' scritta \|
        cmd = re.sub(r"\[[^\]]*\]", "", cmd)                                # le parti facoltative [..] si omettono
        cmd = cmd.replace("<fingerprint>", "ab12").replace("<id>", "1").replace("<sha>", "abc")
        for argv in _expand(cmd.split()[1:]):
            parser.parse_args(argv)
            seen += 1
    assert seen >= 18


@pytest.fixture
def project(tmp_path):
    work = tmp_path / "w"
    work.mkdir()
    for a in (["init", "-q", "-b", "main"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        subprocess.run(["git", *a], cwd=work, check=True, capture_output=True)
    (work / "app.py").write_text("import subprocess\n\n\ndef run(cmd):\n    return subprocess.call(cmd, shell=True)\n")
    subprocess.run(["git", "add", "-A"], cwd=work, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-qm", "one"], cwd=work, check=True, capture_output=True)
    return work


def test_agent_flow_review_gate_findings_mark_in_json(project):
    code, out, _ = run(project, "review", "--scope", "all", "--json", "--no-deps", "--llm", "off")
    assert code == 1 and out["blocked"] is True
    blocking = [f for f in out["findings"] if f["blocking"]]
    assert blocking and {"fingerprint", "file", "line_start", "severity", "message", "status"} <= set(blocking[0])

    code, gate, _ = run(project, "gate", "--json")
    assert code == 1 and gate["blocked"] and gate["review_id"] == out["review_id"]
    fp = gate["blocking"][0]["fingerprint"]
    assert {"file", "line", "severity", "rule", "message"} <= set(gate["blocking"][0])

    code, rows, _ = run(project, "findings", "--status", "open", "--json")
    assert code == 0 and any(r["fingerprint"] == fp for r in rows)

    code, m, _ = run(project, "mark", fp[:8], "false-positive", "--note", "input fidato", "--json")
    assert code == 0 and m == {"fingerprint": fp, "status": "false_positive", "note": "input fidato"}

    code, gate2, _ = run(project, "gate", "--json")
    assert fp not in [b["fingerprint"] for b in gate2["blocking"]]

    code, u, _ = run(project, "unmark", fp[:8], "--json")
    assert code == 0 and u == {"fingerprint": fp, "status": "open"}


def test_fix_commands_answer_in_json_even_on_errors(project):
    run(project, "review", "--scope", "all", "--json", "--no-deps", "--llm", "off")
    code, out, _ = run(project, "fix", "list", "--json")
    assert code == 0 and out == []
    code, out, _ = run(project, "fix", "show", "99", "--json")
    assert code == 1 and out == {"ok": False, "error": "correzione #99 inesistente"}
    code, out, _ = run(project, "fix", "apply", "99", "--json")
    assert code == 1 and out["ok"] is False and "non applicata" in out["error"]
    code, out, _ = run(project, "fix", "propose", "zzzz", "--json")
    assert code == 1 and out["ok"] is False and "zzzz" in out["error"]


def test_skill_install_copies_refuses_to_overwrite_and_force_overwrites(tmp_path, capsys):
    dest = tmp_path / "skills" / "aigit-review"
    assert cli.main(["skill", "install", "--dir", str(dest)]) == 0
    assert (dest / "SKILL.md").read_bytes() == SKILL.read_bytes()
    assert cli.main(["skill", "install", "--dir", str(dest)]) == 0          # identico: nessun problema
    (dest / "SKILL.md").write_text("modificato a mano", encoding="utf-8")
    assert cli.main(["skill", "install", "--dir", str(dest)]) == 1          # diverso: non lo tocca
    assert (dest / "SKILL.md").read_text(encoding="utf-8") == "modificato a mano"
    assert cli.main(["skill", "install", "--dir", str(dest), "--force"]) == 0
    assert (dest / "SKILL.md").read_bytes() == SKILL.read_bytes()
    capsys.readouterr()
    assert cli.main(["skill", "path"]) == 0 and str(SKILL) in capsys.readouterr().out
