"""Un commit per ogni correzione applicata, con dentro solo i suoi file. Si fa quando la persona lo chiede (`--commit`, la spunta nella pagina, o `fixes.commit`)."""
from __future__ import annotations

from pathlib import Path

from .gitutil import git

SUBJECT = 100


def wanted(cfg: dict, asked: bool | None) -> bool:
    return bool(cfg.get("fixes", {}).get("commit", False)) if asked is None else asked


def check_clean(repo: Path, files: list[str]) -> None:
    """ValueError se uno di questi file ha gia' modifiche non committate: finirebbero nel commit della correzione."""
    dirty = sorted(line[3:] for line in git(repo, "-c", "core.quotepath=false", "status", "--porcelain", "--", *files).splitlines()) if files else []
    if dirty:
        raise ValueError(f"questi file hanno modifiche non ancora committate, che finirebbero nel commit: {', '.join(dirty[:8])}")


def recent(repo: Path, n: int = 8) -> list[str]:
    """I titoli degli ultimi commit: lo stile in cui scrivere il prossimo."""
    return [x[:160] for x in git(repo, "log", f"-{n}", "--no-merges", "--format=%s", check=False).splitlines() if x]


def make(repo: Path, cfg: dict, files: list[str], subject: str, body: str = "") -> str:
    """Committa questi file e nient'altro: quello che la persona aveva gia' messo in lista resta com'era. Torna il commit."""
    subject = " ".join(subject.split())
    subject = subject if len(subject) <= SUBJECT else subject[:SUBJECT - 1].rsplit(" ", 1)[0] + "…"
    footer = str(cfg.get("fixes", {}).get("commit_footer") or "").strip()
    git(repo, "add", "--", *files)
    try:
        git(repo, "commit", "-q", "-F", "-", "--", *files, input="\n\n".join(x for x in (subject, body.strip(), footer) if x) + "\n")
    except RuntimeError as e:
        raise ValueError(f"le correzioni sono scritte, ma il commit non e' riuscito: {str(e)[-600:]}") from None
    return git(repo, "rev-parse", "--short", "HEAD").strip()
