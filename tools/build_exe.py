"""Costruisce un eseguibile unico `aigit.exe` con PyInstaller (ambiente temporaneo, non tocca il progetto).

    python tools/build_exe.py [--out DIR]

L'eseguibile contiene aigit, la GUI, le lenti, la skill e le grammatiche tree-sitter. NON contiene Python, pytest, Ruff, Bandit,
Gitleaks, Go... : gli strumenti si trovano nel PATH del sistema (o con `analyzers.<nome>.path`), e per lanciare pytest serve un
Python nel PATH. L'hook git installato dall'eseguibile richiama l'eseguibile stesso.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TS = ["python", "java", "javascript", "typescript", "rust", "c_sharp", "go"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "dist-exe"))
    out = Path(ap.parse_args().out).resolve()
    work = Path(tempfile.mkdtemp(prefix="aigit-exe-"))
    venv = work / "venv"
    subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
    py = venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    subprocess.run([str(py), "-m", "pip", "install", "-q", f"{ROOT}[gui]", "pyinstaller"], check=True)
    entry = work / "aigit_entry.py"
    entry.write_text("import sys\nfrom aigit.cli import main\n\nsys.exit(main())\n", encoding="utf-8")
    cmd = [str(py), "-m", "PyInstaller", "--noconfirm", "--onefile", "--name", "aigit", "--console", "--collect-all", "aigit",
           "--collect-submodules", "uvicorn", "--collect-submodules", "fastapi", "--collect-submodules", "markdown",
           "--collect-binaries", "tree_sitter", "--distpath", str(out), "--workpath", str(work / "build"), "--specpath", str(work)]
    for t in TS:
        cmd += ["--hidden-import", f"tree_sitter_{t}", "--collect-binaries", f"tree_sitter_{t}"]
    subprocess.run([*cmd, str(entry)], check=True)
    shutil.rmtree(work, ignore_errors=True)
    exe = out / ("aigit.exe" if sys.platform == "win32" else "aigit")
    print(f"\nEseguibile: {exe} ({exe.stat().st_size // 1024 // 1024} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
