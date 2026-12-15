"""Come lanciare Python e aigit stesso: da un'installazione normale o da un eseguibile congelato (PyInstaller)."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def python_exe() -> str | None:
    """Un interprete Python per lanciare pytest, ruff... Nell'eseguibile congelato `sys.executable` e' l'eseguibile stesso: si cerca nel PATH."""
    if not frozen():
        return sys.executable
    return shutil.which("python") or shutil.which("python3") or shutil.which("py")


def self_command() -> list[str]:
    """Il comando che esegue aigit: `[python, -m, aigit]` oppure l'eseguibile congelato."""
    return [sys.executable] if frozen() else [sys.executable, "-m", "aigit"]


def self_posix() -> str:
    return " ".join(f'"{Path(p).as_posix()}"' if i == 0 else p for i, p in enumerate(self_command()))
