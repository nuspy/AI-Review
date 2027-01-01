"""I commit delle correzioni: su un ramo a parte, uno per ogni cambiamento coerente, con dentro solo i suoi file. Ognuno si ritrova e si annulla da solo.
Si fanno quando la persona lo chiede: `--commit`, la spunta nella pagina, o `fixes.commit`."""
from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path

from .gitutil import current_branch, git

SUBJECT = 100


def wanted(cfg: dict, asked: bool | None) -> bool:
    return bool(cfg.get("fixes", {}).get("commit", False)) if asked is None else asked


def _ok(repo: Path, *args: str) -> bool:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True).returncode == 0


def check_clean(repo: Path, files: list[str]) -> None:
    """ValueError se uno di questi file ha gia' modifiche non committate: finirebbero nel commit della correzione."""
    dirty = sorted(line[3:] for line in git(repo, "-c", "core.quotepath=false", "status", "--porcelain", "--", *files).splitlines()) if files else []
    if dirty:
        raise ValueError(f"questi file hanno modifiche non ancora committate, che finirebbero nel commit: {', '.join(dirty[:8])}. Committale tu prima, oppure applica senza commit (`--no-commit`, o togli la spunta nella pagina)")


def recent(repo: Path, n: int = 8) -> list[str]:
    """I titoli degli ultimi commit: lo stile in cui scrivere il prossimo."""
    return [x[:160] for x in git(repo, "log", f"-{n}", "--no-merges", "--format=%s", check=False).splitlines() if x]


def go_to_branch(repo: Path, cfg: dict) -> str:
    """Il ramo su cui committare: `fixes.commit_branch`, creato dal punto in cui si e'. Su un ramo di aigit si resta; vuoto = il ramo in cui si e'."""
    if not _ok(repo, "var", "GIT_COMMITTER_IDENT"):
        raise ValueError("git non sa chi fa il commit: imposta user.name e user.email, oppure applica senza commit (--no-commit)")
    here, model = current_branch(repo), str(cfg.get("fixes", {}).get("commit_branch") or "").strip()
    if not model:
        return here
    head, _, tail = model.partition("{date}")
    if re.fullmatch(re.escape(head) + (r"\d{4}-\d\d-\d\d" if "{date}" in model else "") + re.escape(tail) + r"(-\d+)?", here):
        return here
    first = model.replace("{date}", time.strftime("%Y-%m-%d"))
    if not _ok(repo, "check-ref-format", "--branch", first):
        raise ValueError(f"«{first}» non e' un nome di ramo valido")
    name, n = first, 1
    while _ok(repo, "show-ref", "--verify", "--quiet", f"refs/heads/{name}"):
        if _ok(repo, "merge-base", "--is-ancestor", "HEAD", name):          # quello di prima, e qui non e' cambiato niente: si continua li'
            break
        n += 1
        name = f"{first}-{n}"
    exists = _ok(repo, "show-ref", "--verify", "--quiet", f"refs/heads/{name}")
    try:
        git(repo, "switch", *([] if exists else ["-c"]), name)
    except RuntimeError as e:
        raise ValueError(f"non riesco a passare al ramo «{name}»: {str(e)[-300:]}") from None
    return name


def make(repo: Path, cfg: dict, files: list[str], subject: str, body: str = "", *, store=None, problems: list[str] = (), fixes: list[int] = ()) -> str:
    """Committa questi file e nient'altro: quello che la persona aveva gia' messo in lista resta com'era. Torna il commit."""
    subject = " ".join(subject.split())
    subject = subject if len(subject) <= SUBJECT else subject[:SUBJECT - 1].rsplit(" ", 1)[0] + "…"
    footer = str(cfg.get("fixes", {}).get("commit_footer") or "").strip()
    git(repo, "add", "--", *files)
    try:
        git(repo, "commit", "-q", "-F", "-", "--", *files, input="\n\n".join(x for x in (subject, body.strip(), footer) if x) + "\n")
    except RuntimeError as e:
        raise ValueError(f"le correzioni sono scritte, ma il commit non e' riuscito: {str(e)[-600:]}") from None
    sha = git(repo, "rev-parse", "HEAD").strip()
    if store is not None:
        store.add_commit(sha, current_branch(repo), subject, files, list(problems), list(fixes))
    return sha[:9]


def listing(repo: Path, store) -> list[dict]:
    """I commit fatti da aigit, dal piu' recente. state: here = nel ramo in cui si e'; elsewhere = in un altro ramo; undone = annullato; gone = la storia e' stata riscritta."""
    here = set(git(repo, "rev-list", "HEAD", check=False).split())
    out = []
    for r in store.commits():
        state = "undone" if r["undone"] else "here" if r["sha"] in here else "elsewhere" if git(repo, "branch", "--contains", r["sha"], check=False).strip() else "gone"
        out.append({"commit": r["sha"][:9], "at": r["created"], "branch": r["branch"], "title": r["subject"], "state": state, "undone_by": (r["undone"] or "")[:9],
                    **{k: json.loads(r[k]) for k in ("files", "problems", "fixes")}})
    return out


def undo(repo: Path, cfg: dict, store, sha: str) -> dict:
    """Annulla un commit di aigit con un altro commit, sul ramo in cui si e'. I suoi problemi tornano aperti. ValueError se non si puo', e niente cambia."""
    row = next((r for r in store.commits() if len(sha) >= 7 and r["sha"].startswith(sha)), None)
    if row is None:
        raise ValueError(f"aigit non ha fatto nessun commit {sha}")
    if row["undone"]:
        raise ValueError(f"il commit {sha} e' gia' stato annullato")
    if not _ok(repo, "merge-base", "--is-ancestor", row["sha"], "HEAD"):
        raise ValueError(f"il commit {sha} non e' nel ramo in cui sei: passa a «{row['branch']}»")
    files, problems, fixes = (json.loads(row[k]) for k in ("files", "problems", "fixes"))
    check_clean(repo, files)
    if git(repo, "diff", "--cached", "--name-only").strip():
        raise ValueError("ci sono modifiche gia' messe in lista per il prossimo commit: prima committale o toglile")
    try:
        git(repo, "revert", "--no-commit", row["sha"])
    except RuntimeError:
        git(repo, "revert", "--abort", check=False)
        later = [x for x in listing(repo, store) if x["state"] == "here" and x["at"] > row["created"] and set(x["files"]) & set(files)]
        raise ValueError("le stesse righe sono cambiate dopo" + (": annulla prima " + ", ".join(f"{x['commit']} ({x['title']})" for x in later[:5]) if later else ", con altri commit")) from None
    made = make(repo, cfg, files, f'Revert "{row["subject"]}"', f"This reverts commit {row['sha']}.")
    store.undone(row["sha"], git(repo, "rev-parse", "HEAD").strip())
    for fp in problems:
        store.clear_mark(fp)
    for i in fixes:
        store.update_fix(i, status="discarded", applied_files=[], reason="annullata dopo averla applicata")
    return {"undone": row["sha"][:9], "commit": made, "problems_open_again": len(problems), "files": files}
