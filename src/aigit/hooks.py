"""Installazione degli hook git. `pre-push` e' il gate; `pre-commit` e' opzionale (solo su richiesta esplicita)."""
from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

from . import gitutil

MARK = "# aigit-review hook"
ORIG = ".aigit-orig"


def _script(name: str) -> str:
    from .runtime import self_posix
    me = self_posix()
    # lo stdin del pre-push va letto una volta sola e girato sia ad aigit sia all'eventuale hook preesistente
    return f"""#!/bin/sh
{MARK}
INPUT=$(cat)
printf '%s\\n' "$INPUT" | {me} hook {name} "$@" || exit $?
HERE=$(dirname "$0")
if [ -f "$HERE/{name}{ORIG}" ]; then
  printf '%s\\n' "$INPUT" | sh "$HERE/{name}{ORIG}" "$@" || exit $?
fi
exit 0
"""


def install(repo: Path, name: str = "pre-push") -> Path:
    d = gitutil.hooks_dir(repo)
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    if p.exists() and MARK not in p.read_text(encoding="utf-8", errors="ignore"):
        p.replace(d / (name + ORIG))   # conserva l'hook esistente e lo richiama dopo
    p.write_text(_script(name), encoding="utf-8", newline="\n")
    p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return p


def uninstall(repo: Path, name: str = "pre-push") -> bool:
    d = gitutil.hooks_dir(repo)
    p = d / name
    if not p.exists() or MARK not in p.read_text(encoding="utf-8", errors="ignore"):
        return False
    p.unlink()
    orig = d / (name + ORIG)
    if orig.exists():
        orig.replace(p)               # ripristina l'hook di prima
    return True


def status(repo: Path) -> dict[str, bool]:
    d = gitutil.hooks_dir(repo)
    return {n: (d / n).exists() and MARK in (d / n).read_text(encoding="utf-8", errors="ignore")
            for n in ("pre-push", "pre-commit")}


def spawn_finalizer(repo: Path, remote: str, sha: str, ref: str, keys: list[str]) -> bool:
    """Avvia `aigit finalize` staccato dal push: aspetta che il remote raggiunga lo SHA. Mai solleva: un difetto qui non tocca il push."""
    import subprocess
    from .runtime import self_command
    try:
        log = repo / ".aigit" / "finalize.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        cmd = [*self_command(), "--repo", str(repo), "finalize", "--remote", remote, "--sha", sha, "--ref", ref, "--keys", ",".join(keys)]
        kw: dict = {"cwd": repo, "stdin": subprocess.DEVNULL, "close_fds": True}
        if sys.platform == "win32":
            kw["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000      # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
        else:
            kw["start_new_session"] = True
        with open(log, "ab") as out:
            subprocess.Popen(cmd, stdout=out, stderr=out, **kw)
        return True
    except Exception:  # noqa: BLE001
        return False


def skipped() -> bool:
    return os.environ.get("AIGIT_SKIP") == "1"
