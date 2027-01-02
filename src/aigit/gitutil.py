"""Chiamate a git: radice del repo, file e righe cambiate, intervalli del pre-push."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

ZERO = "0" * 40
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def git(repo: Path, *args: str, check: bool = True, input: str | None = None) -> str:
    r = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, input=input,
                       encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout


def repo_root(start: Path) -> Path:
    return Path(git(start, "rev-parse", "--show-toplevel").strip())


def hooks_dir(repo: Path) -> Path:
    p = Path(git(repo, "rev-parse", "--git-path", "hooks").strip())
    return p if p.is_absolute() else (repo / p)


def current_branch(repo: Path) -> str:
    return git(repo, "rev-parse", "--abbrev-ref", "HEAD", check=False).strip()


def push_range(repo: Path, remote: str, local_sha: str, remote_sha: str) -> str | None:
    """Intervallo `base..local` dei commit che il push porta; None se non c'e' niente da analizzare."""
    if local_sha == ZERO:  # cancellazione di un ref
        return None
    if remote_sha != ZERO:
        return f"{remote_sha}..{local_sha}"
    # ref nuovo: i commit non ancora presenti in nessun ref del remote
    new = git(repo, "rev-list", local_sha, "--not", f"--remotes={remote}", check=False).split()
    if not new:
        return None
    oldest = new[-1]
    has_parent = bool(git(repo, "rev-list", "--parents", "-n1", oldest).split()[1:])
    return f"{oldest}^..{local_sha}" if has_parent else f"{EMPTY_TREE}..{local_sha}"


def _revs(rng: str | None) -> list[str]:
    """`a..b` -> [a, b]: `git diff a b` accetta anche l'albero vuoto, che come intervallo non e' valido."""
    if not rng:
        return ["HEAD"]
    a, sep, b = rng.partition("..")
    return [a, b] if sep else [rng]


def commits(repo: Path, rng: str, limit: int = 50) -> str:
    """Elenco `sha7 oggetto (autore)` dei commit dell'intervallo; per il primo push parte dalla radice."""
    a, sep, b = rng.partition("..")
    target = b if (sep and a == EMPTY_TREE) else rng
    return git(repo, "log", "--format=%h %s (%an)", "-n", str(limit), target, check=False).strip()


def changed_files(repo: Path, rng: str | None = None, staged: bool = False) -> list[str]:
    if staged:
        out = git(repo, "diff", "--cached", "--name-only", "--diff-filter=ACMR")
    else:
        out = git(repo, "diff", "--name-only", "--diff-filter=ACMR", *_revs(rng))
    return [l for l in out.splitlines() if l]


def changed_lines(repo: Path, rng: str | None = None, staged: bool = False) -> dict[str, set[int]]:
    """File -> righe aggiunte/modificate (numeri della versione nuova)."""
    args = ["diff", "--unified=0", "--no-color", "--diff-filter=ACMR"]
    args += ["--cached"] if staged else _revs(rng)
    out = git(repo, *args)
    result: dict[str, set[int]] = {}
    current = ""
    for line in out.splitlines():
        if line.startswith("+++ b/"):
            current = line[6:]
            result.setdefault(current, set())
        elif line.startswith("@@") and current:
            m = re.search(r"\+(\d+)(?:,(\d+))?", line)
            if m:
                start, n = int(m.group(1)), int(m.group(2) or 1)
                result[current].update(range(start, start + n))
    return result


def tracked_files(repo: Path) -> list[str]:
    return [l for l in git(repo, "ls-files").splitlines() if l]


def present_files(repo: Path) -> list[str]:
    """I file del progetto di adesso: anche quelli nuovi che git non conosce ancora, non quelli che gli si e' detto di ignorare."""
    return tracked_files(repo) + [l for l in git(repo, "ls-files", "--others", "--exclude-standard", check=False).splitlines() if l]


def file_at_worktree(repo: Path, rel: str) -> list[str]:
    try:
        return (repo / rel).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
